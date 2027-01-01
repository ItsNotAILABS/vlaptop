"""Authenticated single-seat SCREEN-KERNEL host; no native desktop or host shell."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .board import Board
from .host import Kernel

READ = {("GET", "/health"), ("GET", "/v1/screen/kernel"),
        ("GET", "/v1/screen/hardware"), ("GET", "/v1/vcomp"),
        ("GET", "/v1/vcomp/memory"), ("POST", "/v1/screen/see"),
        ("POST", "/v1/vcomp/sense")}
MAX_BODY = 65536
MAX_OUTPUT = 65536
MAX_OPERATIONS = 2048
MAX_ARCHIVE_ROWS = 100_000
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_ARCHIVED_RESPONSE_RAW = 1024 * 1024
OPERATION_ID = re.compile(r"[a-zA-Z0-9_.:-]{1,128}")
OPERATION_PATH = "/v1/vcomp/operation"
FRAME_GUARD_SCHEMA = "vlaptop.frame-guard.v1"
COMPACT_FRAME_SCHEMA = "vlaptop.compact-frame.v1"
FRAME_GUARD_TTL = 30
MAX_FRAME_GUARDS = 128
GUARDED_INPUT_PATHS = {"/v1/screen/touch", "/v1/screen/type", "/v2/seat/control"}
DURABLE_MUTATIONS = {
    "/v1/screen/touch", "/v1/screen/type", "/v1/screen/click",
    "/v1/screen/embody", "/v1/vcomp/open", "/v1/vcomp/memory",
    "/v1/vcomp/shell", "/v1/vcomp/term", "/v2/seat/control",
}



def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class ContainerRunner:
    """Fresh restricted container per command. Never falls back to host execution."""
    def __init__(self, image=""):
        if image and not re.fullmatch(r"[a-zA-Z0-9./:_-]+@sha256:[0-9a-f]{64}", image):
            raise ValueError("image must be pinned by digest")
        self.image = image

    def run(self, command, timeout=15):
        if not self.image or not shutil.which("docker"):
            return {"ok": False, "error": "container execution unavailable"}
        if not command.strip() or len(command) > 4096:
            return {"ok": False, "error": "invalid command"}
        name = "vlaptop-" + uuid.uuid4().hex
        args = ["docker", "run", "--rm", "--name", name, "--pull=never",
                "--network=none", "--read-only", "--cap-drop=ALL",
                "--security-opt=no-new-privileges", "--pids-limit=64",
                "--memory=256m", "--memory-swap=256m", "--cpus=0.5",
                "--user=65534:65534", "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m",
                "--entrypoint=/bin/sh", self.image, "-c", command]
        buf = bytearray()
        truncated = False
        def drain(stream):
            nonlocal truncated
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                remaining = MAX_OUTPUT - len(buf)
                buf.extend(chunk[:remaining])
                truncated |= len(chunk) > remaining
        try:
            with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL) as proc:
                reader = threading.Thread(target=drain, args=(proc.stdout,), daemon=True)
                reader.start()
                try:
                    code = proc.wait(timeout=max(1, min(int(timeout), 30)))
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    code = 124
                reader.join(timeout=2)
                if reader.is_alive():
                    return {"ok": False, "error": "output drain incomplete"}
            return {"ok": code == 0, "code": code,
                    "out": buf.decode("utf-8", "replace"), "truncated": truncated,
                    "backend": "restricted-container"}
        except OSError:
            return {"ok": False, "error": "container runtime unavailable"}
        finally:
            try:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass


class SeatSuperseded(RuntimeError):
    """A different local writer claimed this seat; never reclaim implicitly."""


def _admission_refusal(status, error, reason, path, ident=None, *, code=None):
    result = {"ok":False,"error":error}
    if code:result["code"]=code
    if ident is not None:
        result["not_started"]=True
        result["admission"]={"schema":"vlaptop.operation-admission.v1","operation_id":ident,
                             "path":path,"state":"not_started","reason":reason}
    return status,result


class DurableBoard(Board):
    def __init__(self, path, seat, runner):
        super().__init__(native=None)
        self.runner = runner
        self.caret = 0
        self.anchor = 0
        self.console_offset = 0
        self.path = str(path)
        self._action_db = None
        self.seat = seat
        self.label = seat
        self.writer_id = uuid.uuid4().hex
        with sqlite3.connect(self.path, timeout=35) as db:
            db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), seat TEXT NOT NULL, body TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS receipts (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS operations (
                    scope TEXT NOT NULL, id TEXT NOT NULL,
                    request_sha256 TEXT NOT NULL, started_ns INTEGER NOT NULL,
                    finished_ns INTEGER, status INTEGER, response TEXT,
                    PRIMARY KEY(scope,id)
                )
            """)
            # Preserve completed operation identity and exact response while
            # making the active virtual-seat journal reusable. No uncertain
            # operation can move out of the active journal.
            db.executescript("""
                CREATE TABLE IF NOT EXISTS operations_archive (
                    scope TEXT NOT NULL, id TEXT NOT NULL,
                    request_sha256 TEXT NOT NULL, started_ns INTEGER NOT NULL,
                    finished_ns INTEGER NOT NULL, status INTEGER NOT NULL,
                    response_blob BLOB NOT NULL, response_sha256 TEXT NOT NULL,
                    raw_bytes INTEGER NOT NULL CHECK(raw_bytes > 0),
                    PRIMARY KEY(scope,id)
                );
                CREATE INDEX IF NOT EXISTS operation_archive_recent ON operations_archive(scope,started_ns DESC,id DESC);
                CREATE TABLE IF NOT EXISTS operation_archive_usage (
                    id INTEGER PRIMARY KEY CHECK(id=1), count INTEGER NOT NULL,
                    compressed_bytes INTEGER NOT NULL
                );
                INSERT OR IGNORE INTO operation_archive_usage
                    SELECT 1,count(*),coalesce(sum(length(response_blob)),0) FROM operations_archive;
                CREATE TRIGGER IF NOT EXISTS operation_archive_usage_insert
                    AFTER INSERT ON operations_archive BEGIN
                    UPDATE operation_archive_usage SET count=count+1,
                        compressed_bytes=compressed_bytes+length(NEW.response_blob) WHERE id=1;
                END;
                CREATE TRIGGER IF NOT EXISTS operation_archive_immutable_update
                    BEFORE UPDATE ON operations_archive BEGIN SELECT RAISE(ABORT,'archived operation immutable'); END;
                CREATE TRIGGER IF NOT EXISTS operation_archive_immutable_delete
                    BEFORE DELETE ON operations_archive BEGIN SELECT RAISE(ABORT,'archived operation immutable'); END;
                CREATE TRIGGER IF NOT EXISTS operation_archive_immutable_replace
                    BEFORE INSERT ON operations_archive WHEN EXISTS (
                        SELECT 1 FROM operations_archive WHERE scope=NEW.scope AND id=NEW.id
                    ) BEGIN SELECT RAISE(ABORT,'archived operation immutable'); END;
                -- A rollback to the old writer cannot mistake an archived id
                -- for a brand-new request and execute it again.
                CREATE TRIGGER IF NOT EXISTS operation_archive_no_old_replay
                    BEFORE INSERT ON operations WHEN EXISTS (
                        SELECT 1 FROM operations_archive WHERE scope=NEW.scope AND id=NEW.id
                    ) BEGIN SELECT RAISE(ABORT,'archived operation id already recorded'); END;
            """)
            # Every state/receipt write must be admitted by the currently
            # claimed writer in the same SQLite transaction. A permit exists
            # only inside the committing transaction, never across requests.
            db.executescript("""
                CREATE TABLE IF NOT EXISTS seat_writer (
                    id INTEGER PRIMARY KEY CHECK(id=1), seat TEXT NOT NULL,
                    generation INTEGER NOT NULL CHECK(generation>0), writer_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS seat_write_permit (
                    id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL, writer_id TEXT NOT NULL
                );
            """)
            for table, verbs in (("state",("INSERT","UPDATE","DELETE")),
                                 ("notes",("INSERT","UPDATE","DELETE")),
                                 ("receipts",("INSERT","UPDATE","DELETE")),
                                 ("operations",("INSERT","UPDATE","DELETE")),
                                 ("operations_archive",("INSERT",))):
                for verb in verbs:
                    db.execute(f"""CREATE TRIGGER IF NOT EXISTS seat_writer_{table}_{verb.lower()}
                        BEFORE {verb} ON {table} WHEN NOT EXISTS (
                            SELECT 1 FROM seat_write_permit p JOIN seat_writer w ON w.id=p.id
                            WHERE p.generation=w.generation AND p.writer_id=w.writer_id
                        ) BEGIN SELECT RAISE(ABORT,'seat writer permit required'); END""")
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT seat,body FROM state WHERE id=1").fetchone()
            if row and row[0] != seat:
                raise ValueError("seat identity mismatch")
            previous = db.execute("SELECT seat,generation FROM seat_writer WHERE id=1").fetchone()
            if previous and previous[0] != seat:
                raise ValueError("seat writer identity mismatch")
            if db.execute("SELECT 1 FROM seat_write_permit").fetchone():
                raise sqlite3.IntegrityError("unexpected persistent seat writer permit")
            self.writer_generation = (previous[1]+1) if previous else 1
            db.execute("INSERT INTO seat_writer(id,seat,generation,writer_id) VALUES(1,?,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET generation=excluded.generation,writer_id=excluded.writer_id",
                       (seat,self.writer_generation,self.writer_id))
            if row:
                state = json.loads(row[1])
                self.field, self.console, self.focus, self.agent = (state[k] for k in ("field","console","focus","agent"))
                self.pointer = tuple(state["pointer"])
                self.caret = state.get("caret", len(self.field))
                self.anchor = state.get("anchor", self.caret)
                self.console_offset = state.get("console_offset", 0)
            else:
                db.execute("INSERT INTO seat_write_permit VALUES(1,?,?)",(self.writer_generation,self.writer_id))
                db.execute("INSERT INTO state VALUES(1,?,?)", (seat, json.dumps(self.state())))
                db.execute("DELETE FROM seat_write_permit WHERE id=1")
        self.paint()

    def require_current_writer(self, db):
        row = db.execute("SELECT generation,writer_id FROM seat_writer WHERE id=1 AND seat=?",(self.seat,)).fetchone()
        if row != (self.writer_generation,self.writer_id):
            raise SeatSuperseded("seat writer was superseded; reconnect to the current host")

    @contextmanager
    def write_transaction(self):
        with sqlite3.connect(self.path, timeout=35) as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_current_writer(db)
            db.execute("INSERT INTO seat_write_permit VALUES(1,?,?)",(self.writer_generation,self.writer_id))
            try:
                yield db
            finally:
                if db.execute("DELETE FROM seat_write_permit WHERE id=1 AND generation=? AND writer_id=?",
                              (self.writer_generation,self.writer_id)).rowcount!=1:
                    raise sqlite3.IntegrityError("seat writer permit lost")

    def state(self):
        return {k: getattr(self, k) for k in ("field","console","focus","agent","pointer","caret","anchor","console_offset")}

    def restore(self):
        # A failed SQLite commit must not leave the in-memory screen ahead of disk.
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN")
            self.require_current_writer(db)
            state = json.loads(db.execute("SELECT body FROM state WHERE id=1").fetchone()[0])
        self.field, self.console, self.focus, self.agent = (state[k] for k in ("field","console","focus","agent"))
        self.pointer = tuple(state["pointer"])
        self.caret = state.get("caret", len(self.field))
        self.anchor = state.get("anchor", self.caret)
        self.console_offset = state.get("console_offset", 0)
        self.last_execution = None
        self.paint()

    def persist(self, receipt, db=None):
        if db is None:
            with self.write_transaction() as conn:
                self.persist(receipt, conn)
            return
        db.execute("UPDATE state SET body=? WHERE id=1", (json.dumps(self.state()),))
        db.execute("INSERT INTO receipts(body) VALUES(?)", (json.dumps(receipt),))

    def operation(self, scope, ident, db):
        row = db.execute(
            "SELECT request_sha256,started_ns,finished_ns,status,response FROM operations WHERE scope=? AND id=?",
            (scope, ident)).fetchone()
        if row is None:
            archived = db.execute(
                "SELECT request_sha256,started_ns,finished_ns,status,response_blob,response_sha256,raw_bytes "
                "FROM operations_archive WHERE scope=? AND id=?", (scope, ident)).fetchone()
            if archived is None:
                return None
            request_hash, started, finished, status, blob, sha, size = archived
            if type(size) is not int or not 0 < size <= MAX_ARCHIVED_RESPONSE_RAW:
                raise ValueError("invalid archived operation length")
            try:
                decoder = zlib.decompressobj()
                raw = decoder.decompress(blob, size + 1)
                if len(raw) != size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                    raise ValueError("invalid archived operation compression")
                if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), sha):
                    raise ValueError("archived operation integrity mismatch")
                response = raw.decode("utf-8")
            except (zlib.error, UnicodeError, TypeError) as exc:
                raise ValueError("invalid archived operation") from exc
        else:
            request_hash, started, finished, status, response = row
        meta = {"schema": "vlaptop.operation.v1", "id": ident,
                "request_sha256": request_hash, "started_ns": started,
                "state": "committed" if finished is not None else "uncertain"}
        if finished is not None:
            meta.update(finished_ns=finished, http_status=status)
        return meta, json.loads(response) if response is not None else None

    def archive_completed(self, db):
        """Move one exact completed response atomically; never evict uncertain IDs.

        The caller holds the seat lock and BEGIN IMMEDIATE. A bounded archive
        is deliberately fail-closed at its storage limit, not recycled.
        """
        if MAX_OPERATIONS <= 0:
            return False
        used = db.execute("SELECT count,compressed_bytes FROM operation_archive_usage WHERE id=1").fetchone()
        if used is None or not 0 <= used[0] <= MAX_ARCHIVE_ROWS or not 0 <= used[1] <= MAX_ARCHIVE_BYTES:
            return False
        if used[0] >= MAX_ARCHIVE_ROWS:
            return False
        row = db.execute("""
            SELECT scope,id,request_sha256,started_ns,finished_ns,status,response
            FROM operations WHERE finished_ns IS NOT NULL AND status IS NOT NULL AND response IS NOT NULL
                AND length(CAST(response AS BLOB))<=?
            ORDER BY finished_ns,started_ns,scope,id LIMIT 1
        """,(MAX_ARCHIVED_RESPONSE_RAW,)).fetchone()
        if row is None:
            return False
        principal, ident, request_hash, started, finished, status, response = row
        raw = response.encode("utf-8")
        if not 0 < len(raw) <= MAX_ARCHIVED_RESPONSE_RAW:
            return False
        blob = zlib.compress(raw, level=6)
        if used[1] + len(blob) > MAX_ARCHIVE_BYTES:
            return False
        db.execute("INSERT INTO operations_archive VALUES(?,?,?,?,?,?,?,?,?)",
                   (principal,ident,request_hash,started,finished,status,blob,hashlib.sha256(raw).hexdigest(),len(raw)))
        if db.execute("DELETE FROM operations WHERE scope=? AND id=? AND finished_ns=?",(principal,ident,finished)).rowcount != 1:
            raise sqlite3.IntegrityError("archive move lost original operation")
        return True

    def _field_window(self):
        cols = max(1, (self.w - 24) // 4)
        start = min(max(0, self.caret - cols + 1), max(0, len(self.field) - cols + 1))
        return start, cols

    def _console_rows(self):
        import textwrap
        cols = max(1, (self.w - 24) // 4)
        return [r for line in self.console.split("\n") for r in (textwrap.wrap(line, cols, replace_whitespace=False, drop_whitespace=False) or [""])]

    def paint(self):
        super().paint()
        # Board.__init__ paints before the durable editor state exists.
        if not hasattr(self, "caret"):
            return
        start, cols = self._field_window()
        self._fill_rect(12, 36, self.w - 24, 17, (18, 20, 28))
        lo, hi = sorted((self.anchor, self.caret))
        for i, char in enumerate(self.field[start:start+cols], start):
            if lo <= i < hi:
                self._fill_rect(12+(i-start)*4, 37, 4, 9, (40, 105, 105))
            self._text(12+(i-start)*4, 38, char, (230,236,232))
        if self.focus == "Field":
            self._fill_rect(12+(self.caret-start)*4, 36, 1, 11, (16,220,140))
        rows = self._console_rows()
        capacity = max(1, (self.h - 108)//8)
        end = max(0, len(rows) - self.console_offset)
        self._fill_rect(12, 104, self.w - 24, self.h - 112, (18,20,28))
        for i, row in enumerate(rows[max(0,end-capacity):end]):
            self._text(12, 105+i*8, row, (180,190,200))
        px,py = self.pointer
        self._fill_rect(px,py,6,6,(16,220,140))

    def write(self, text):
        if self.focus == "Console":
            super().write(text)
            self.console_offset = 0
        else:
            self.focus = "Field"
            lo, hi = sorted((self.anchor, self.caret))
            inserted = text[:max(0,180-(len(self.field)-(hi-lo)))]
            self.field = self.field[:lo] + inserted + self.field[hi:]
            self.caret = self.anchor = lo + len(inserted)
        self.paint()

    def sense(self):
        data = super().sense()
        data["workspace"] = {"schema":"vlaptop.workspace.v1","surface":"virtual-framebuffer",
            "capabilities":["tap","move","select","scroll","key","focus"],
            "focus":self.focus,"caret":self.caret,"anchor":self.anchor,
            "console_offset":self.console_offset,"native_desktop":False,
            "shell_enabled":bool(getattr(self.runner,"image",""))}
        return data

    def control(self, body):
        # Dedicated bounded, virtual-seat-only input. No native input or arbitrary commands.
        action = body.get("action")
        fields = {"move":{"nx","ny"}, "select":{"nx","ny","end_nx","end_ny"},
                  "scroll":{"lines"}, "key":{"key"}, "focus":{"target"}}
        def refusal(message="invalid workspace control"):
            return {"ok":False,"error":message}
        if not isinstance(action,str) or action not in fields or set(body)!={"action"}|fields[action]:
            return refusal()
        if action in ("move","select"):
            def point(a,b):
                x,y=body[a],body[b]
                if type(x) not in (int,float) or type(y) not in (int,float) or not (0<=x<1 and 0<=y<1):
                    raise ValueError("invalid coordinates")
                return int(x*self.w),int(y*self.h)
            try:
                first=point("nx","ny")
                second=point("end_nx","end_ny") if action=="select" else first
            except ValueError:
                return refusal()
            if action=="select":
                if not all(self._hit(*pt) and self._hit(*pt)["name"]=="Field" for pt in (first,second)):
                    return refusal("drag selection is confined to the virtual editor")
                start,cols=self._field_window()
                self.anchor,self.caret=[max(start,min(len(self.field),start+round((pt[0]-12)/4))) for pt in (first,second)]
                self.focus="Field"
            self.pointer=second
        elif action=="scroll":
            lines=body["lines"]
            if type(lines) is not int or not -20<=lines<=20 or not lines:
                return refusal()
            self.focus="Console"
            capacity=max(1,(self.h-108)//8)
            self.console_offset=max(0,min(max(0,len(self._console_rows())-capacity),self.console_offset+lines))
        elif action=="focus":
            target=body["target"]
            if target not in ("Field","Console"):
                return refusal()
            self.focus=target
        else:
            key=body["key"]
            if key not in ("ArrowLeft","ArrowRight","Home","End","Backspace","Delete","SelectAll","Escape","Tab"):
                return refusal()
            if key=="Tab":
                self.focus="Console" if self.focus=="Field" else "Field"
            elif self.focus!="Field":
                return refusal("focus editor before editing")
            elif key=="SelectAll":
                self.anchor,self.caret=0,len(self.field)
            elif key in ("Backspace","Delete"):
                lo,hi=sorted((self.anchor,self.caret))
                if lo==hi:
                    lo=max(0,lo-1) if key=="Backspace" else lo
                    hi=min(len(self.field),hi+1) if key=="Delete" else hi
                self.field=self.field[:lo]+self.field[hi:]
                self.anchor=self.caret=lo
            elif key=="Escape":
                self.anchor=self.caret
            else:
                self.caret=self.anchor={"ArrowLeft":max(0,self.caret-1),"ArrowRight":min(len(self.field),self.caret+1),"Home":0,"End":len(self.field)}[key]
        self.paint()
        return {"ok":True,"workspace":self.sense()["workspace"]}

    def run(self, command, *, timeout=15):
        result = self.runner.run(command, timeout)
        self.console = str(result.get("out") or result.get("error") or "")[-800:]
        self.console_offset = 0
        self.focus = "Console"
        self.last_execution = result
        self.paint()
        return result

    def remember(self, text, kind="note", tags=None):
        if not isinstance(tags, (list, type(None))) or len(tags or []) > 32:
            return {"ok": False, "error": "invalid tags"}
        note = {"text": str(text)[:2000], "kind": str(kind)[:64], "tags": [str(t)[:128] for t in tags or []]}
        if self._action_db is not None:
            row = self._action_db.execute("INSERT INTO notes(body) VALUES(?)", (json.dumps(note),))
            return {"ok": True, "note_id": row.lastrowid}
        with self.write_transaction() as db:
            row = db.execute("INSERT INTO notes(body) VALUES(?)", (json.dumps(note),))
            return {"ok": True, "note_id": row.lastrowid}

    def recall(self, query="", limit=20):
        limit = max(1, min(int(limit), 100))
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT body FROM notes WHERE instr(lower(json_extract(body,'$.text')), lower(?)) > 0 OR ?='' ORDER BY id DESC LIMIT ?", (query, query, limit)).fetchall()
        return {"ok": True, "notes": [json.loads(r[0]) for r in reversed(rows)]}


class GovernedKernel:
    def __init__(self, path, seat, operator, observer, image="", *, frame_clock=None):
        if min(len(operator), len(observer)) < 32 or operator == observer:
            raise ValueError("distinct operator and observer tokens of at least 32 characters required")
        self.operator, self.observer = operator, observer
        self.board = DurableBoard(path, seat, ContainerRunner(image))
        self.kernel = Kernel(self.board)
        self.kernel.booted = seat
        self.lock = threading.RLock()
        # Ephemeral tickets are deliberately invalid across process restart.
        # A seat lock serializes capture, state generation and control execution.
        self._frame_clock = frame_clock or time.monotonic
        self._frame_revision = 0
        self._frame_guards = {}

    def _issue_frame_guard(self, scope, result):
        now = self._frame_clock()
        self._frame_guards = {k:v for k,v in self._frame_guards.items() if v[2] > now}
        while len(self._frame_guards) >= MAX_FRAME_GUARDS:
            self._frame_guards.pop(next(iter(self._frame_guards)))
        ident = uuid.uuid4().hex
        self._frame_guards[ident] = (scope, self._frame_revision, now+FRAME_GUARD_TTL,
                                     digest(self.board.state()),hashlib.sha256(bytes(self.board.pixels)).hexdigest())
        return {"schema":FRAME_GUARD_SCHEMA,"id":ident,"revision":self._frame_revision,
                "ttl_seconds":FRAME_GUARD_TTL,"seat":self.board.seat,
                "image_sha256":hashlib.sha256(base64.b64decode(result["jpeg_b64"])).hexdigest()}

    def _consume_frame_guard(self, scope, ident):
        ticket = self._frame_guards.get(ident) if isinstance(ident,str) else None
        if ticket is None or ticket[0] != scope:
            return False
        self._frame_guards.pop(ident,None)  # one use, valid or superseded
        return (ticket[1] == self._frame_revision and self._frame_clock() < ticket[2]
                and ticket[3] == digest(self.board.state())
                and ticket[4] == hashlib.sha256(bytes(self.board.pixels)).hexdigest())

    def dispatch(self, method, target, body, token):
        path = urlsplit(target).path
        op = hmac.compare_digest(token.encode(), self.operator.encode())
        read = hmac.compare_digest(token.encode(), self.observer.encode())
        if not (op or read):
            return 401, {"ok": False, "error": "authentication required"}
        return self.dispatch_role(method, target, body, "operator" if op else "observer")

    def dispatch_role(self, method, target, body, role, *, scope=None, frame_scope=None, mutation_paths=DURABLE_MUTATIONS, admission_check=None):
        parsed = urlsplit(target)
        path = parsed.path
        if role not in ("operator", "observer"):
            return 403, {"ok": False, "error": "unknown role"}
        op = role == "operator"
        if not op and (method, path) not in READ:
            return 403, {"ok": False, "error": "observer is read-only"}
        if body.get("which") not in (None, "machine", "desktop"):
            return 400, {"ok": False, "error": "only the virtual board is available"}
        if path == "/v1/vcomp/open" and body.get("label", self.board.seat) != self.board.seat:
            return 409, {"ok": False, "error": "seat identity mismatch"}
        if path == "/v1/vcomp/close":
            return 409, {"ok": False, "error": "seat lifecycle is managed by the operator"}
        scope = scope if scope is not None else "role:" + role
        frame_scope = frame_scope if frame_scope is not None else scope
        # Wire-only opt-in; no changes to image bytes, frame guard, or authority.
        if "compact_frame" in body and (method !="POST" or path!="/v1/screen/see"
                or parsed.query or body["compact_frame"] is not True):
            return 400, {"ok":False,"error":"invalid compact frame request"}
        # The guarded-input opt-in only supports the exact full virtual machine display.
        if "guarded_input" in body and (not op or method!="POST" or path!="/v1/screen/see" or parsed.query
                or body["guarded_input"] is not True or set(body)-{"guarded_input","which","compact_frame"}
                or body.get("which","machine")!="machine"):
            return 400, {"ok":False,"error":"invalid guarded frame request"}
        if "frame_guard" in body and (not op or method!="POST" or path not in GUARDED_INPUT_PATHS
                or "operation_id" not in body or parsed.query or body.get("submit") or body.get("which") not in (None,"machine")):
            return 400, {"ok":False,"error":"frame guard requires durable virtual screen input"}
        with self.lock:
            if admission_check is not None and not admission_check():
                ident=body.get("operation_id")
                valid_id=ident if method=="POST" and path in mutation_paths and not parsed.query and isinstance(ident,str) and OPERATION_ID.fullmatch(ident) else None
                return _admission_refusal(401,"invalid or expired credential","credential",path,valid_id)
            if method == "GET" and path == OPERATION_PATH:
                query = parse_qs(parsed.query, keep_blank_values=True)
                if query == {"recent": ["1"]}:
                    # Discovery is metadata-only and scoped by the authenticated
                    # seat/principal, not a client-provided identity.
                    try:
                        with sqlite3.connect(self.board.path) as db:
                            rows = db.execute(
                                "SELECT id,started_ns,finished_ns,status FROM operations WHERE scope=? "
                                "UNION ALL SELECT id,started_ns,finished_ns,status FROM operations_archive WHERE scope=? "
                                "ORDER BY started_ns DESC,id DESC LIMIT 20", (scope,scope)).fetchall()
                            unresolved = db.execute(
                                "SELECT id FROM operations WHERE scope=? AND finished_ns IS NULL "
                                "ORDER BY started_ns DESC,id DESC LIMIT 1", (scope,)).fetchone()
                    except sqlite3.Error:
                        return 503, {"ok": False, "error": "operation journal unavailable"}
                    entries = [{"id": ident, "started_ns": started,
                                "state": "committed" if finished is not None else "uncertain",
                                "finished_ns": finished, "http_status": status}
                               for ident, started, finished, status in rows]
                    return 200, {"ok": True, "recent": entries,
                                 "unresolved_id": unresolved[0] if unresolved else None}
                ids = query.get("id", [])
                if set(query) != {"id"} or len(ids) != 1 or not OPERATION_ID.fullmatch(ids[0]):
                    return 400, {"ok": False, "error": "invalid operation id"}
                try:
                    with sqlite3.connect(self.board.path) as db:
                        existing = self.board.operation(scope, ids[0], db)
                except (sqlite3.Error, ValueError):
                    return 503, {"ok": False, "error": "operation journal unavailable"}
                if existing is None:
                    return 404, {"ok": False, "error": "operation not found"}
                meta, response = existing
                return 200, {"ok": True, "operation": meta, "response": response}

            if getattr(self, "_writer_superseded", False):
                ident=body.get("operation_id")
                valid_id=ident if method=="POST" and path in mutation_paths and not parsed.query and isinstance(ident,str) and OPERATION_ID.fullmatch(ident) else None
                return _admission_refusal(409,"Seat writer superseded; reconnect to the current host","writer",path,valid_id,code="seat_writer_superseded")
            if getattr(self, "_board_unavailable", False):
                return 503, {"ok": False, "error": "board unavailable until restart"}

            if path == "/v2/seat/control" and "operation_id" not in body:
                return 400, {"ok":False,"error":"durable operation id required"}
            if "operation_id" in body:
                ident = body["operation_id"]
                if (method != "POST" or path not in mutation_paths or parsed.query or
                        not isinstance(ident, str) or not OPERATION_ID.fullmatch(ident)):
                    return 400, {"ok": False, "error": "invalid durable operation"}
                content = {k: v for k, v in body.items() if k != "operation_id"}
                return self._mutate(scope, ident, method, path, content, role, frame_scope=frame_scope, admission_check=admission_check)

            try:
                with self.board.write_transaction() as db:
                    if admission_check is not None and not admission_check():
                        return _admission_refusal(401,"invalid or expired credential","credential",path)
                    self.board._action_db=db
                    status, result, receipt = self._invoke(method, target, body, role, mutation_paths=mutation_paths, frame_scope=frame_scope)
                    self.board.persist(receipt,db)
                return status, {**result, "receipt": receipt}
            except SeatSuperseded:
                self._writer_superseded=True
                self._frame_guards.clear()
                return _admission_refusal(409,"Seat writer superseded; reconnect to the current host","writer",path,code="seat_writer_superseded")
            except Exception:
                self._frame_guards.clear()
                try:self.board.restore()
                except SeatSuperseded:self._writer_superseded=True
                except (sqlite3.Error, ValueError, KeyError, TypeError):self._board_unavailable=True
                return 503,{"ok":False,"error":"board operation unavailable; reconcile prior state before input"}
            finally:self.board._action_db=None

    def _invoke(self, method, target, body, role, *, mutation_paths=DURABLE_MUTATIONS, frame_scope=None, guard_refused=False):
        started = time.monotonic()
        before = digest(self.board.state())
        self.board.last_execution = None
        try:
            if guard_refused:
                status, result = 409, {"ok":False,"error":"Screen changed or frame guard expired; refresh before input",
                                       "code":"frame_guard_stale","not_started":True}
            elif method == "POST" and target == "/v2/seat/control":
                result = self.board.control(body)
                status = 200 if result["ok"] else 400
            else:
                status, result = self.kernel.handle(method, target, body)
        except (ValueError, TypeError, OverflowError):
            status, result = 400, {"ok": False, "error": "invalid request"}
        # For shell/term, result may be the SAME dict as last_execution.
        # Never insert a self-reference: it would break both hashing and HTTP JSON.
        result = dict(result)
        if digest(self.board.state()) != before:
            self._frame_revision += 1
            self._frame_guards.clear()
        if (method=="POST" and target=="/v1/screen/see" and role=="operator"
                and body.get("guarded_input") is True and result.get("ok")):
            result["frame_guard"] = self._issue_frame_guard(frame_scope,result)
            result["workspace"] = self.board.sense()["workspace"]
        if (method=="POST" and target=="/v1/screen/see"
                and body.get("compact_frame") is True and result.get("ok")):
            # Both aliases carry the same bytes from Kernel.see. Retain the
            # canonical jpeg_b64 used by the guard and modern clients. Apply
            # before the existing result receipt digest is calculated.
            result.pop("base64",None)
        if self.board.last_execution is not None:
            result["execution"] = dict(self.board.last_execution)
            result["ok"] = bool(self.board.last_execution.get("ok"))
        if method == "GET" and urlsplit(target).path in ("/health", "/v1/screen/kernel"):
            result["durable_operations"] = {
                "schema": "vlaptop.operation.v1", "status_path": OPERATION_PATH,
                "paths": sorted(mutation_paths), "max_operations": MAX_OPERATIONS,
                "completed_archive":{"schema":"vlaptop.operation-archive.v1","max_rows":MAX_ARCHIVE_ROWS,
                                     "max_compressed_bytes":MAX_ARCHIVE_BYTES,"exact_replay":True},
            }
        receipt = {"schema": "vlaptop.receipt.v1", "id": uuid.uuid4().hex,
                   "seat": self.board.seat, "path": urlsplit(target).path, "method": method,
                   "role": role,
                   "time_ns": time.time_ns(), "elapsed_ms": round((time.monotonic()-started)*1000, 3),
                   "status": status, "ok": bool(result.get("ok")),
                   "result_sha256": digest(result)}
        return status, result, receipt

    def _mutate(self, scope, ident, method, path, body, role, *, frame_scope=None, admission_check=None):
        """Persist the intent BEFORE acting; never replay an uncertain operation.

        Local board/note changes, response and receipt commit in one transaction.
        A container might have executed before a crash; that outcome is deliberately
        uncertain, not an assertion of exactly-once execution across external systems.
        Caller holds the local seat lock. SQLite writer-generation checks and
        per-transaction permits prevent a superseded reviewed process from acting.
        """
        request_hash = digest({"method": method, "path": path, "body": body})
        started = time.time_ns()
        try:
            with self.board.write_transaction() as db:
                if admission_check is not None and not admission_check():
                    return _admission_refusal(401,"invalid or expired credential","credential",path,ident)
                existing = self.board.operation(scope, ident, db)
                if existing is not None:
                    meta, response = existing
                    if meta["request_sha256"] != request_hash:
                        return 409, {"ok": False, "error": "operation id already bound to another request"}
                    if response is None:
                        return 409, {"ok": False, "error": "operation outcome uncertain; do not replay",
                                     "operation": meta}
                    return meta["http_status"], response
                count = db.execute("SELECT count(*) FROM operations").fetchone()[0]
                if count >= MAX_OPERATIONS:
                    if count > MAX_OPERATIONS or not self.board.archive_completed(db):
                        return 507, {"ok": False, "error": "Seat operation journal full; no action taken. Keep your draft and contact the owner or switch seats.",
                                     "code":"operation_archive_capacity", "not_started":True,
                                     "admission":{"schema":"vlaptop.operation-admission.v1","operation_id":ident,
                                                  "path":path,"state":"not_started","reason":"storage"}}
                db.execute("INSERT INTO operations(scope,id,request_sha256,started_ns) VALUES(?,?,?,?)",
                           (scope, ident, request_hash, started))
        except SeatSuperseded:
            self._writer_superseded=True
            self._frame_guards.clear()
            return _admission_refusal(409,"Seat writer superseded; reconnect to the current host","writer",path,ident,code="seat_writer_superseded")
        except (sqlite3.Error, ValueError, TypeError):
            return 503, {"ok": False, "error": "operation journal unavailable; no action started"}

        try:
            with self.board.write_transaction() as db:
                self.board._action_db = db
                if admission_check is not None and not admission_check():
                    # Already durably reserved, but expired before any effect.
                    # Store exact committed refusal (not a pre-admission proof).
                    status,result=401,{"ok":False,"error":"credential expired before operation began","code":"credential_expired_before_effect","not_started":True}
                    receipt={"schema":"vlaptop.receipt.v1","id":uuid.uuid4().hex,"seat":self.board.seat,
                             "path":path,"method":method,"role":role,"time_ns":time.time_ns(),
                             "elapsed_ms":0,"status":status,"ok":False,"result_sha256":digest(result)}
                else:
                    guarded = "frame_guard" in body
                    guard_refused = guarded and not self._consume_frame_guard(frame_scope,body["frame_guard"])
                    content = {k:v for k,v in body.items() if k!="frame_guard"} if guarded else body
                    status, result, receipt = self._invoke(method, path, content, role, guard_refused=guard_refused)
                finished = time.time_ns()
                operation = {"schema": "vlaptop.operation.v1", "id": ident,
                             "request_sha256": request_hash, "started_ns": started,
                             "state": "committed", "finished_ns": finished, "http_status": status}
                receipt["operation_id"] = ident
                receipt["request_sha256"] = request_hash
                response = {**result, "receipt": receipt, "operation": operation}
                self.board.persist(receipt, db)
                db.execute(
                    "UPDATE operations SET finished_ns=?,status=?,response=? WHERE scope=? AND id=?",
                    (finished, status, json.dumps(response), scope, ident))
            return status, response
        except Exception:
            # Never retry execution here. If commit succeeded but its acknowledgement
            # was lost, a later GET/retry can still recover the committed record.
            self.board._action_db = None
            self._frame_guards.clear()  # rollback/failure never resurrects a ticket
            try:
                self.board.restore()
            except SeatSuperseded:
                self._writer_superseded=True
            except (sqlite3.Error, ValueError, KeyError, TypeError):
                # In-memory state is now unsafe: refuse future operations until restart.
                self._board_unavailable = True
            return 503, {"ok": False, "error": "operation outcome uncertain; query operation before further action",
                         "operation": {"schema": "vlaptop.operation.v1", "id": ident,
                                       "request_sha256": request_hash, "state": "uncertain",
                                       "started_ns": started}}
        finally:
            self.board._action_db = None


def server(kernel, port=8789, *, portal=None, strict_loopback=False):
    class Handler(BaseHTTPRequestHandler):
        def handle_request(self):
            self.connection.settimeout(10)
            if strict_loopback:
                allowed={f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
                host=self.headers.get("Host","")
                origin=self.headers.get("Origin")
                if host not in allowed or (origin and origin!=f"http://{host}"):
                    self.send_error(403,"Local desktop origin refused")
                    return
            if portal is not None and self.command == 'GET' and self.path == '/':
                raw = portal.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size < 0 or size > MAX_BODY:
                    raise ValueError()
                body = json.loads(self.rfile.read(size)) if size else {}
                if not isinstance(body, dict):
                    raise ValueError()
            except (ValueError, UnicodeError):
                status, result = 400, {"ok": False, "error": "invalid or oversized JSON"}
            else:
                auth = self.headers.get("Authorization", "")
                token = auth[7:] if auth.startswith("Bearer ") else ""
                status, result = kernel.dispatch(self.command, self.path, body, token)
            raw = json.dumps(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        do_GET = do_POST = handle_request
        def log_message(self, *args):
            pass
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    path = Path(os.environ.get("VLAPTOP_STATE", "vlaptop-state.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)
    kernel = GovernedKernel(path, os.environ.get("VLAPTOP_SEAT", "main"),
                            os.environ["VLAPTOP_OPERATOR_TOKEN"], os.environ["VLAPTOP_OBSERVER_TOKEN"],
                            os.environ.get("VLAPTOP_CONTAINER_IMAGE", ""))
    server(kernel, int(os.environ.get("VLAPTOP_PORT", "8789"))).serve_forever()


if __name__ == "__main__":
    main()
