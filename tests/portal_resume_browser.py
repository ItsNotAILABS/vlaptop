"""Optional live Chromium fixture; drives actual loopback vLaptop portal.

Visibility/BFCache events and decode delay are injected browser test events,
not physical iPhone backgrounding. No user device or financial control.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import os,time
from playwright.sync_api import sync_playwright,expect
from vlaptop.fleet import Fleet
from vlaptop.governed import server

ADMIN="fixture-admin-"+"x"*40

with TemporaryDirectory() as tmp:
    f=Fleet(tmp,ADMIN)
    def provision(label):
        status,s=f.dispatch("POST","/v2/admin/seats",{"name":label},ADMIN);assert status==201
        return s["seat"]
    a,b=provision("Resume-A"),provision("Resume-B")
    def grant(seat,role,principal):
        status,g=f.dispatch("POST","/v2/admin/grants",{"seat":seat,"role":role,"principal":principal},ADMIN);assert status==201
        return g["token"]
    operator=grant(a,"operator","fixture-a");other=grant(b,"operator","fixture-b");observer=grant(a,"observer","fixture-observer")
    http=server(f,0,portal=Path("vlaptop/portal.html").read_text())
    Thread(target=http.serve_forever,daemon=True).start()
    address="http://127.0.0.1:"+str(http.server_port)
    try:
      with sync_playwright() as play:
       for width in (1440,390):
        browser=play.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
        pg=browser.new_page(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
        pg.add_init_script("""(() => {
          let hidden=false, delay=false, queue=[];
          Object.defineProperty(document,"hidden",{configurable:true,get:()=>hidden});
          window.fixtureVisibility=(value)=>{hidden=value;document.dispatchEvent(new Event("visibilitychange"));};
          window.fixtureHoldDecode=()=>{delay=true;};
          const native=HTMLImageElement.prototype.decode;
          HTMLImageElement.prototype.decode=async function(){const current=delay;delay=false;await native.call(this);if(current)await new Promise(r=>queue.push(r));};
          window.fixtureDecodeWaiters=()=>queue.length;
          window.fixtureReleaseDecode=()=>{const r=queue.shift();if(r)r();};
        })();""")
        requests=[];errors=[]
        pg.on("request",lambda r:requests.append(r.url.replace(address,"")) if r.url.startswith(address) else None)
        pg.on("pageerror",lambda e:errors.append(str(e)))
        pg.route("**/*",lambda route:route.continue_() if route.request.url.startswith(address+"/") else route.abort())
        pg.goto(address)
        def connect(token):
            pg.locator("#token").fill(token);pg.locator("#connect").click()
            expect(pg.locator("#screen")).to_be_visible(timeout=20000)
        def wait_decode():
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                if pg.evaluate("fixtureDecodeWaiters()") == 1:return
                pg.wait_for_timeout(25)
            raise AssertionError("decode gate not reached")
        def ready():
            expect(pg.locator("#screen")).to_have_attribute("aria-disabled","false")
        def stale():
            expect(pg.locator("#screen")).to_have_attribute("aria-disabled","true")
        def hide_show():
            pg.evaluate("fixtureVisibility(true)");pg.evaluate("fixtureVisibility(false)")
        def touches():return requests.count("/v1/screen/touch")
        def drags():return requests.count("/v2/seat/control")
        def coords():
            pg.locator("#screen").scroll_into_view_if_needed();box=pg.locator("#screen").bounding_box()
            return box["x"]+box["width"]*.20,box["y"]+box["height"]*.22
        def tap():
            x,y=coords()
            if width<500:pg.touchscreen.tap(x,y)
            else:pg.mouse.click(x,y)
        connect(operator);ready()
        pg.locator("#text").fill("RESUME TEST");pg.locator("#type").click();ready()
        # Live off: change harmless field while hidden; old image must not transact.
        old_src=pg.locator("#screen").get_attribute("src")
        n=touches();frames=requests.count("/v1/screen/see")
        pg.evaluate("fixtureVisibility(true)")
        f.dispatch("POST","/v1/screen/type",{"text":" UPDATED","click_first":False,"submit":False,"operation_id":"fixture-update-"+str(width)},operator)
        pg.evaluate("fixtureVisibility(false)")
        expect(pg.locator("#frame-status")).to_contain_text("Refresh to resume")
        stale();tap();assert touches()==n and requests.count("/v1/screen/see")==frames
        expect(pg.locator("#type")).to_be_disabled()
        if os.environ.get("VLAPTOP_CAPTURE_DIR"):pg.screenshot(path=str(Path(os.environ["VLAPTOP_CAPTURE_DIR"])/f"vlaptop-resume-stale-{width}.png"),full_page=True)
        pg.locator("#refresh").click();ready();assert pg.locator("#screen").get_attribute("src")!=old_src
        tap();ready();assert touches()==n+1
        # Hold old decoded frame across hide/show while Live on; new frame is
        # requested immediately after old work settles, still input-disabled.
        pg.locator("#live").click()
        pg.evaluate("fixtureHoldDecode()")
        pg.locator("#refresh").click();wait_decode()
        pg.evaluate("fixtureVisibility(true)");pg.evaluate("fixtureHoldDecode()");pg.evaluate("fixtureVisibility(false)")
        stale();n=touches();tap();assert touches()==n
        pg.evaluate("fixtureReleaseDecode()")
        wait_decode()
        stale();tap();assert touches()==n
        pg.evaluate("fixtureReleaseDecode()");ready()
        tap();ready();assert touches()==n+1
        # Failed immediate live refresh must stay blocked until successful poll.
        pg.route("**/v1/screen/see",lambda r:r.abort());hide_show()
        expect(pg.locator("#frame-status")).to_contain_text("touch paused")
        n=touches();tap();assert touches()==n
        pg.unroute("**/v1/screen/see");ready()
        pg.locator("#live").click()
        # A held drag cannot complete across a visibility generation, even after refresh.
        pg.locator("#pointer-mode").select_option("select");x,y=coords();m=drags()
        pg.mouse.move(x,y);pg.mouse.down();hide_show();pg.locator("#refresh").click();ready()
        pg.mouse.move(x+15,y);pg.mouse.up();assert drags()==m
        pg.locator("#pointer-mode").select_option("tap")
        # Held decode in the old session cannot replace the new independent seat.
        pg.evaluate("fixtureHoldDecode()");pg.locator("#refresh").click();wait_decode()
        pg.locator("#disconnect").click();connect(other);ready()
        expect(pg.locator("#session-info")).to_contain_text(b)
        current=pg.locator("#screen").get_attribute("src")
        pg.evaluate("fixtureReleaseDecode()");pg.wait_for_timeout(100)
        assert pg.locator("#screen").get_attribute("src")==current
        n=touches();tap();ready();assert touches()==n+1
        assert pg.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if os.environ.get("VLAPTOP_CAPTURE_DIR"):pg.screenshot(path=str(Path(os.environ["VLAPTOP_CAPTURE_DIR"])/f"vlaptop-resume-ready-{width}.png"),full_page=True)
        pg.locator("#disconnect").click();connect(observer);stale()
        n=touches();hide_show();tap();assert touches()==n
        pg.locator("#refresh").click();expect(pg.locator("#frame-status")).to_contain_text("updated");tap();assert touches()==n
        expect(pg.locator("#type")).to_be_disabled()
        assert not errors,errors
        assert pg.evaluate("(secret)=>![...Object.values(localStorage),...Object.values(sessionStorage)].some(v=>String(v).includes(secret))",observer)
        print(width,"Chromium loopback resume fixture: Live off manual gate, Live on immediate refresh, stale decode/tap/type/drag denial, failed refresh, seat change, observer; no overflow",flush=True)
        browser.close()
    finally:http.shutdown();http.server_close()
