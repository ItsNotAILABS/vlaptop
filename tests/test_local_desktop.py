from pathlib import Path
import sqlite3
import threading
import json
import urllib.request
import urllib.error
from vlaptop.local_desktop import LocalDesktop, SURFACE
from vlaptop.governed import server
from vlaptop.jpeg import encode_jpeg
from vlaptop.fleet import Fleet

OP="operator-"+"x"*40
OBS="observer-"+"y"*40

class Fixture:
    capabilities=("tap","move","drag","scroll","write")
    def focus_identity(self): return self.focus
    def target_allows(self,target,points):
        return target is not None and self.focus==target and all(x<self.allowed_x for x,y in points)
    def perform_bound(self,target,action,points,lines,text):
        if not self.target_allows(target,points):raise RuntimeError("focus changed")
        args=[v for p in points for v in p]
        if action=="scroll":args.append(lines)
        elif action=="write":args.append(text)
        getattr(self,action)(*args)
    def __init__(self):
        self.geom={"x":-16,"y":2,"w":320,"h":184}
        self.actions=[]
        self.color=40
        self.fail=False
        self.focus=(101,102,201,301,401)
        self.allowed_x=1000
    def bounds(self):return dict(self.geom)
    def capture(self,geom,max_w):
        assert geom==self.geom
        return encode_jpeg(bytes([self.color,40,60])*geom["w"]*geom["h"],geom["w"],geom["h"])
    def event(self,*a):
        self.actions.append(a)
        if self.fail:raise RuntimeError("injected post-effect loss")
    def tap(self,*a):self.event("tap",*a)
    def move(self,*a):self.event("move",*a)
    def drag(self,*a):self.event("drag",*a)
    def scroll(self,*a):self.event("scroll",*a)
    def write(self,*a):self.event("write",*a)

def test_native_exact_frame_scope_recovery(tmp_path):
    d=Fixture();ticks=[0];path=tmp_path/"journal.db"
    host=LocalDesktop(d,path,OP,OBS,clock=lambda:ticks[0])
    def req(method,path,body=None,token=OP):return host.dispatch(method,path,body or {},token)
    def frame(token=OP):return req("POST","/v2/local/frame",token=token)[1]["frame_id"]
    def act(id,frame_id,action="tap",token=OP,**fields):
        return req("POST","/v2/local/control",{"operation_id":id,"frame_id":frame_id,"surface":SURFACE,"action":action,**fields},token)
    f=frame();assert act("obs",f,token=OBS,nx=.5,ny=.5)[0]==403
    assert act("foreign",frame(OBS),nx=.5,ny=.5)[0]==409
    assert act("tap",f,nx=.5,ny=.5)[0]==200
    assert d.actions==[("tap",144,94)]
    assert act("tap",f,nx=.5,ny=.5)[0]==200 and len(d.actions)==1
    assert act("tap",f,nx=.6,ny=.5)[0]==409
    f=frame();d.color=70;assert act("pixel",f,nx=.5,ny=.5)[1]["not_started"]
    f=frame();d.geom["x"]=0;assert act("geom",f,nx=.5,ny=.5)[0]==409
    f=frame();ticks[0]+=16;assert act("expired",f,nx=.5,ny=.5)[0]==409
    assert act("drag",frame(),"drag",nx=.1,ny=.2,end_nx=.8,end_ny=.9)[0]==200
    assert act("move",frame(),"move",nx=.2,ny=.3)[0]==200
    assert act("scroll",frame(),"scroll",nx=.2,ny=.3,lines=-3)[0]==200
    assert act("write",frame(),"write",text="LITERAL {+}")[0]==200
    assert act("ctrl",frame(),"write",text="bad\n")[0]==400
    assert act("inf",frame(),nx=float("inf"),ny=.4)[0]==400
    host=LocalDesktop(d,path,OP,OBS,clock=lambda:ticks[0])
    assert act("tap",f,nx=.5,ny=.5)[0]==409 # mismatched frame identity, not replay
    assert req("GET","/v2/local/operation?id=tap")[1]["operation"]["state"]=="committed"
    f=frame();d.fail=True;assert act("uncertain",f,nx=.4,ny=.4)[0]==503
    n=len(d.actions);assert act("uncertain",f,nx=.4,ny=.4)[0]==409 and len(d.actions)==n
    host=LocalDesktop(d,path,OP,OBS)
    assert act("next",frame(),nx=.2,ny=.3)[0]==409 and len(d.actions)==n
    assert req("GET","/v2/local/operation?recent=1")[1]["unresolved_id"]=="uncertain"
    assert b"LITERAL" not in path.read_bytes()
    assert req("POST","/v1/vcomp/shell",{"command":"anything"})[0]==404

def test_native_http_and_fleet_isolation(tmp_path):
    d=Fixture();host=LocalDesktop(d,tmp_path/"native.db",OP,OBS)
    portal=Path("vlaptop/local_desktop.html").read_text()
    http=server(host,0,portal=portal,strict_loopback=True)
    thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
    url="http://127.0.0.1:"+str(http.server_port)
    def get(path,token=OP,body=None,headers=None):
        request=urllib.request.Request(url+path,data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization":"Bearer "+token,"Content-Type":"application/json",**(headers or {})})
        try:
            with urllib.request.urlopen(request,timeout=5) as r:return r.status,r.read()
        except urllib.error.HTTPError as e:return e.code,e.read()
    try:
        assert get("/")[0]==200
        assert get("/",headers={"Host":"bad.invalid"})[0]==403
        assert get("/v2/local/session",headers={"Origin":"https://bad.invalid"})[0]==403
        assert get("/v2/local/session",token="")[0]==401
        _,r=get("/v2/local/frame",body={});f=json.loads(r)
        status,r=get("/v2/local/control",body={"surface":SURFACE,"action":"tap","operation_id":"http","frame_id":f["frame_id"],"nx":.3,"ny":.4})
        assert status==200 and len(d.actions)==1
        assert get("/v2/local/operation?id=http",token=OBS)[0]==403
        assert get("/v1/vcomp/shell",body={"command":"deny"})[0]==404
    finally:http.shutdown();http.server_close()
    fleet=Fleet(tmp_path/"fleet","a"*40);_,s=fleet.dispatch("POST","/v2/admin/seats",{"name":"safe"},"a"*40)
    _,g=fleet.dispatch("POST","/v2/admin/grants",{"seat":s["seat"],"principal":"user","role":"operator"},"a"*40)
    assert fleet.dispatch("GET","/v2/local/session",{},g["token"])[0]==403


def test_owner_native_startup_default_and_no_linux_fallback(monkeypatch):
    import os
    import pytest
    from vlaptop.local_desktop import main
    monkeypatch.delenv("VLAPTOP_ENABLE_OWNER_LOCAL_DESKTOP",raising=False)
    with pytest.raises(SystemExit,match="disabled"):
        main()
    if os.name!="nt":
        monkeypatch.setenv("VLAPTOP_ENABLE_OWNER_LOCAL_DESKTOP","YES")
        with pytest.raises(SystemExit,match="requires Windows"):
            main()


def test_focus_target_unchanged_pixels_and_target_boundary(tmp_path):
    d=Fixture();host=LocalDesktop(d,tmp_path/"focus.db",OP,OBS)
    def frame():
        return host.dispatch("POST","/v2/local/frame",{},OP)[1]
    def act(frame_id,ident,action="write",**kw):
        return host.dispatch("POST","/v2/local/control",{"operation_id":ident,"surface":SURFACE,
            "frame_id":frame_id,"action":action,**kw},OP)
    f=frame();assert f["input_available"] and "target" not in f
    d.focus=(101,999,201,301,401)
    status,r=act(f["frame_id"],"changed",text="do not type")
    assert status==409 and r["not_started"] and d.actions==[]
    f=frame();d.focus=(101,999,201,301,402) # same PID, recycled process
    assert act(f["frame_id"],"recycled",text="do not type")[0]==409 and d.actions==[]
    d.focus=None;f=frame();assert not f["input_available"]
    assert act(f["frame_id"],"no-focus",text="do not type")[0]==409
    d.focus=(101,102,201,301,401);f=frame();d.allowed_x=10
    assert act(f["frame_id"],"other-window","tap",nx=.8,ny=.4)[0]==409 and not d.actions
    f=frame();assert act(f["frame_id"],"drag-out","drag",nx=.05,ny=.4,end_nx=.8,end_ny=.4)[0]==409
    d.allowed_x=1000;f=frame()
    assert act(f["frame_id"],"valid",text="literal")[1]["receipt"]["approved_focus_bound"]
    assert d.actions==[("write","literal")]

def test_focus_change_after_intent_never_replayed(tmp_path):
    d=Fixture();host=LocalDesktop(d,tmp_path/"intent.db",OP,OBS)
    f=host.dispatch("POST","/v2/local/frame",{},OP)[1]
    body={"operation_id":"race","surface":SURFACE,"frame_id":f["frame_id"],"action":"tap","nx":.2,"ny":.2}
    original=d.target_allows;calls=[0]
    def drift(target,points):
        calls[0]+=1
        if calls[0]==2:d.focus=None
        return original(target,points)
    d.target_allows=drift
    assert host.dispatch("POST","/v2/local/control",body,OP)[0]==503
    assert d.actions==[] and host.dispatch("POST","/v2/local/control",body,OP)[0]==409
    assert host.dispatch("GET","/v2/local/operation?id=race",{},OP)[1]["operation"]["state"]=="uncertain"


def test_windows_bound_input_control_flow_without_native_device():
    import pytest
    from vlaptop.desktop import WindowsOwnerDesktop
    # Pure adapter-control-flow fixture: no ctypes Windows calls or OS input.
    adapter=WindowsOwnerDesktop.__new__(WindowsOwnerDesktop)
    sent=[];checks=[];moves=[];target=(1,2,3,4,5)
    adapter._mouse=lambda flag,data=0:("mouse",flag,data)
    adapter._unicode=lambda char,up=False:("unicode",char,up)
    adapter._send=lambda *events:sent.append(events)
    def guard(ident,points,drag=False):
        assert ident==target
        checks.append((points,drag))
        if len(checks)==3:raise RuntimeError("changed focus")
    adapter._guard=guard
    with pytest.raises(RuntimeError,match="changed focus"):
        adapter.perform_bound(target,"write",[],None,"AB")
    assert sent==[(("unicode","A",False),("unicode","A",True))]
    # Drag always releases if target guard fails mid-route.
    adapter._guard=lambda *args,**kwargs:None
    def move(ident,p,drag=False):
        moves.append(p)
        if drag:raise RuntimeError("changed focus")
    adapter._move_bound=move
    sent.clear()
    with pytest.raises(RuntimeError,match="changed focus"):
        adapter.perform_bound(target,"drag",[(1,2),(10,20)],None,None)
    assert sent==[(("mouse",2,0),),(("mouse",4,0),)]
