"""Opt-in response removes only one identical JPEG alias; authority unchanged."""
import base64
import hashlib
import json
from threading import Thread
import urllib.request

import pytest
from vlaptop import Screen
from vlaptop.fleet import Fleet
from vlaptop.governed import COMPACT_FRAME_SCHEMA, GovernedKernel, digest, server
from test_fleet import ADMIN, grant, provision

def test_direct_wire_exact_receipt_and_guard(tmp_path):
    h=GovernedKernel(tmp_path/"s.sqlite","fixture","o"*40,"r"*40)
    def see(body):
        status,result=h.dispatch("POST","/v1/screen/see",body,"o"*40)
        assert status==200
        assert result["receipt"]["result_sha256"]==digest({k:v for k,v in result.items() if k!="receipt"})
        return result
    legacy=see({"which":"machine"})
    slim=see({"which":"machine","compact_frame":True})
    assert legacy["base64"]==legacy["jpeg_b64"]==slim["jpeg_b64"]
    assert "base64" not in slim
    assert {k:v for k,v in legacy.items() if k not in ("receipt","base64")}=={k:v for k,v in slim.items() if k!="receipt"}
    for region in ({"nx":.1,"ny":.1,"nw":.7,"nh":.8},{"nx":.9,"ny":.9,"nw":.1,"nh":.1}):
        legacy=see({"which":"machine","region":region,"max_w":64})
        slim=see({"which":"machine","region":region,"max_w":64,"compact_frame":True})
        assert legacy["jpeg_b64"]==slim["jpeg_b64"] and "base64" not in slim
        assert legacy["geom"]==slim["geom"] and legacy["matrix"]==slim["matrix"]
    guarded=see({"which":"machine","guarded_input":True,"compact_frame":True})
    ticket=guarded["frame_guard"]
    assert ticket["image_sha256"]==hashlib.sha256(base64.b64decode(guarded["jpeg_b64"])).hexdigest()
    assert "base64" not in guarded and guarded["workspace"]["focus"]=="Field"
    status,result=h.dispatch("POST","/v1/screen/type",{"text":"fixture","click_first":False,"operation_id":"fresh","frame_guard":ticket["id"]},"o"*40)
    assert status==200
    assert h.dispatch("POST","/v1/screen/type",{"text":"another","click_first":False,"operation_id":"replay","frame_guard":ticket["id"]},"o"*40)[0]==409

def test_fleet_authority_scope_and_legacy(tmp_path):
    f=Fleet(tmp_path,ADMIN)
    seat=provision(f,"compact")
    a=grant(f,seat,principal="a")
    b=grant(f,seat,principal="b")
    obs=grant(f,seat,"observer","observer")
    for g in (a,obs):
        session=f.dispatch("GET","/v2/session",{},g["token"])[1]
        assert session["compact_frame"]==COMPACT_FRAME_SCHEMA
        status,p=f.dispatch("POST","/v1/screen/see",{"compact_frame":True},g["token"])
        assert status==200 and "base64" not in p and "frame_guard" not in p
    assert f.dispatch("POST","/v1/screen/see",{"compact_frame":True,"guarded_input":True},obs["token"])[0] in (400,403)
    for invalid in (False,1,"true",None,{}):
        assert f.dispatch("POST","/v1/screen/see",{"compact_frame":invalid},a["token"])[0]==400
    assert f.dispatch("POST","/v1/screen/see?bad=1",{"compact_frame":True},a["token"])[0]==400
    assert f.dispatch("POST","/v2/seat/control",{"compact_frame":True,"action":"focus","target":"Field","operation_id":"bad"},a["token"])[0]==400
    t=f.dispatch("POST","/v1/screen/see",{"compact_frame":True,"guarded_input":True},a["token"])[1]["frame_guard"]["id"]
    assert f.dispatch("POST","/v2/seat/control",{"action":"focus","target":"Console","operation_id":"wrong","frame_guard":t},b["token"])[0]==409
    assert f.dispatch("POST","/v2/seat/control",{"action":"focus","target":"Console","operation_id":"owner","frame_guard":t},a["token"])[0]==200
    assert f.dispatch("POST","/v1/screen/see",{"compact_frame":True},"invalid")[0]==401
    assert "base64" in f.dispatch("POST","/v1/screen/see",{},a["token"])[1]

def test_http_exact_payload_reduction_and_sdk(tmp_path):
    h=GovernedKernel(tmp_path/"wire.sqlite","wire","o"*40,"r"*40)
    http=server(h,0);t=Thread(target=http.serve_forever,daemon=True);t.start()
    url="http://127.0.0.1:"+str(http.server_port)
    try:
        def call(compact):
            body={"which":"machine",**({"compact_frame":True} if compact else {})}
            req=urllib.request.Request(url+"/v1/screen/see",data=json.dumps(body).encode(),headers={"Authorization":"Bearer "+"o"*40,"Content-Type":"application/json"},method="POST")
            with urllib.request.urlopen(req) as r:
                data=r.read()
                assert len(data)==int(r.headers["Content-Length"])
                return json.loads(data),len(data)
        legacy,l=call(False);slim,s=call(True)
        assert legacy["jpeg_b64"]==slim["jpeg_b64"] and "base64" not in slim
        # Receipt elapsed timings may serialize with a different character width.
        assert abs((l-s)-(len(slim["jpeg_b64"])+len(', "base64": ""')))<=8
        assert s<l
        class Fixture(Screen):
            def _req(self,method,path,body=None):
                assert body.get("compact_frame") is True
                return slim
        assert Fixture(url).see("machine",compact_frame=True)["jpeg"]==base64.b64decode(slim["jpeg_b64"])
    finally:
        http.shutdown();http.server_close();t.join(5)
