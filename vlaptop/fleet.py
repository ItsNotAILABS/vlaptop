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

from .governed import GovernedKernel, server

MAX_SEATS = 128
MAX_GRANTS = 32
MAX_TTL = 7 * 86400
SAFE = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
ROUTES = {
    ("GET", "/health"), ("GET", "/v1/screen/kernel"),
    ("GET", "/v1/screen/hardware"), ("GET", "/v1/vcomp"),
    ("GET", "/v1/vcomp/memory"), ("POST", "/v1/vcomp/memory"),
    ("POST", "/v1/screen/see"), ("POST", "/v1/vcomp/sense"),
    ("POST", "/v1/screen/touch"), ("POST", "/v1/screen/type"),
    ("POST", "/v1/screen/click"), ("POST", "/v1/screen/embody"),
}

def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()

def err(status, message):
    return status, {"ok": False, "error": message}

class Fleet:
    def __init__(self, root, admin):
        if len(admin) < 32:
            raise ValueError("admin token must be at least 32 characters")
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.admin = hash_token(admin)
        self.db_path = self.root / "fleet.sqlite3"
        self.lock = threading.RLock()
        self.seats = {}
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS seats(id TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS grants(id TEXT PRIMARY KEY, seat TEXT NOT NULL REFERENCES seats(id),
                    principal TEXT NOT NULL, role TEXT NOT NULL, digest TEXT UNIQUE NOT NULL,
                    expires INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS usage(grant_id TEXT PRIMARY KEY, minute INTEGER NOT NULL, count INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, time INTEGER NOT NULL,
                    action TEXT NOT NULL, subject TEXT NOT NULL, outcome TEXT NOT NULL);
            """)

    def db(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def audit(self, db, action, subject, outcome):
        db.execute("INSERT INTO audit(time,action,subject,outcome) VALUES(?,?,?,?)",
                   (int(time.time()), action, subject, outcome))

    def issue(self, db, seat, principal, role, ttl):
        if not isinstance(principal, str) or not SAFE.fullmatch(principal) or role not in ("operator", "observer"):
            raise ValueError("invalid principal or role")
        if type(ttl) is not int or not 1 <= ttl <= MAX_TTL:
            raise ValueError("invalid ttl")
        if db.execute("SELECT count(*) FROM grants WHERE seat=? AND revoked=0 AND expires>?", (seat,int(time.time()))).fetchone()[0] >= MAX_GRANTS:
            raise ValueError("active credential limit reached")
        ident, token = uuid.uuid4().hex, secrets.token_urlsafe(32)
        expires = int(time.time()) + ttl
        db.execute("INSERT INTO grants(id,seat,principal,role,digest,expires) VALUES(?,?,?,?,?,?)",
                   (ident,seat,principal,role,hash_token(token),expires))
        self.audit(db,"issue",ident,"ok")
        return {"grant_id":ident,"seat":seat,"principal":principal,"role":role,"token":token,"expires":expires}

    def admin_dispatch(self, method, path, body):
        with self.db() as db:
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
            return err(401,"authentication required")
        digest = hash_token(token)
        with self.lock:
            if path.startswith("/v2/admin/"):
                if not hmac.compare_digest(digest,self.admin):
                    return err(403,"admin required")
                return self.admin_dispatch(method,path,body)
            with self.db() as db:
                grant = db.execute("SELECT id,seat,principal,role FROM grants WHERE digest=? AND revoked=0 AND expires>?",
                                   (digest,int(time.time()))).fetchone()
            if grant is None:
                return err(401,"invalid or expired credential")
            ident,seat,principal,role = grant
            minute = int(time.time())//60
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                prev = db.execute("SELECT minute,count FROM usage WHERE grant_id=?", (ident,)).fetchone()
                count = prev[1]+1 if prev and prev[0]==minute else 1
                if count>120:
                    return err(429,"request quota exceeded")
                db.execute("INSERT INTO usage VALUES(?,?,?) ON CONFLICT(grant_id) DO UPDATE SET minute=excluded.minute,count=excluded.count", (ident,minute,count))
            if method=="GET" and path=="/v2/session":
                return 200,{"ok":True,"seat":seat,"principal":principal,"role":role}
            if (method,path) not in ROUTES:
                return err(403,"route unavailable in shared fleet")
            if body.get("submit") or body.get("which") not in (None,"machine","desktop"):
                return err(403,"execution or surface unavailable")
            # Run button also uses the disabled ContainerRunner. No container image is configured.
            if seat not in self.seats:
                self.seats[seat]=GovernedKernel(self.root / (seat+".sqlite3"),seat,
                                                secrets.token_urlsafe(32),secrets.token_urlsafe(32))
            # Client cannot set agent identity to another principal.
            if path=="/v1/screen/embody":
                body={**body,"agent":principal}
            kernel=self.seats[seat]
            if method=="POST" and path=="/v1/vcomp/memory":
                with sqlite3.connect(kernel.board.path) as db:
                    if db.execute("SELECT count(*) FROM notes").fetchone()[0]>=2000:
                        return err(429,"seat memory limit reached")
            status,result=kernel.dispatch_role(method,target,body,role)
            with self.db() as db:
                self.audit(db,"request:"+method+":"+path,ident,str(status)+":"+str(bool(result.get("ok"))))
            return status,{**result,"seat":seat,"principal":principal}

def main():
    os.umask(0o077)
    fleet=Fleet(os.environ.get("VLAPTOP_FLEET_DIR","fleet-data"),os.environ["VLAPTOP_ADMIN_TOKEN"])
    portal=(Path(__file__).parent/"portal.html").read_text(encoding="utf-8")
    server(fleet,int(os.environ.get("VLAPTOP_PORT","8790")),portal=portal).serve_forever()

if __name__=="__main__":
    main()
