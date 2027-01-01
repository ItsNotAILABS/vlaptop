from fleet_rate_fixture import set_rate,clear_rate
"""Actual virtual Fleet grant quota: stop polling, preserve work, resume on fresh frame."""
import os,time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from playwright.sync_api import sync_playwright, Error as PlaywrightError
import vlaptop.fleet as fleet_module
from vlaptop.fleet import Fleet
from vlaptop.governed import server

def wait(page,condition,timeout=20):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if page.evaluate(condition):return
        page.wait_for_timeout(65)
    raise AssertionError(condition+" / "+page.locator("#status").inner_text()+" / "+page.locator("#frame-status").inner_text())

with sync_playwright() as p:
 for width in tuple(map(int,os.environ.get("VLAPTOP_TEST_WIDTHS","1280,390").split(","))):
  with TemporaryDirectory() as tmp:
   # Only Fleet's wall-clock is controlled; browser timers and other host
   # monotonic frame/operation clocks are real. Each quota wait is ~5 seconds.
   origin=[time.time(),time.monotonic()]
   def wall():return origin[0]+time.monotonic()-origin[1]
   fleet_module.time=SimpleNamespace(time=wall)
   def near_reset():
    current=max(int(wall()),int(time.time()));target=current//60*60+55
    if target<current:target+=60
    origin[:]=[target,time.monotonic()]
   admin="fixture-"+"a"*40;f=Fleet(tmp,admin)
   seat=f.dispatch("POST","/v2/admin/seats",{"name":"quota-fixture"},admin)[1]["seat"]
   def grant(principal,role="operator"):
    return f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":principal,"role":role},admin)[1]
   operator,observer,unknown=grant("operator"),grant("observer","observer"),grant("unknown")
   http=server(f,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=http.serve_forever,daemon=True).start()
   base="http://127.0.0.1:"+str(http.server_port)
   browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   page=ctx.new_page();requests=[];refusals=[];errors=[]
   page.add_init_script("""(() => {let hidden=false;Object.defineProperty(document,'hidden',{get:()=>hidden});window.fixtureHidden=v=>{hidden=v;document.dispatchEvent(new Event('visibilitychange'));};})();""")
   def on_request(r):
    path=r.url.removeprefix(base)
    if path.startswith("/v1/") or path.startswith("/v2/"):requests.append((r.method,path,r.post_data_json if r.method=="POST" else None))
   page.on("request",on_request);page.on("pageerror",lambda err:errors.append(str(err)))
   def connect(g):
    page.locator("#token").fill(g["token"]);page.locator("#connect").click()
    wait(page,"()=>!document.querySelector('#connect').disabled && !document.querySelector('#screen').hidden")
   def ready():wait(page,"()=>!document.querySelector('#type').disabled && !document.querySelector('#save').disabled")
   def writes():return [x for x in requests if x[0]=="POST" and x[1] in ("/v1/vcomp/memory","/v1/screen/type","/v1/screen/touch","/v2/seat/control")]
   def quota(g,route):
    near_reset();set_rate(f,g["grant_id"],int(wall())//60,120)
    r=route.fetch();assert r.status==429;refusals.append(r.json());route.fulfill(response=r)
   def paused():
    wait(page,"()=>document.querySelector('#status').textContent.toLowerCase().includes('quota exceeded')")
    assert page.locator("#type").is_disabled() and page.locator("#save").is_disabled()
    assert page.locator("#refresh").is_disabled() and page.locator("#recover").is_disabled()
   def expect_drafts():assert page.locator("#note").input_value()=="quota-note" and page.locator("#text").input_value()=="quota-keys"
   try:
    page.goto(base);connect(operator);ready()
    page.locator("#note").fill("previous");page.locator("#save").click();ready()
    previous=writes()[-1][2]["operation_id"];n=len(writes())
    page.locator("#note").fill("quota-note");page.locator("#text").fill("quota-keys")
    page.route("**/v1/screen/see",lambda route:quota(operator,route),times=1)
    page.locator("#live").click()
    wait(page,"()=>document.querySelector('#status').textContent.toLowerCase().includes('quota exceeded')")
    before=len(requests);page.wait_for_timeout(2000)
    # Original bug: repeat Live request while the same actual quota window remains.
    assert len(requests)==before,"Live retried during the host's actual quota window"
    paused();expect_drafts();assert 1<=refusals[-1]["retry_after_seconds"]<=5
    # Programmatic old controls and app background/foreground cannot bypass pause.
    page.evaluate("""()=>{document.querySelector('#refresh').onclick();document.querySelector('#save').onclick();window.fixtureHidden(true);window.fixtureHidden(false);}""")
    page.wait_for_timeout(300);assert len(requests)==before and len(writes())==n
    ready();assert len(requests)>before and len(writes())==n;expect_drafts()
    assert previous in page.locator("#operation").inner_text()
    page.locator("#live").click()
    # Real quota rejection before mutation admission preserves previous receipt
    # and exact drafts; with Live off only explicit refresh and Save can resume.
    page.route("**/v1/vcomp/memory",lambda route:quota(operator,route),times=1)
    page.locator("#save").click();paused();assert len(writes())==n+1
    rejected=writes()[-1][2]["operation_id"]
    assert refusals[-1]["admission"]["operation_id"]==rejected
    expect_drafts();before=len(requests)
    page.wait_for_timeout(1800);assert len(requests)==before
    wait(page,"()=>!document.querySelector('#refresh').disabled",12)
    assert page.locator("#type").is_disabled() and len(requests)==before
    assert f.dispatch("GET","/v1/vcomp/operation?id="+rejected,{},operator["token"])[0]==404
    page.locator("#refresh").click();ready();expect_drafts()
    page.locator("#save").click();ready()
    assert len(writes())==n+2 and writes()[-1][2]["operation_id"]!=rejected
    assert page.locator("#note").input_value()=="" and page.locator("#text").input_value()=="quota-keys"
    # Observer's Live quota also pauses; no control becomes available.
    page.locator("#disconnect").click();connect(observer)
    page.route("**/v1/screen/see",lambda route:quota(observer,route),times=1)
    page.locator("#live").click();paused();before=len(requests)
    page.wait_for_timeout(1800);assert len(requests)==before
    wait(page,"()=>!document.querySelector('#refresh').disabled",12)
    assert page.locator("#type").is_disabled() and len(writes())==n+2
    # A late quota response from an explicitly disconnected session is fenced
    # and cannot pause a freshly authenticated different operator.
    page.locator("#disconnect").click();connect(unknown);ready()
    def late(route):
     near_reset();set_rate(f,unknown["grant_id"],int(wall())//60,120)
     r=route.fetch();assert r.status==429
     page.locator("#disconnect").click();connect(operator)
     try:route.fulfill(response=r)
     except PlaywrightError:pass
    page.route("**/v1/screen/see",late,times=1);page.locator("#refresh").click()
    ready();assert not page.locator("#refresh").is_disabled() and len(writes())==n+2
    # A current 429 without the exact pre-admission marker imposes cooldown
    # but does not clear an uncertain mutation after transport/proxy corruption.
    page.locator("#disconnect").click();clear_rate(f,unknown["grant_id"]);connect(unknown);ready()
    page.locator("#note").fill("unknown-quota")
    def malformed(route):
     near_reset();set_rate(f,unknown["grant_id"],int(wall())//60,120)
     r=route.fetch();assert r.status==429
     d=r.json();d.pop("admission");route.fulfill(status=429,json=d)
    page.route("**/v1/vcomp/memory",malformed,times=1);page.locator("#save").click();paused()
    assert len(writes())==n+3
    wait(page,"()=>!document.querySelector('#recover').disabled",12)
    assert page.locator("#save").is_disabled() and page.locator("#note").input_value()=="unknown-quota"
    page.locator("#recover").click()
    wait(page,"()=>document.querySelector('#status').textContent.includes('operation not found')")
    assert page.locator("#save").is_disabled() and len(writes())==n+3
    assert not errors,errors
    assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    print(f"{width}: actual Fleet 429 suspends Live/read/input, hide/show and direct controls cannot bypass, fresh frame after reset; quota-refused mutation preserves draft/prior receipt, no resend; observer paused")
   finally:browser.close();http.shutdown();http.server_close();fleet_module.time=time
