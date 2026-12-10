"""Authenticated single-seat SCREEN-KERNEL host; no native desktop or host shell."""
from __future__ import annotations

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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .board import Board
from .host import Kernel

READ = {("GET", "/health"), ("GET", "/v1/screen/kernel"),
        ("GET", "/v1/screen/hardware"), ("GET", "/v1/vcomp"),
        ("GET", "/v1/vcomp/memory"), ("POST", "/v1/screen/see"),
        ("POST", "/v1/vcomp/sense")}
MAX_BODY = 65536
MAX_OUTPUT = 65536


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


class DurableBoard(Board):
    def __init__(self, path, seat, runner):
        super().__init__(native=None)
        self.runner = runner
        self.path = str(path)
        self.seat = seat
        self.label = seat
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), seat TEXT NOT NULL, body TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS receipts (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
            row = db.execute("SELECT seat,body FROM state WHERE id=1").fetchone()
            if row and row[0] != seat:
                raise ValueError("seat identity mismatch")
            if row:
                state = json.loads(row[1])
                self.field, self.console, self.focus, self.agent = (state[k] for k in ("field","console","focus","agent"))
                self.pointer = tuple(state["pointer"])
            else:
                db.execute("INSERT INTO state VALUES(1,?,?)", (seat, json.dumps(self.state())))
        self.paint()

    def state(self):
        return {k: getattr(self, k) for k in ("field","console","focus","agent","pointer")}

    def persist(self, receipt):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE state SET body=? WHERE id=1", (json.dumps(self.state()),))
            db.execute("INSERT INTO receipts(body) VALUES(?)", (json.dumps(receipt),))

    def run(self, command, *, timeout=15):
        result = self.runner.run(command, timeout)
        self.console = str(result.get("out") or result.get("error") or "")[-800:]
        self.focus = "Console"
        self.last_execution = result
        self.paint()
        return result

    def remember(self, text, kind="note", tags=None):
        if not isinstance(tags, (list, type(None))) or len(tags or []) > 32:
            return {"ok": False, "error": "invalid tags"}
        note = {"text": str(text)[:2000], "kind": str(kind)[:64], "tags": [str(t)[:128] for t in tags or []]}
        with sqlite3.connect(self.path) as db:
            row = db.execute("INSERT INTO notes(body) VALUES(?)", (json.dumps(note),))
            return {"ok": True, "note_id": row.lastrowid}

    def recall(self, query="", limit=20):
        limit = max(1, min(int(limit), 100))
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT body FROM notes WHERE instr(lower(json_extract(body,'$.text')), lower(?)) > 0 OR ?='' ORDER BY id DESC LIMIT ?", (query, query, limit)).fetchall()
        return {"ok": True, "notes": [json.loads(r[0]) for r in reversed(rows)]}


class GovernedKernel:
    def __init__(self, path, seat, operator, observer, image=""):
        if min(len(operator), len(observer)) < 32 or operator == observer:
            raise ValueError("distinct operator and observer tokens of at least 32 characters required")
        self.operator, self.observer = operator, observer
        self.board = DurableBoard(path, seat, ContainerRunner(image))
        self.kernel = Kernel(self.board)
        self.kernel.booted = seat
        self.lock = threading.RLock()

    def dispatch(self, method, target, body, token):
        path = urlsplit(target).path
        op = hmac.compare_digest(token.encode(), self.operator.encode())
        read = hmac.compare_digest(token.encode(), self.observer.encode())
        if not (op or read):
            return 401, {"ok": False, "error": "authentication required"}
        return self.dispatch_role(method, target, body, "operator" if op else "observer")

    def dispatch_role(self, method, target, body, role):
        path = urlsplit(target).path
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
        with self.lock:
            started = time.monotonic()
            self.board.last_execution = None
            try:
                status, result = self.kernel.handle(method, target, body)
            except (ValueError, TypeError, OverflowError):
                status, result = 400, {"ok": False, "error": "invalid request"}
            if self.board.last_execution is not None:
                result["execution"] = self.board.last_execution
                result["ok"] = bool(self.board.last_execution.get("ok"))
            receipt = {"schema": "vlaptop.receipt.v1", "id": uuid.uuid4().hex,
                       "seat": self.board.seat, "path": path, "method": method,
                       "role": "operator" if op else "observer",
                       "time_ns": time.time_ns(), "elapsed_ms": round((time.monotonic()-started)*1000, 3),
                       "status": status, "ok": bool(result.get("ok")),
                       "result_sha256": digest(result)}
            self.board.persist(receipt)
            return status, {**result, "receipt": receipt}


def server(kernel, port=8789, *, portal=None):
    class Handler(BaseHTTPRequestHandler):
        def handle_request(self):
            self.connection.settimeout(10)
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
            self.send_header("X-Content-Type-Options", "nosniff")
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
