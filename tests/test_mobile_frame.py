"""Actual authenticated HTTP framebuffer fixture; no native desktop or shell."""
import base64
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from vlaptop.fleet import Fleet
from vlaptop.governed import server


def test_frame_touch_keyboard_over_http(tmp_path):
    f = Fleet(tmp_path, "fixture-admin-"+"a"*40)
    s = server(f, 0, portal=Path("vlaptop/portal.html").read_text())
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    root = f"http://127.0.0.1:{s.server_port}"
    def call(endpoint, token, body=None):
        req = urllib.request.Request(root+endpoint, headers={"Authorization": "Bearer "+token, "Content-Type": "application/json"}, data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req) as r:
                return r.status,json.loads(r.read())
        except urllib.error.HTTPError as r:
            return r.code,json.loads(r.read())
    admin = "fixture-admin-"+"a"*40
    try:
        seat=call("/v2/admin/seats",admin,{"name":"mobile-frame-fixture"})[1]["seat"]
        token=call("/v2/admin/grants",admin,{"seat":seat,"principal":"test","role":"operator"})[1]["token"]
        observer=call("/v2/admin/grants",admin,{"seat":seat,"principal":"viewer","role":"observer"})[1]["token"]
        assert call("/v1/screen/see","bad",{"which":"machine"})[0]==401
        status, before=call("/v1/screen/see", observer, {"which":"machine"})
        assert status==200 and before["frame"]=={"w":320,"h":184}
        assert call("/v1/screen/touch",observer,{"which":"machine","nx":0.5,"ny":0.5,"operation_id":"no"})[0]==403
        status, touch=call("/v1/screen/touch", token, {"nx":0.10,"ny":0.25,"which":"machine","operation_id":"touch-1"})
        assert status==200 and touch["x"]==32 and touch["y"]==46
        status, write=call("/v1/screen/type", token, {"text":"PHONE VIEW FIXTURE","click_first":False,"submit":False,"operation_id":"text-1"})
        assert status==200 and write["operation"]["state"]=="committed"
        sense=call("/v1/vcomp/sense", token,{})[1]
        assert "PHONE VIEW FIXTURE" in (sense.get("console","")+sense.get("field",""))
        status,after=call("/v1/screen/see",observer,{"which":"machine"})
        assert status==200 and after["jpeg_b64"]!=before["jpeg_b64"]
        jpeg=base64.b64decode(after["jpeg_b64"])
        assert jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")
        (tmp_path/"actual-host-frame.jpg").write_bytes(jpeg)
    finally:
        s.shutdown();s.server_close();t.join()
