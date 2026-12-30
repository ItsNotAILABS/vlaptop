"""Offline loopback synthetic portal display reuse; no external or physical device."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server

INSTRUMENT = """(() => {
  window.displayMetrics={create:0,revoke:0,decode:0};
  const create=URL.createObjectURL, revoke=URL.revokeObjectURL, decode=HTMLImageElement.prototype.decode;
  URL.createObjectURL=function(...args){displayMetrics.create++;return create.apply(this,args);};
  URL.revokeObjectURL=function(...args){displayMetrics.revoke++;return revoke.apply(this,args);};
  HTMLImageElement.prototype.decode=function(...args){if(this.id==="screen")displayMetrics.decode++;return decode.apply(this,args);};
})();"""
with sync_playwright() as p:
    for width in (320,390,1280):
        with TemporaryDirectory() as tmp:
            admin="fixture-"+"a"*40
            f=Fleet(tmp,admin)
            _,s=f.dispatch("POST","/v2/admin/seats",{"name":"decoded-frame-fixture"},admin)
            seat=s["seat"]
            _,g=f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"operator","role":"operator"},admin)
            http=server(f,0,portal=Path("vlaptop/portal.html").read_text())
            Thread(target=http.serve_forever,daemon=True).start()
            base="http://127.0.0.1:"+str(http.server_port)
            browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--no-zygote"])
            try:
                ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
                ctx.add_init_script(INSTRUMENT)
                ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
                pg=ctx.new_page();frames=[];errors=[]
                pg.on("pageerror",lambda err:errors.append(str(err)))
                def capture(r):
                    if r.request.method=="POST" and r.url==base+"/v1/screen/see":
                        d=r.json()
                        if "frame_guard" in d:
                            frames.append(d["frame_guard"])
                pg.on("response",capture)
                def ready():
                    pg.wait_for_function("()=>!document.querySelector('#type').disabled")
                    assert pg.locator("#screen").evaluate("(img)=>img.complete&&img.naturalWidth>0&&!img.hidden")
                def connect():
                    pg.locator("#token").fill(g["token"]);pg.locator("#connect").click();ready()
                def stats():
                    return pg.evaluate("()=>({...displayMetrics,src:document.querySelector('#screen').getAttribute('src')})")
                pg.goto(base);connect()
                start=stats();guard=frames[-1];assert start["decode"]>=1
                for _ in range(3):
                    pg.locator("#refresh").click();ready()
                    latest=frames[-1]
                    assert latest["image_sha256"]==guard["image_sha256"],"fixture is not unchanged"
                    assert latest["id"]!=guard["id"],"new guard was not issued"
                    guard=latest
                    assert stats()==start,"identical decoded frame produced browser churn"
                # A normal simulated workspace text changes the rendered pixels.
                pg.locator("#text").fill("new synthetic display text")
                pg.locator("#type").click();ready()
                changed=stats()
                assert frames[-1]["image_sha256"]!=guard["image_sha256"]
                assert changed["create"]==start["create"]+1 and changed["decode"]==start["decode"]+1
                assert changed["src"]!=start["src"] and changed["revoke"]==start["revoke"]+1
                pg.locator("#disconnect").click();assert pg.locator("#type").is_disabled()
                connect()
                reconnect=stats();assert reconnect["create"]==changed["create"]+1 and reconnect["decode"]==changed["decode"]+1
                assert reconnect["src"]!=changed["src"]
                assert pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth+1")
                assert not errors,errors
                print(f"{width}px: 3 exact unchanged guarded frames reused; all 3 fresh guards issued, changed pixels decoded, disconnect discarded display cache")
                ctx.close()
            finally:
                browser.close();http.shutdown();http.server_close()
