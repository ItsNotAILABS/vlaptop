"""Actual loopback shared-seat portal: stale visual input never changes a newer seat."""
import os,time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server

def wait(pg,condition,timeout=25):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if pg.evaluate(condition):return
        pg.wait_for_timeout(80)
    raise AssertionError(condition+" / "+pg.locator("#frame-status").inner_text()+" / "+pg.locator("#status").inner_text())

with sync_playwright() as p:
 for width in (1280,390):
  with TemporaryDirectory() as tmp:
   admin="fixture-"+"a"*40;f=Fleet(tmp,admin)
   _,s=f.dispatch("POST","/v2/admin/seats",{"name":"same-seat-fixture"},admin);seat=s["seat"]
   def grant(name,role="operator"):
       return f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":name,"role":role},admin)[1]["token"]
   a,b,observer=grant("a"),grant("b"),grant("watch","observer")
   http=server(f,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=http.serve_forever,daemon=True).start()
   base="http://127.0.0.1:"+str(http.server_port)
   browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   pg=ctx.new_page();errors=[];mutations=[];seen=[]
   pg.on("pageerror",lambda e:errors.append(str(e)))
   def request(r):
       path=r.url.removeprefix(base)
       if r.method=="POST" and path in ("/v1/screen/type","/v1/screen/touch","/v2/seat/control"):
           mutations.append((path,r.post_data_json))
       if r.method=="POST" and path=="/v1/screen/see":seen.append(r.post_data_json)
   pg.on("request",request)
   def ready():wait(pg,"()=>!document.querySelector('#type').disabled")
   def refresh():pg.locator("#refresh").click();ready()
   def connect(token):
       pg.locator("#token").fill(token);pg.locator("#connect").click()
       wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled")
   def state():return f.dispatch("POST","/v1/vcomp/sense",{},a)[1]
   serial=[0]
   def other(body):
       serial[0]+=1
       return f.dispatch("POST","/v2/seat/control",{"operation_id":"other-"+str(serial[0]),**body},b)
   def stale():
       wait(pg,"()=>document.querySelector('#operation').textContent.includes('committed refusal') && document.querySelector('#frame-status').textContent.includes('input not applied')")
       assert pg.locator("#type").is_disabled()
   try:
    pg.goto(base);connect(a);ready()
    assert seen[-1]=={"which":"machine","guarded_input":True,"compact_frame":True}
    assert "frame-bound input" in pg.locator("#frame-status").inner_text()
    # Same reproduced case: B changes focus after A's decoded Field frame.
    assert other({"action":"focus","target":"Console"})[0]==200
    before=state();pg.locator("#text").fill("STALE DRAFT");pg.locator("#type").click();stale()
    after=state();assert before["field"]==after["field"] and before["console"]==after["console"]
    assert pg.locator("#text").input_value()=="STALE DRAFT" and "frame_guard" in mutations[-1][1]
    refresh();assert "Focused Console" in pg.locator("#workspace-info").inner_text()
    pg.locator("#focus-editor").click();ready()
    pg.locator("#text").fill("CURRENT");pg.locator("#type").click();ready();assert state()["field"]=="CURRENT"
    # B modifies selection while A's previous UI is still visible; keys cannot act.
    assert other({"action":"key","key":"Home"})[0]==200
    before=state();pg.locator("#key-back").click();stale();assert state()["field"]==before["field"]
    refresh()
    # A pointer gesture against older pixels is refused.
    assert other({"action":"move","nx":.13,"ny":.87})[0]==200
    before=state();box=pg.locator("#screen").bounding_box();pg.locator("#screen").click(position={"x":int(box["width"]*.4),"y":int(box["height"]*.25)})
    stale();after=state();assert after["workspace"]==before["workspace"] and after["field"]==before["field"]
    refresh()
    # Refusal itself is durable even when browser loses the reply.
    assert other({"action":"focus","target":"Console"})[0]==200
    def drop(route):
       r=route.fetch();assert r.status==409 and r.json()["not_started"] is True;route.abort()
    pg.route("**/v1/screen/type",drop,times=1);n=len(mutations)
    pg.locator("#text").fill("RECOVER STALE DRAFT");pg.locator("#type").click()
    wait(pg,"()=>document.querySelector('#operation').textContent.includes('verify receipt before retrying') && !document.querySelector('#recover').disabled")
    assert len(mutations)==n+1 and pg.locator("#type").is_disabled()
    pg.locator("#recover").click();ready()
    assert "committed refusal" in pg.locator("#operation").inner_text() and len(mutations)==n+1
    assert pg.locator("#text").input_value()=="RECOVER STALE DRAFT" and "RECOVER STALE DRAFT" not in state()["console"]
    # If frame digest is wrong, the client never enables input.
    def corrupt(route):
       r=route.fetch();d=r.json();d["frame_guard"]["image_sha256"]="0"*64;route.fulfill(status=200,json=d)
    pg.route("**/v1/screen/see",corrupt,times=1);pg.locator("#refresh").click()
    wait(pg,"()=>document.querySelector('#status').textContent.includes('Virtual frame digest mismatch')")
    assert pg.locator("#type").is_disabled()
    refresh()
    # Expired on host even though client is newly rendered; server still refuses.
    clock=[1000];f.seats[seat]._frame_clock=lambda:clock[0]
    refresh();clock[0]+=30
    before=state();pg.locator("#text").fill("EXPIRED");pg.locator("#type").click();stale();assert state()["console"]==before["console"]
    refresh()
    pg.locator("#disconnect").click();connect(observer)
    assert pg.locator("#type").is_disabled() and not seen[-1].get("guarded_input",False)
    assert pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    assert not errors,errors
    print(f"{width}: actual shared-seat stale text/key/touch refused; fresh focus succeeds; lost refusal receipt, digest corruption, server expiry, observer isolation")
   finally:browser.close();http.shutdown();http.server_close()
