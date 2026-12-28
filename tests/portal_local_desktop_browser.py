"""Optional real Chromium test of local desktop HTTP/portal with a synthetic adapter."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import os
from playwright.sync_api import sync_playwright, expect
from vlaptop.local_desktop import LocalDesktop
from vlaptop.governed import server
from vlaptop.board import Board

class FixtureBoard(Board):
    def run(self,*args,**kwargs):
        raise AssertionError("fixture cannot execute shell")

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
        self.board=FixtureBoard(320,184)
        self.board.console="ISOLATED ADAPTER FIXTURE - NO NATIVE DEVICE"
        self.actions=[]
        self.focus=(101,102,201,301,401)
        self.allowed_x=1000
    def bounds(self):return self.board.bounds()
    def capture(self,box,max_w):return self.board.capture(box,max_w=max_w)
    def tap(self,x,y):self.actions.append(("tap",x,y));self.board.tap(x,y)
    def move(self,x,y):self.actions.append(("move",x,y));self.board.pointer=(x,y)
    def drag(self,*args):self.actions.append(("drag",*args));self.board.pointer=args[2:]
    def scroll(self,x,y,lines):self.actions.append(("scroll",x,y,lines));self.board.scroll("up" if lines>0 else "down")
    def write(self,text):self.actions.append(("write",text));self.board.write(text)

with sync_playwright() as p:
 for width in (1440,1280,390):
  with TemporaryDirectory() as tmp:
   d=Fixture();operator="operator-"+"x"*40;observer="observer-"+"y"*40
   host=LocalDesktop(d,Path(tmp)/"journal.sqlite",operator,observer,label="ISOLATED ADAPTER FIXTURE · NO NATIVE DEVICE")
   http=server(host,0,portal=Path("vlaptop/local_desktop.html").read_text(),strict_loopback=True)
   Thread(target=http.serve_forever,daemon=True).start()
   b=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   pg=b.new_page(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   errors=[];control_requests=[];pg.on("pageerror",lambda e:errors.append(str(e)))
   pg.on("request",lambda r:control_requests.append(r.url) if r.method=="POST" and r.url.endswith("/v2/local/control") else None)
   pg.goto("http://127.0.0.1:"+str(http.server_port));pg.locator("#token").fill(operator);pg.locator("#connect").click()
   expect(pg.locator("#mode")).to_be_enabled(timeout=20000)
   pg.locator("#text").fill("LOCAL FIXTURE");pg.locator("#write").click();expect(pg.locator("#mode")).to_be_enabled()
   assert d.actions[-1]==("write","LOCAL FIXTURE")
   pg.locator("#mode").select_option("move");box=pg.locator("#screen").bounding_box();pg.locator("#screen").click(position={"x":int(box["width"]*.8),"y":int(box["height"]*.5)})
   expect(pg.locator("#mode")).to_be_enabled();assert d.actions[-1][0]=="move"
   pg.locator("#mode").select_option("scroll");pg.locator("#screen").click(position={"x":int(box["width"]*.7),"y":int(box["height"]*.6)})
   expect(pg.locator("#mode")).to_be_enabled();assert d.actions[-1][0]=="scroll"
   if width>=500:
    # Desktop mouse Click/Tap path remains an explicit ordinary click.
    pg.locator("#mode").select_option("tap");count=len(d.actions)
    pg.locator("#screen").click(position={"x":int(box["width"]*.7),"y":int(box["height"]*.5)})
    expect(pg.locator("#mode")).to_be_enabled()
    assert len(d.actions)==count+1 and d.actions[-1][0]=="tap"
   if width<500:
    # A second finger outside the captured image must cancel a held native tap.
    pg.locator("#mode").select_option("tap");pg.locator("#screen").scroll_into_view_if_needed()
    box=pg.locator("#screen").bounding_box();x=int(box["x"]+box["width"]*.7);y=int(box["y"]+box["height"]*.55)
    x2=x;y2=max(1,int(box["y"])-10)
    assert y2<box["y"] and y<900
    cdp=pg.context.new_cdp_session(pg);count=len(d.actions);posted=len(control_requests)
    cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":[{"x":x,"y":y,"id":1}]})
    cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":[{"x":x,"y":y,"id":1},{"x":x2,"y":y2,"id":2}]})
    cdp.send("Input.dispatchTouchEvent",{"type":"touchEnd","touchPoints":[]})
    pg.wait_for_timeout(350)
    assert len(d.actions)==count and len(control_requests)==posted,"second finger outside screen allowed unintended native tap"
    # Same-frame long contact is not a tap. The virtual portal already uses a 400ms touch limit.
    pg.locator("#refresh").click();expect(pg.locator("#mode")).to_be_enabled()
    cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":[{"x":x,"y":y,"id":1}]})
    pg.wait_for_timeout(700)
    cdp.send("Input.dispatchTouchEvent",{"type":"touchEnd","touchPoints":[]})
    pg.wait_for_timeout(350)
    assert len(d.actions)==count and len(control_requests)==posted,"long touch delivered unintended native tap"
    expect(pg.locator("#status")).to_contain_text("Touch held")
    pg.touchscreen.tap(x,y);expect(pg.locator("#mode")).to_be_enabled()
    assert len(d.actions)==count+1 and len(control_requests)==posted+1 and d.actions[-1][0]=="tap"
   # Focus-only change leaves pixel image unchanged; no action is delivered.
   d.focus=(101,999,201,301,401);n=len(d.actions)
   pg.locator("#text").fill("DO NOT TYPE");pg.locator("#write").click()
   expect(pg.locator("#operation")).to_contain_text("Input not sent")
   assert len(d.actions)==n
   d.focus=None;pg.locator("#refresh").click();expect(pg.locator("#status")).to_contain_text("view only")
   expect(pg.locator("#write")).to_be_disabled()
   d.focus=(101,102,201,301,401);pg.locator("#refresh").click();expect(pg.locator("#mode")).to_be_enabled()
   # Real committed response discarded in transport. UI recovers exact journal record, no second input.
   def drop(route):route.fetch();route.abort()
   pg.route("**/v2/local/control",drop);pg.locator("#mode").select_option("tap")
   pg.locator("#screen").click(position={"x":int(box["width"]*.7),"y":int(box["height"]*.5)})
   expect(pg.locator("#recover")).to_be_enabled();expect(pg.locator("#mode")).to_be_disabled();n=len(d.actions)
   pg.unroute("**/v2/local/control",drop);pg.locator("#recover").click();expect(pg.locator("#mode")).to_be_enabled()
   assert len(d.actions)==n;expect(pg.locator("#operation")).to_contain_text("Recovered committed")
   assert pg.evaluate("document.documentElement.scrollWidth<=innerWidth")
   if os.environ.get("VLAPTOP_CAPTURE_DIR"):
    pg.screenshot(path=str(Path(os.environ["VLAPTOP_CAPTURE_DIR"])/f"vlaptop-local-desktop-fixture-{width}.png"),full_page=True)
   pg.locator("#disconnect").click();pg.locator("#token").fill(observer);pg.locator("#connect").click()
   expect(pg.locator("#screen")).to_be_visible();expect(pg.locator("#mode")).to_be_disabled();expect(pg.locator("#write")).to_be_disabled()
   assert not errors,errors
   print(width,"native-adapter FIXTURE: local HTTP, literal text, pointer, scroll, long/multi-touch tap guard (mobile), lost reply recovery, observer read-only, no overflow",flush=True)
   b.close();http.shutdown();http.server_close()
