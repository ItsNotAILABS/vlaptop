"""Explicit owner-local primary-desktop service. Never mounted by Fleet.

Only loopback, separate credentials, bounded screen input, no shell, no device
selection, no credential storage. The platform adapter must be explicitly
selected at startup. Physical effects are never retried after uncertainty.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid
from urllib.parse import urlsplit, parse_qs

from .governed import OPERATION_ID, MAX_OPERATIONS, digest, server

MAX_AGE = 15
MAX_PIXELS = 8_294_400
MAX_JPEG = 4_000_000
SURFACE = "owner-local-primary"


class LocalDesktop:
    def __init__(self, adapter, journal, operator, observer, *, label="Owner-local desktop", clock=time.monotonic):
        if min(len(operator),len(observer))<32 or operator==observer:
            raise ValueError("distinct local operator and observer tokens, minimum 32 characters")
        self.adapter=adapter
        self.path=str(journal)
        self.tokens={"operator":hashlib.sha256(operator.encode()).digest(),
                     "observer":hashlib.sha256(observer.encode()).digest()}
        self.label=label
        self.clock=clock
        self.lock=threading.RLock()
        self.frames={}
        self.session=uuid.uuid4().hex
        self.seq=0
        if not all(callable(getattr(adapter,name,None)) for name in ("focus_identity","target_allows","perform_bound")):
            raise ValueError("desktop adapter must enforce local focus binding")
        self.capabilities=tuple(x for x in ("tap","move","drag","scroll","write")
                                if x in getattr(adapter,"capabilities",()))
        if not self.capabilities:
            raise ValueError("desktop adapter exposes no bound inputs")
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS native_operations
                          (id TEXT PRIMARY KEY, request_sha TEXT NOT NULL, started_ns INTEGER NOT NULL,
                           response TEXT)""")

    def _auth(self,token):
        if not token or len(token)>256:
            return None
        candidate=hashlib.sha256(token.encode()).digest()
        return next((r for r,d in self.tokens.items() if hmac.compare_digest(candidate,d)),None)

    @staticmethod
    def _err(code,message):
        return code,{"ok":False,"error":message}

    def _geometry(self):
        g=self.adapter.bounds()
        if set(g)!={"x","y","w","h"} or any(type(v) is not int for v in g.values()):
            raise ValueError("invalid desktop geometry")
        if g["w"]<=0 or g["h"]<=0 or g["w"]*g["h"]>MAX_PIXELS:
            raise ValueError("desktop exceeds supported primary-display bounds")
        return g

    def _capture(self):
        target=self.adapter.focus_identity()
        geom=self._geometry()
        pixels=self.adapter.capture(geom,max_w=min(1920,geom["w"]))
        if not isinstance(pixels,bytes) or not 4<=len(pixels)<=MAX_JPEG or not pixels.startswith(b"\xff\xd8") or not pixels.endswith(b"\xff\xd9"):
            raise ValueError("invalid desktop JPEG")
        if self._geometry()!=geom:
            raise ValueError("display geometry changed during capture")
        after=self.adapter.focus_identity()
        return geom,pixels,target if target is not None and target==after else None

    def _frame(self,role):
        geom,pixels,target=self._capture()
        self.seq+=1
        ident=uuid.uuid4().hex
        image_sha=hashlib.sha256(pixels).hexdigest()
        # Opaque, process-local focus identity never travels over the wire.
        self.frames[role]={"id":ident,"geometry":geom,"sha":image_sha,"at":self.clock(),
                           "target":target if role=="operator" else None}
        return 200,{"ok":True,"schema":"vlaptop.local-desktop.frame.v1","surface":SURFACE,
                    "session":self.session,"frame_id":ident,"sequence":self.seq,
                    "geometry":geom,"captured_ns":time.time_ns(),"image_sha256":image_sha,
                    "ttl_seconds":MAX_AGE,"input_available":role=="operator" and target is not None,"jpeg_b64":base64.b64encode(pixels).decode("ascii")}

    def _validate(self,body):
        action=body.get("action")
        fields={"tap":{"nx","ny"},"move":{"nx","ny"},
                "drag":{"nx","ny","end_nx","end_ny"},"scroll":{"nx","ny","lines"},
                "write":{"text"}}
        if not isinstance(action,str) or action not in self.capabilities or action not in fields or set(body)!={"operation_id","surface","frame_id","action"}|fields[action]:
            raise ValueError("unsupported desktop control")
        if body.get("surface")!=SURFACE or not isinstance(body.get("frame_id"),str):
            raise ValueError("invalid surface or frame")
        ident=body.get("operation_id")
        if not isinstance(ident,str) or not OPERATION_ID.fullmatch(ident):
            raise ValueError("durable operation id required")
        for k in ("nx","ny","end_nx","end_ny"):
            if k in body and (type(body[k]) not in (int,float) or not 0<=body[k]<1):
                raise ValueError("invalid normalised coordinates")
        if action=="scroll" and (type(body["lines"]) is not int or not 1<=abs(body["lines"])<=10):
            raise ValueError("invalid scroll")
        if action=="write":
            text=body["text"]
            if not isinstance(text,str) or not 1<=len(text)<=256 or any(not 32<=ord(ch)<=126 for ch in text):
                raise ValueError("literal printable ASCII text only")
        return ident,action

    def _operation(self,ident):
        with sqlite3.connect(self.path) as db:
            row=db.execute("SELECT request_sha,started_ns,response FROM native_operations WHERE id=?",(ident,)).fetchone()
        return row

    def _action(self,body):
        try:
            ident,action=self._validate(body)
        except (ValueError,TypeError):
            return 400,{"ok":False,"error":"invalid desktop input","not_started":True}
        request_sha=digest(body)
        existing=self._operation(ident)
        if existing:
            sha,started,response=existing
            if sha!=request_sha:
                return self._err(409,"operation id bound to another input")
            if response is None:
                return self._err(409,"native input outcome uncertain; never replay")
            return 200,json.loads(response)
        # Every physical input requires a current operator frame from this exact
        # local session; detect pixel or display changes before sending input.
        frame=self.frames.get("operator")
        if not frame or frame["id"]!=body["frame_id"] or self.clock()-frame["at"]>MAX_AGE:
            return 409,{"ok":False,"error":"operator frame stale or superseded; refresh screen","not_started":True}
        geom,pixels,target=self._capture()
        if self.clock()-frame["at"]>MAX_AGE or geom!=frame["geometry"] or hashlib.sha256(pixels).hexdigest()!=frame["sha"]:
            self.frames.pop("operator",None)
            return 409,{"ok":False,"error":"desktop changed; refresh screen before input","not_started":True}
        if target is None or frame["target"] is None or target!=frame["target"]:
            self.frames.pop("operator",None)
            return 409,{"ok":False,"error":"approved foreground or focused control changed; refresh","not_started":True}
        def point(x,y):
            return geom["x"]+int(body[x]*geom["w"]),geom["y"]+int(body[y]*geom["h"])
        points=[]
        if action!="write":
            points.append(point("nx","ny"))
        if action=="drag":
            points.append(point("end_nx","end_ny"))
        if not self.adapter.target_allows(target,points):
            self.frames.pop("operator",None)
            return 409,{"ok":False,"error":"input target is outside approved foreground window","not_started":True}
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM native_operations").fetchone()[0]>=MAX_OPERATIONS:
                return 429,{"ok":False,"error":"journal full; no input sent","not_started":True}
            # No second operator input until an uncertain physical effect is reviewed.
            if db.execute("SELECT 1 FROM native_operations WHERE response IS NULL LIMIT 1").fetchone():
                return self._err(409,"earlier native outcome uncertain; owner review required")
            db.execute("INSERT INTO native_operations VALUES(?,?,?,NULL)",(ident,request_sha,time.time_ns()))
        self.frames.clear()
        try:
            if self._geometry()!=geom or self.clock()-frame["at"]>MAX_AGE or not self.adapter.target_allows(target,points):
                raise RuntimeError("geometry, freshness or focus changed after recording intent")
            self.adapter.perform_bound(target,action,points,body.get("lines"),body.get("text"))
            # Do not persist input text, pixels, or credentials. A committed
            # receipt means adapter returned, not that the target app acted.
            response={"ok":True,"operation":{"id":ident,"state":"committed"},
                      "receipt":{"id":uuid.uuid4().hex,"surface":SURFACE,"action":action,
                                 "frame_id":frame["id"],"frame_sha256":frame["sha"],
                                 "request_sha256":request_sha,"time_ns":time.time_ns(),
                                 "accepted_by_adapter":True,"approved_focus_bound":True,"app_effect_verified":False}}
            with sqlite3.connect(self.path) as db:
                db.execute("UPDATE native_operations SET response=? WHERE id=?",(json.dumps(response),ident))
            return 200,response
        except Exception:
            return self._err(503,"native input outcome uncertain; owner review required; do not replay")

    def dispatch(self,method,target,body,token):
        role=self._auth(token)
        if not role:
            return self._err(401,"authentication required")
        parsed=urlsplit(target);path=parsed.path
        if path!="/v2/local/operation" and parsed.query:
            return self._err(400,"query parameters not supported")
        with self.lock:
            try:
                if method=="GET" and path=="/v2/local/session":
                    return 200,{"ok":True,"schema":"vlaptop.local-desktop.v1","role":role,
                                "surface":SURFACE,"session":self.session,"label":self.label,
                                "capabilities":self.capabilities if role=="operator" else [],
                                "shell":False,"loopback_only":True,"target_policy":"approved_foreground_process"}
                if method=="POST" and path=="/v2/local/frame" and not body:
                    return self._frame(role)
                if role!="operator":
                    return self._err(403,"observer is read-only")
                if method=="POST" and path=="/v2/local/control":
                    return self._action(body)
                if method=="GET" and path=="/v2/local/operation":
                    q=parse_qs(parsed.query)
                    if q=={"recent":["1"]}:
                        with sqlite3.connect(self.path) as db:
                            r=db.execute("SELECT id FROM native_operations WHERE response IS NULL ORDER BY started_ns LIMIT 1").fetchone()
                        return 200,{"ok":True,"unresolved_id":r[0] if r else None}
                    ids=q.get("id",[])
                    if set(q)!={"id"} or len(ids)!=1 or not OPERATION_ID.fullmatch(ids[0]):
                        return self._err(400,"invalid operation id")
                    row=self._operation(ids[0])
                    if not row:
                        return self._err(404,"operation not found")
                    return 200,{"ok":True,"operation":{"id":ids[0],"state":"committed" if row[2] else "uncertain"},
                                "response":json.loads(row[2]) if row[2] else None}
                return self._err(404,"local desktop route unavailable")
            except (ValueError,TypeError):
                return self._err(400,"invalid or unavailable desktop request")
            except Exception:
                return self._err(503,"local desktop unavailable")


def main():
    if os.environ.get("VLAPTOP_ENABLE_OWNER_LOCAL_DESKTOP")!="YES":
        raise SystemExit("Owner-local native desktop is disabled. Explicit opt-in required.")
    if os.name!="nt":
        raise SystemExit("Owner-local Windows primary desktop requires Windows; no fallback.")
    from .desktop import WindowsOwnerDesktop
    os.umask(0o077)
    path=Path(os.environ.get("VLAPTOP_LOCAL_JOURNAL","vlaptop-local-native.sqlite3"))
    operator=os.environ.pop("VLAPTOP_LOCAL_OPERATOR_TOKEN")
    observer=os.environ.pop("VLAPTOP_LOCAL_OBSERVER_TOKEN")
    try:
        approved_pid=int(os.environ.pop("VLAPTOP_LOCAL_APPROVED_PID"))
        if approved_pid<=0 or approved_pid==os.getpid():
            raise ValueError()
    except (ValueError,KeyError):
        raise SystemExit("Explicit owner-approved target process ID required")
    adapter=WindowsOwnerDesktop(approved_pid)
    adapter.bounds()  # fail closed before serving if primary geometry is unsupported
    host=LocalDesktop(adapter,path,operator,observer)
    del operator,observer
    portal=Path(__file__).with_name("local_desktop.html").read_text(encoding="utf-8")
    server(host,int(os.environ.get("VLAPTOP_LOCAL_PORT","8791")),portal=portal,strict_loopback=True).serve_forever()


if __name__=="__main__":
    main()
