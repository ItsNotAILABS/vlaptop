"""Actual responsive virtual/native-fixture portals: one gesture, one image geometry."""
import os,time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright, Error as PlaywrightError
from vlaptop.fleet import Fleet
from vlaptop.governed import server
from vlaptop.local_desktop import LocalDesktop
from vlaptop.board import Board

class FixtureAdapter:
    capabilities=("tap","move","drag","scroll","write")
    def __init__(self):
        self.board=Board(400,800);self.actions=[]
    def focus_identity(self):return (1,2,3,4,5)
    def target_allows(self,target,points):return target==self.focus_identity()
    def bounds(self):return self.board.bounds()
    def capture(self,box,max_w):return self.board.capture(box,max_w=max_w)
    def perform_bound(self,target,action,points,lines,text):
        assert self.target_allows(target,points)
        self.actions.append((action,points))

def wait(page,condition,timeout=20):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if page.evaluate(condition):return
        page.wait_for_timeout(50)
    raise AssertionError(condition+" / "+page.locator("#status").inner_text())

# Independent actual CSS content rectangle; border and native contain measured
# using DOM APIs, not the app's own coordinate transform.
def image_rect(page,kind):
    return page.locator("#screen").evaluate("""(el,kind)=>{
      const r=el.getBoundingClientRect(),s=getComputedStyle(el);
      const l=parseFloat(s.borderLeftWidth),t=parseFloat(s.borderTopWidth),
            rr=parseFloat(s.borderRightWidth),b=parseFloat(s.borderBottomWidth);
      let x=r.left+l,y=r.top+t,w=r.width-l-rr,h=r.height-t-b;
      if(kind==='native'){const ratio=el.naturalWidth/el.naturalHeight,iw=Math.min(w,h*ratio),ih=iw/ratio;x+=(w-iw)/2;y+=(h-ih)/2;w=iw;h=ih;}
      return {x,y,w,h};
    }""",kind)

with sync_playwright() as p:
 for kind in os.environ.get("VLAPTOP_TEST_PORTALS","virtual,native").split(","):
  for width in tuple(map(int,os.environ.get("VLAPTOP_TEST_WIDTHS","1280,390").split(","))):
   with TemporaryDirectory() as tmp:
    admin="fixture-"+"a"*40
    if kind=="virtual":
     f=Fleet(tmp,admin);seat=f.dispatch("POST","/v2/admin/seats",{"name":"layout-fixture"},admin)[1]["seat"]
     token=f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"layout","role":"operator"},admin)[1]["token"]
     http=server(f,0,portal=Path(os.environ.get("VLAPTOP_PORTAL_ROOT","vlaptop"),"portal.html").read_text())
     mode="#pointer-mode";action="select";path="/v2/seat/control"
    else:
     adapter=FixtureAdapter();token="fixture-operator-"+"x"*40
     host=LocalDesktop(adapter,Path(tmp)/"journal.sqlite",token,"fixture-observer-"+"y"*40,label="SYNTHETIC ADAPTER — NO NATIVE DEVICE")
     http=server(host,0,portal=Path(os.environ.get("VLAPTOP_PORTAL_ROOT","vlaptop"),"local_desktop.html").read_text(),strict_loopback=True)
     mode="#mode";action="drag";path="/v2/local/control"
    Thread(target=http.serve_forever,daemon=True).start();base="http://127.0.0.1:"+str(http.server_port)
    browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
    ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
    ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
    page=ctx.new_page();writes=[];errors=[]
    paths={base+path,base+"/v1/screen/touch"} if kind=="virtual" else {base+path}
    page.on("request",lambda r:writes.append(r.post_data_json) if r.method=="POST" and r.url in paths else None)
    page.on("pageerror",lambda err:errors.append(str(err)))
    cdp=ctx.new_cdp_session(page) if width<500 else None
    def ready():wait(page,f"()=>!document.querySelector('{mode}').disabled")
    def point(nx,ny):
     r=image_rect(page,kind);return r["x"]+r["w"]*nx,r["y"]+r["h"]*ny
    def start(x,y):
     if cdp:cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":[{"x":x,"y":y,"id":1}]})
     else:page.mouse.move(x,y);page.mouse.down()
    def finish(x,y):
     if cdp:
      cdp.send("Input.dispatchTouchEvent",{"type":"touchMove","touchPoints":[{"x":x,"y":y,"id":1}]})
      cdp.send("Input.dispatchTouchEvent",{"type":"touchEnd","touchPoints":[]})
     else:page.mouse.move(x,y);page.mouse.up()
    def shift(style):page.locator("#screen").evaluate("(el,v)=>el.style.width=v",style)
    def select():page.locator(mode).select_option(action);page.locator("#screen").scroll_into_view_if_needed()
    try:
     page.goto(base);page.locator("#token").fill(token);page.locator("#connect").click();ready()
     if kind=="virtual":page.locator("#text").fill("HELLO WORLD");page.locator("#type").click();ready()
     select()
     # A real held gesture spans a responsive reflow; the same framebuffer
     # remains displayed but its coordinate mapping changes before release.
     startxy,endxy=((.05,.22),(.12,.22)) if kind=="virtual" else ((.2,.25),(.65,.35))
     n=len(writes);start(*point(*startxy));shift("76.5%");page.wait_for_timeout(100);finish(*point(*endxy));page.wait_for_timeout(300)
     assert len(writes)==n, f"{kind}/{width}: reflowed gesture sent a mutation"
     shift("100%");page.wait_for_timeout(100);select()
     # A shown intermediate layout then restoration still cancels the gesture,
     # rather than relying only on equality of the final rectangle.
     n=len(writes);start(*point(*startxy));shift("81%");page.wait_for_timeout(100);shift("100%");page.wait_for_timeout(100);finish(*point(*endxy));page.wait_for_timeout(200)
     assert len(writes)==n
     # Actual viewport resize/rotation while held may emit pointercancel or
     # geometry cancellation; a later release must not send any action.
     select();n=len(writes);start(*point(*startxy))
     page.set_viewport_size({"width":900 if width<500 else 950,"height":700});page.wait_for_timeout(100)
     point_after=point(*endxy)
     try:finish(*point_after)
     except PlaywrightError:pass  # browser may already cancel the emulated touch
     page.wait_for_timeout(150);assert len(writes)==n
     page.set_viewport_size({"width":width,"height":900});page.wait_for_timeout(100)
     shift("83.3%");page.wait_for_timeout(100);select()
     # One deliberate in-bounds gesture on the current stable geometry.
     n=len(writes);start(*point(*startxy));finish(*point(*endxy));ready()
     assert len(writes)==n+1
     body=writes[-1]
     for key,value in zip(("nx","ny","end_nx","end_ny"),(*startxy,*endxy)):
      assert abs(body[key]-value)<.006,(key,body[key],value)
     if kind=="native":
      assert adapter.actions[-1][0]=="drag"
      for actual,expected in zip(adapter.actions[-1][1],[(80,200),(260,280)]):
       assert all(abs(a-b)<=3 for a,b in zip(actual,expected)),(actual,expected)
     # A captured release outside the actual content must not clamp to an edge.
     select();n=len(writes);start(*point(.4,.3));finish(*point(-.03,.3));page.wait_for_timeout(250)
     assert len(writes)==n, "outside content dispatched an input"
     if kind=="virtual":
      # Tap intent is created at pointer-up, then a same-turn layout change
      # occurs before the browser click dispatch. No delayed tap is allowed.
      page.locator(mode).select_option("tap");page.locator("#screen").evaluate("(el)=>el.addEventListener('pointerup',()=>{el.style.width='70%'},{once:true})")
      n=len(writes);xy=point(.2,.25);start(*xy);finish(*xy);page.wait_for_timeout(300)
      assert len(writes)==n
      shift("100%");page.wait_for_timeout(100)
     if kind=="native":
      # On desktop the tall image has side letterbox; CSS-space clicks there
      # are not native pixels. On phone the aspect may fill the content.
      r=image_rect(page,kind);box=page.locator("#screen").bounding_box()
      if r["x"]-box["x"]>8:
       page.locator(mode).select_option("tap");n=len(writes)
       start(box["x"]+3,r["y"]+r["h"]*.4);finish(box["x"]+3,r["y"]+r["h"]*.4);page.wait_for_timeout(250)
       assert len(writes)==n
     assert not errors,errors
     assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
     print(f"{kind} {width}: real pointer/touch reflow canceled; stable geometry maps all endpoints; outside/letterbox denied; no replay")
    finally:browser.close();http.shutdown();http.server_close()
