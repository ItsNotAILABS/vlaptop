"""Multi-seat local control plane. Public-facing fleet deliberately has no shell backend."""
from __future__ import annotations
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from .governed import DURABLE_MUTATIONS, OPERATION_PATH, OPERATION_ID, FRAME_GUARD_SCHEMA, COMPACT_FRAME_SCHEMA, GovernedKernel, server

MAX_SEATS = 128
MAX_GRANTS = 32
MAX_TTL = 7 * 86400
SAFE = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
ROUTES = {
    ("GET", "/health"), ("GET", "/v1/screen/kernel"),
    ("GET", OPERATION_PATH),
    ("GET", "/v1/screen/hardware"), ("GET", "/v1/vcomp"),
    ("GET", "/v1/vcomp/memory"), ("POST", "/v1/vcomp/memory"),
    ("POST", "/v1/screen/see"), ("POST", "/v1/vcomp/sense"),
    ("POST", "/v1/screen/touch"), ("POST", "/v1/screen/type"),
    ("POST", "/v2/seat/control"), ("POST", "/v1/screen/click"), ("POST", "/v1/screen/embody"),
}

def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()

def err(status, message):
    return status, {"ok": False, "error": message}

def admission_refusal(status, message, method, target, body, reason):
    # This is emitted exclusively before dispatch/admission, and only echoes
    # the caller's own valid durable operation identifier. It is not a receipt
    # or a claim about any earlier request with the same identifier.
    status, result = err(status, message)
    parsed = urlsplit(target)
    ident = body.get("operation_id") if isinstance(body, dict) else None
    if (method == "POST" and not parsed.query and parsed.path in DURABLE_MUTATIONS
            and (method, parsed.path) in ROUTES and isinstance(ident, str)
            and OPERATION_ID.fullmatch(ident)):
        result["admission"] = {"schema":"vlaptop.operation-admission.v1",
                               "operation_id":ident,"path":parsed.path,
                               "state":"not_started","reason":reason}
    return status, result

class Fleet:
    def __init__(self, root, admin, *, chart_workstation=None):
        if len(admin) < 32:
            raise ValueError("admin token must be at least 32 characters")
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.admin = hash_token(admin)
        self.db_path = self.root / "fleet.sqlite3"
        self.lock = threading.RLock()
        self.seats = {}
        self.rate = {}
        self.chart_workstation = chart_workstation
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS seats(id TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS grants(id TEXT PRIMARY KEY, seat TEXT NOT NULL REFERENCES seats(id),
                    principal TEXT NOT NULL, role TEXT NOT NULL, digest TEXT UNIQUE NOT NULL,
                    expires INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, time INTEGER NOT NULL,
                    action TEXT NOT NULL, subject TEXT NOT NULL, outcome TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS grant_rate(grant_id TEXT PRIMARY KEY REFERENCES grants(id),
                    minute INTEGER NOT NULL, count INTEGER NOT NULL CHECK(count>=0));
                CREATE TABLE IF NOT EXISTS grant_clock(grant_id TEXT PRIMARY KEY REFERENCES grants(id),
                    last_utc INTEGER NOT NULL, expired INTEGER NOT NULL CHECK(expired IN (0,1)));
            """)

        if chart_workstation is not None:chart_workstation.attach(self)

    def db(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def audit(self, db, action, subject, outcome):
        db.execute("INSERT INTO audit(time,action,subject,outcome) VALUES(?,?,?,?)",
                   (int(time.time()), action, subject, outcome))

    def issue(self, db, seat, principal, role, ttl, *, chart=False):
        if not isinstance(principal, str) or not SAFE.fullmatch(principal) or role not in (("chart",) if chart and self.chart_workstation is not None else ("operator", "observer")):
            raise ValueError("invalid principal or role")
        if type(ttl) is not int or not 1 <= ttl <= MAX_TTL:
            raise ValueError("invalid ttl")
        if db.execute("SELECT count(*) FROM grants WHERE seat=? AND revoked=0 AND expires>?", (seat,int(time.time()))).fetchone()[0] >= MAX_GRANTS:
            raise ValueError("active credential limit reached")
        ident, token = uuid.uuid4().hex, secrets.token_urlsafe(32)
        issued=int(time.time());expires = issued + ttl
        db.execute("INSERT INTO grants(id,seat,principal,role,digest,expires) VALUES(?,?,?,?,?,?)",
                   (ident,seat,principal,role,hash_token(token),expires))
        db.execute("INSERT INTO grant_clock(grant_id,last_utc,expired) VALUES(?,?,0)",(ident,issued))
        self.audit(db,"issue",ident,"ok")
        return {"grant_id":ident,"seat":seat,"principal":principal,"role":role,"token":token,"expires":expires}

    def admin_dispatch(self, method, path, body):
        if method=="POST" and path=="/v2/admin/chart-contract" and self.chart_workstation is not None:
            return self.chart_workstation.admin(body)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if method == "GET" and path == "/v2/admin/seats":
                return 200, {"ok":True,"seats":[{"seat":r[0],"name":r[1]} for r in db.execute("SELECT id,name FROM seats ORDER BY id")]}
            if method == "POST" and path == "/v2/admin/seats":
                name = body.get("name")
                if not isinstance(name,str) or not SAFE.fullmatch(name):
                    return err(400,"invalid seat name")
                if db.execute("SELECT count(*) FROM seats").fetchone()[0] >= MAX_SEATS:
                    return err(429,"seat limit reached")
                ident = uuid.uuid4().hex
                db.execute("INSERT INTO seats VALUES(?,?)",(ident,name))
                self.audit(db,"create",ident,"ok")
                return 201,{"ok":True,"seat":ident}
            if method == "POST" and path == "/v2/admin/grants":
                seat = body.get("seat")
                if not isinstance(seat,str) or not db.execute("SELECT 1 FROM seats WHERE id=?",(seat,)).fetchone():
                    return err(404,"seat not found")
                try:
                    grant = self.issue(db,seat,body.get("principal"),body.get("role"),body.get("ttl",3600))
                except ValueError as exc:
                    return err(400,str(exc))
                return 201,{"ok":True,**grant}
            if method == "POST" and path == "/v2/admin/revoke":
                ident = body.get("grant_id")
                if not isinstance(ident,str):
                    return err(400,"invalid grant")
                if not db.execute("UPDATE grants SET revoked=1 WHERE id=?",(ident,)).rowcount:
                    return err(404,"grant not found")
                self.audit(db,"revoke",ident,"ok")
                return 200,{"ok":True}
        return err(404,"unknown admin route")

    def dispatch(self, method, target, body, token):
        path = urlsplit(target).path
        if not token or len(token)>256:
            return admission_refusal(401,"authentication required",method,target,body,"credential")
        digest = hash_token(token)
        with self.lock:
            if path.startswith("/v2/admin/"):
                if not hmac.compare_digest(digest,self.admin):
                    return err(403,"admin required")
                try:return self.admin_dispatch(method,path,body)
                except sqlite3.Error:return err(503,"fleet administration unavailable; inspect the current grant before retrying")
            return self._admitted_dispatch(method,target,path,body,digest)

    def observe_grant_clock(self, db, ident, expires, now):
        """An observed expiry is terminal even if the host wall clock regresses.

        The caller serializes this check with a fleet DB write transaction.
        A backward observed clock pauses rather than extending authority.
        """
        row=db.execute("SELECT last_utc,expired FROM grant_clock WHERE grant_id=?",(ident,)).fetchone()
        floor=row[0] if row else now
        expired=bool((row and row[1]) or expires<=max(floor,now))
        db.execute("INSERT INTO grant_clock(grant_id,last_utc,expired) VALUES(?,?,?) "
                   "ON CONFLICT(grant_id) DO UPDATE SET last_utc=excluded.last_utc,expired=excluded.expired",
                   (ident,max(floor,now),int(expired)))
        return ("expired",0) if expired else ("clock",floor-now) if now<floor else ("active",0)

    def _admitted_dispatch(self,method,target,path,body,token_digest):
        # An admitted virtual action and an admin revoke share the fleet DB
        # write lock across processes. The revoke acknowledgement cannot race
        # ahead of an already admitted virtual mutation. Chart I/O keeps its
        # separate nonblocking path and post-render reauthorization.
        try:
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                now=int(time.time())
                grant=db.execute("SELECT id,seat,principal,role,expires FROM grants WHERE digest=? AND revoked=0",
                                 (token_digest,)).fetchone()
                if grant is None:
                    return admission_refusal(401,"invalid or expired credential",method,target,body,"credential")
                ident,seat,principal,role,expires=grant
                clock,delay=self.observe_grant_clock(db,ident,expires,now)
                if clock=="expired":return admission_refusal(401,"invalid or expired credential",method,target,body,"credential")
                if clock=="clock":
                    status,result=admission_refusal(429,"host clock moved backwards; wait for clock recovery",method,target,body,"quota")
                    return status,{**result,"code":"fleet_clock_rollback","retry_after_seconds":max(1,min(300,delay))}
                minute=now//60
                rate=db.execute("SELECT minute,count FROM grant_rate WHERE grant_id=?",(ident,)).fetchone()
                if rate and (minute<rate[0] or (minute==rate[0] and rate[1]>=120)):
                    status,result=admission_refusal(429,"request quota exceeded",method,target,body,"quota")
                    return status,{**result,"retry_after_seconds":max(1,min(300,(rate[0]+1)*60-now))}
                count=rate[1]+1 if rate and minute==rate[0] else 1
                db.execute("INSERT INTO grant_rate(grant_id,minute,count) VALUES(?,?,?) "
                           "ON CONFLICT(grant_id) DO UPDATE SET minute=excluded.minute,count=excluded.count",(ident,minute,count))
                # Informational legacy local mirror; never trusted for admission.
                self.rate[ident]=(minute,count)
                if len(self.rate)>MAX_SEATS*MAX_GRANTS*2:
                    self.rate={k:v for k,v in self.rate.items() if v[0]==minute}
                def still_authorized():
                    current=db.execute("SELECT expires FROM grants WHERE id=? AND digest=? AND seat=? AND principal=? AND role=? AND revoked=0",
                                       (ident,token_digest,seat,principal,role)).fetchone()
                    return bool(current and self.observe_grant_clock(db,ident,current[0],int(time.time()))[0]=="active")
                if role=="chart":
                    # Chart rendering acquires its own DB connections and may
                    # release Fleet.lock; never hold this transaction across I/O.
                    if self.chart_workstation is None:return err(403,"chart workstation disabled")
                    if not still_authorized():return err(401,"credential expired or revoked")
                    db.commit()
                    if method=="GET" and path=="/v2/session":
                        return 200,{"ok":True,"seat":seat,"principal":principal,"role":role,"expires":expires,"surface":"market-chart","execution":"disabled","native_desktop":False}
                    return self.chart_workstation.read(method,path,body,grant,token_digest)
                if method=="GET" and path=="/v2/session":
                    if not still_authorized():return err(401,"credential expired or revoked")
                    return 200,{"ok":True,"seat":seat,"principal":principal,"role":role,"expires":expires,"surface":"virtual-framebuffer","compact_frame":COMPACT_FRAME_SCHEMA,"execution":"disabled","native_desktop":False,**({"frame_guard":FRAME_GUARD_SCHEMA} if role=="operator" else {})}
                if (method,path) not in ROUTES:
                    return err(403,"route unavailable in shared fleet")
                if body.get("submit") or body.get("which") not in (None,"machine","desktop"):
                    return err(403,"execution or surface unavailable")
                if not still_authorized():return admission_refusal(401,"invalid or expired credential",method,target,body,"credential")
                # Run button also uses the disabled ContainerRunner. No container image is configured.
                if seat not in self.seats:
                    self.seats[seat]=GovernedKernel(self.root / (seat+".sqlite3"),seat,
                                                    secrets.token_urlsafe(32),secrets.token_urlsafe(32))
                if path=="/v1/screen/embody":
                    body={**body,"agent":principal}
                status,result=self.seats[seat].dispatch_role(method,target,body,role,
                    scope="fleet:"+principal,frame_scope="fleet-grant:"+ident,
                    mutation_paths=DURABLE_MUTATIONS & {p for m,p in ROUTES if m=="POST"},admission_check=still_authorized)
                return status,{**result,"seat":seat,"principal":principal}
        except (sqlite3.Error,ValueError,KeyError,TypeError):
            # Commit failure can occur after the seat's own receipt committed.
            # No pre-admission proof here: clients reconcile exact operation id.
            return err(503,"fleet admission or receipt unavailable; reconcile the original action before retrying")

def main():
    os.umask(0o077)
    chart=None
    if os.environ.get("VLAPTOP_CHART_READ_ONLY")=="1":
        from .chart_extension import ChartWorkstation
        chart=ChartWorkstation()
    fleet=Fleet(os.environ.get("VLAPTOP_FLEET_DIR","fleet-data"),os.environ["VLAPTOP_ADMIN_TOKEN"],chart_workstation=chart)
    portal=(Path(__file__).parent/"portal.html").read_text(encoding="utf-8")
    server(fleet,int(os.environ.get("VLAPTOP_PORT","8790")),portal=portal).serve_forever()

if __name__=="__main__":
    main()
