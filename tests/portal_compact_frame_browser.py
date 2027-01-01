"""Negotiate compact frames only with a supporting loopback virtual host."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server

class LegacyCapabilityFleet(Fleet):
    def dispatch(self,method,target,body,token):
        status,result=super().dispatch(method,target,body,token)
        if method=="GET" and target=="/v2/session":
            result.pop("compact_frame",None)
        return status,result

with sync_playwright() as p:
    for fleet_type in (Fleet,LegacyCapabilityFleet):
        with TemporaryDirectory() as tmp:
            admin="a"*40
            f=fleet_type(tmp,admin)
            _,s=f.dispatch("POST","/v2/admin/seats",{"name":"compact-frame-browser"},admin)
            seat=s["seat"]
            _,g=f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"operator","role":"operator"},admin)
            http=server(f,0,portal=Path("vlaptop/portal.html").read_text())
            Thread(target=http.serve_forever,daemon=True).start()
            base="http://127.0.0.1:"+str(http.server_port)
            browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
            try:
                for width in (390,1280):
                    ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
                    ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
                    pg=ctx.new_page()
                    frames=[];errors=[]
                    pg.on("pageerror",lambda err:errors.append(str(err)))
                    def capture(r):
                        if r.request.method=="POST" and r.url==base+"/v1/screen/see":
                            frames.append((r.request.post_data_json,r.json()))
                    pg.on("response",capture)
                    pg.goto(base)
                    pg.locator("#token").fill(g["token"]);pg.locator("#connect").click()
                    pg.wait_for_function("()=>!document.querySelector('#type').disabled")
                    req,resp=frames[-1]
                    supported=fleet_type is Fleet
                    assert ("compact_frame" in req)==supported
                    assert ("base64" not in resp)==supported
                    assert resp["frame_guard"]["image_sha256"] and resp["jpeg_b64"]
                    assert pg.locator("#screen").evaluate("(img)=>img.complete&&img.naturalWidth>0")
                    pg.locator("#text").fill("frame receipt")
                    pg.locator("#type").click()
                    pg.wait_for_function("()=>!document.querySelector('#type').disabled")
                    assert not errors
                    print(f"{fleet_type.__name__} {width}: negotiated={supported}, complete JPEG decoded, guarded entry passed")
                    ctx.close()
            finally:
                browser.close();http.shutdown();http.server_close()
