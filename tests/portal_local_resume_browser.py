"""Physical-device-free local desktop lifecycle tests through the original HTTP portal."""
import time,uuid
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


def wait(pg,condition,timeout=20):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if pg.evaluate(condition):return
        pg.wait_for_timeout(80)
    raise AssertionError(condition+" / "+pg.locator("#frame").inner_text()+" / "+pg.locator("#status").inner_text())

with sync_playwright() as p:
 for width in (1280,390):
  with TemporaryDirectory() as tmp:
   d=Fixture();operator="operator-"+"x"*40;observer="observer-"+"y"*40
   host=LocalDesktop(d,Path(tmp)/"journal.sqlite",operator,observer,label="ISOLATED ADAPTER FIXTURE · NO NATIVE DEVICE")
   http=server(host,0,portal=Path("vlaptop/local_desktop.html").read_text(),strict_loopback=True)
   Thread(target=http.serve_forever,daemon=True).start()
   b=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   base="http://127.0.0.1:"+str(http.server_port)
   ctx=b.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   pg=ctx.new_page();errors=[];requests=[]
   pg.on("pageerror",lambda e:errors.append(str(e)))
   pg.on("request",lambda r:requests.append(r.url.removeprefix(base)) if r.url.startswith(base+"/v2/local/") else None)
   pg.add_init_script("""(() => {
       let hidden=false,hold=false,q=[],offset=0;
       Object.defineProperty(document,"hidden",{get:()=>hidden});
       window.fixtureVisible=v=>{hidden=!v;document.dispatchEvent(new Event("visibilitychange"))};
       const real=performance.now.bind(performance);
       Object.defineProperty(performance,"now",{value:()=>real()+offset});
       window.fixtureAdvance=ms=>offset+=ms;
       const decode=HTMLImageElement.prototype.decode;
       window.fixtureHold=()=>{hold=true};window.fixtureWaiting=()=>q.length;window.fixtureRelease=()=>q.shift()?.();
       HTMLImageElement.prototype.decode=async function(){const h=hold;hold=false;await decode.call(this);if(h)await new Promise(r=>q.push(r));};
   })();""")
   def connect(cred,operator_role=True):
       pg.locator("#token").fill(cred);pg.locator("#connect").click()
       wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled")
       assert pg.locator("#mode").is_enabled()==operator_role
   def ready():wait(pg,"()=>!document.querySelector('#mode').disabled")
   def idle():wait(pg,"()=>!document.querySelector('#refresh').disabled")
   def fresh():pg.locator("#refresh").click();ready()
   def controls_sent():return requests.count("/v2/local/control")
   def action_count():return len(d.actions)
   try:
    pg.goto(base);connect(operator)
    # The exact pre-fix bug: visibility return kept the stale frame actionable.
    n=action_count();sent=controls_sent()
    pg.locator("#text").fill("PRE-HIDE DRAFT")
    pg.evaluate("fixtureVisible(false)");pg.evaluate("fixtureVisible(true)")
    assert pg.locator("#screen").is_hidden() and pg.locator("#write").is_disabled()
    pg.evaluate("document.querySelector('#write').click()")
    assert action_count()==n and controls_sent()==sent
    fresh();pg.locator("#text").fill("AFTER FRESH FRAME");pg.evaluate("document.querySelector('#write').click()");assert action_count()==n and controls_sent()==sent;pg.locator("#write").click();ready()
    assert action_count()==n+1 and d.actions[-1]==("write","AFTER FRESH FRAME")
    # Pointer capture and gesture must be canceled across app background/return.
    pg.locator("#mode").select_option("drag");box=pg.locator("#screen").bounding_box()
    pg.mouse.move(box["x"]+box["width"]*.25,box["y"]+box["height"]*.3);pg.mouse.down()
    n=action_count();sent=controls_sent()
    pg.evaluate("fixtureVisible(false)");pg.evaluate("fixtureVisible(true)")
    pg.mouse.up()
    assert action_count()==n and controls_sent()==sent and pg.locator("#screen").is_hidden()
    fresh();pg.locator("#mode").select_option("tap")
    box=pg.locator("#screen").bounding_box();pg.locator("#screen").click(position={"x":int(box["width"]*.7),"y":int(box["height"]*.5)});ready()
    assert action_count()==n+1 and d.actions[-1][0]=="tap"
    # Pre-hide decode becoming ready late must never authorize input.
    pg.evaluate("fixtureHold()");pg.locator("#refresh").click();wait(pg,"()=>fixtureWaiting()>0")
    pg.evaluate("fixtureVisible(false)");pg.evaluate("fixtureVisible(true)");pg.evaluate("fixtureRelease()");idle()
    assert pg.locator("#screen").is_hidden() and pg.locator("#write").is_disabled()
    # A failed refresh after return remains unavailable; no blind input.
    pg.route("**/v2/local/frame",lambda route:route.abort(),times=1)
    pg.locator("#refresh").click();idle()
    assert pg.locator("#screen").is_hidden() and pg.locator("#write").is_disabled()
    fresh()
    # Transport + decode time counts against the server's max-age window.
    pg.evaluate("fixtureHold()");pg.locator("#refresh").click();wait(pg,"()=>fixtureWaiting()>0")
    pg.evaluate("fixtureAdvance(16000)");pg.evaluate("fixtureRelease()");idle()
    assert pg.locator("#screen").is_hidden() and "expired during decode" in pg.locator("#frame").inner_text()
    fresh()
    # Old decode after disconnect/reconnect cannot reactivate a different role.
    pg.evaluate("fixtureHold()");pg.locator("#refresh").click();wait(pg,"()=>fixtureWaiting()>0")
    pg.locator("#disconnect").click();connect(observer,False);before=pg.locator("#frame").inner_text()
    pg.evaluate("fixtureRelease()");pg.wait_for_timeout(300)
    assert pg.locator("#frame").inner_text()==before and pg.locator("#mode").is_disabled()
    pg.locator("#disconnect").click();connect(operator)
    # A restarted process with the same local credential requires a new session binding.
    host.session=uuid.uuid4().hex
    pg.locator("#refresh").click();wait(pg,"()=>document.querySelector('#frame').textContent.includes('reconnect required')")
    assert pg.locator("#write").is_disabled() and pg.locator("#refresh").is_disabled()
    pg.locator("#disconnect").click();connect(operator)
    # Recover a committed receipt after the reply is held and session disconnected.
    held=[]
    def hold_control(route):held.append((route,route.fetch()))
    pg.route("**/v2/local/control",hold_control,times=1)
    n=action_count();sent=controls_sent();pg.locator("#text").fill("ONE COMMITTED FIXTURE");pg.locator("#write").click()
    until=time.monotonic()+10
    while not held and time.monotonic()<until:pg.wait_for_timeout(80)
    assert held and action_count()==n+1
    pg.evaluate("fixtureVisible(false)");pg.evaluate("fixtureVisible(true)")
    pg.locator("#disconnect").click()
    pg.locator("#token").fill(operator);pg.locator("#connect").click()
    wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#recover').disabled")
    assert pg.locator("#mode").is_disabled()
    held[0][0].fulfill(response=held[0][1]);pg.wait_for_timeout(300)
    assert pg.locator("#mode").is_disabled() and "Unresolved input" in pg.locator("#operation").inner_text()
    pg.locator("#recover").click();ready()
    assert action_count()==n+1 and controls_sent()==sent+1 and "Recovered committed" in pg.locator("#operation").inner_text()
    # Restore from browser history is another lifecycle invalidation.
    pg.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
    assert pg.locator("#screen").is_hidden() and pg.locator("#mode").is_disabled()
    fresh()
    # Damaged local receipt state is not silently discarded on reconnect.
    pg.evaluate("sessionStorage.setItem('vlaptop-local-owner-operation',JSON.stringify({id:'',unresolved:true}))")
    pg.locator("#disconnect").click();pg.locator("#token").fill(operator);pg.locator("#connect").click()
    wait(pg,"()=>document.querySelector('#status').textContent.includes('receipt state unreadable')")
    assert pg.locator("#screen").is_hidden() and pg.locator("#mode").is_disabled() and action_count()==n+1
    assert not errors,errors
    assert pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    print(f"{width}: native synthetic portal background gate, stale touch/text denied, capture canceled, delayed decode/TTL, role switch, host restart, one lost-reply receipt, history return, corrupt local receipt fail closed")
   finally:b.close();http.shutdown();http.server_close()
