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
    def __init__(self):
        self.geom={"x":-16,"y":2,"w":320,"h":184}
        self.actions=[]
        self.color=40
        self.fail=False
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
