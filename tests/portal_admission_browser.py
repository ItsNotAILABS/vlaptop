from fleet_rate_fixture import set_rate,clear_rate
"""Real Fleet portal: definitive pre-admission refusal never traps the operator."""
import os,time
from types import SimpleNamespace
import vlaptop.fleet as fleet_module
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server

def wait(page,condition,timeout=25):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if page.evaluate(condition):return
        page.wait_for_timeout(70)
    raise AssertionError(condition+" / "+page.locator("#status").inner_text()+" / "+page.locator("#operation").inner_text())

with sync_playwright() as p:
 for width in tuple(map(int,os.environ.get("VLAPTOP_TEST_WIDTHS","1280,390").split(","))):
  with TemporaryDirectory() as tmp:
   admin="fixture-"+"a"*40;fleet=Fleet(tmp,admin)
   seat=fleet.dispatch("POST","/v2/admin/seats",{"name":"admission-fixture"},admin)[1]["seat"]
   def grant(principal="operator"):
    return fleet.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":principal,"role":"operator"},admin)[1]
   a,b,c,d,e1,e2,f1,f2=grant(),grant(),grant("other"),grant("other"),grant("empty"),grant("empty"),grant("lost"),grant("lost")
   http=server(fleet,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=http.serve_forever,daemon=True).start()
   base="http://127.0.0.1:"+str(http.server_port)
   browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   page=ctx.new_page();writes=[];errors=[];rejections=[]
   page.on("request",lambda r:writes.append(r.post_data_json) if r.method=="POST" and r.url==base+"/v1/vcomp/memory" else None)
   page.on("pageerror",lambda err:errors.append(str(err)))
   def connect(g):
    page.locator("#token").fill(g["token"]);page.locator("#connect").click();wait(page,"()=>!document.querySelector('#connect').disabled && !document.querySelector('#screen').hidden")
   def ready():wait(page,"()=>!document.querySelector('#type').disabled && !document.querySelector('#save').disabled",10)
   def drafts(note,text):
    page.locator("#note").fill(note);page.locator("#text").fill(text)
   def expect(note,text):
    assert (page.locator("#note").input_value(),page.locator("#text").input_value())==(note,text)
   def revoke(g):assert fleet.dispatch("POST","/v2/admin/revoke",{"grant_id":g["grant_id"]},admin)[0]==200
   def operation(g,ident):return fleet.dispatch("GET","/v1/vcomp/operation?id="+ident,{},g["token"])
   def notes(g):return fleet.dispatch("GET","/v1/vcomp/memory",{},g["token"])[1]["notes"]
   def capture(route):
    r=route.fetch();rejections.append((r.status,r.json()));route.fulfill(response=r)
   try:
    page.goto(base);connect(a);ready()
    page.locator("#note").fill("committed-prev");page.locator("#save").click();ready()
    previous=writes[-1]["operation_id"]
    drafts("not-admitted","unsent-keys");n=len(writes);revoke(a)
    page.route("**/v1/vcomp/memory",capture,times=1);page.locator("#save").click()
    wait(page,"()=>document.querySelector('#status').textContent.includes('reconnect')")
    assert len(writes)==n+1 and page.locator("#screen").is_hidden()
    rejected=writes[-1]["operation_id"];assert operation(b,rejected)[0]==404
    connect(b);expect("not-admitted","unsent-keys")
    # The old portal remains trapped here, awaiting an ID never admitted.
    if page.locator("#save").is_disabled():
     page.locator("#recover").click();wait(page,"()=>document.querySelector('#status').textContent.includes('operation not found')")
     raise AssertionError("definite pre-admission 401 trapped portal on missing receipt")
    ready();assert len(writes)==n+1
    assert previous in page.locator("#operation").inner_text()
    assert rejections[-1]==(401,{"ok":False,"error":"invalid or expired credential","admission":{"schema":"vlaptop.operation-admission.v1","operation_id":rejected,"path":"/v1/vcomp/memory","state":"not_started","reason":"credential"}})
    assert [x["text"] for x in notes(b)]==["committed-prev"]
    # Explicit new operation only after reconnect; no automatic replay.
    page.locator("#save").click();ready();assert len(writes)==n+2;expect("","unsent-keys")
    drafts("quota-draft","quota-keys");n=len(writes)
    def quota(route):
     # Actual Fleet gate, a near-boundary quota window to avoid a long fixture.
     clock=int(time.time())//60*60+57
     clock_start=time.monotonic()
     fleet_module.time=SimpleNamespace(time=lambda:clock+(time.monotonic()-clock_start))
     try:
      set_rate(fleet,b["grant_id"],clock//60,120)
      capture(route)
     finally:
      clear_rate(fleet,b["grant_id"])
    page.route("**/v1/vcomp/memory",quota,times=1);page.locator("#save").click()
    wait(page,"()=>document.querySelector('#status').textContent.includes('quota exceeded') && !document.querySelector('#connect').disabled")
    assert len(writes)==n+1 and page.locator("#save").is_disabled()
    assert "not started" in page.locator("#operation").inner_text()
    refused=writes[-1]["operation_id"]
    assert rejections[-1][0]==429 and rejections[-1][1]["admission"]["operation_id"]==refused
    assert operation(b,refused)[0]==404;expect("quota-draft","quota-keys")
    assert [x["text"] for x in notes(b)]==["committed-prev","not-admitted"]
    wait(page,"()=>!document.querySelector('#refresh').disabled")
    page.locator("#refresh").click();ready();expect("quota-draft","quota-keys")
    # A malformed proof may not untrap an unknown operation; fail closed.
    page.locator("#disconnect").click();connect(c);ready();drafts("unknown-refusal","unknown-keys");revoke(c)
    def corrupt(route):
     r=route.fetch();data=r.json();data["admission"]["operation_id"]="other-attempt"
     route.fulfill(status=r.status,json=data)
    n=len(writes);page.route("**/v1/vcomp/memory",corrupt,times=1);page.locator("#save").click()
    wait(page,"()=>document.querySelector('#status').textContent.includes('reconnect')")
    connect(d);expect("unknown-refusal","unknown-keys")
    assert page.locator("#save").is_disabled()
    page.locator("#recover").click();wait(page,"()=>document.querySelector('#status').textContent.includes('operation not found')")
    assert page.locator("#save").is_disabled() and len(writes)==n+1
    # A proven first-attempt refusal restores an empty receipt state.
    page.locator("#disconnect").click();connect(e1);ready();drafts("first-note","first-keys");revoke(e1)
    n=len(writes);page.locator("#save").click()
    wait(page,"()=>document.querySelector('#status').textContent.includes('reconnect')")
    connect(e2);ready();expect("first-note","first-keys")
    assert page.locator("#recover").is_disabled() and len(writes)==n+1
    # Losing the proof entirely is uncertainty, even if the fixture knows it was refused.
    page.locator("#disconnect").click();connect(f1);ready();drafts("lost-proof","lost-keys");revoke(f1)
    def drop(route):
     r=route.fetch();assert r.status==401 and r.json()["admission"]["state"]=="not_started";route.abort()
    n=len(writes);page.route("**/v1/vcomp/memory",drop,times=1);page.locator("#save").click()
    wait(page,"()=>document.querySelector('#operation').textContent.includes('verify receipt before retrying') && !document.querySelector('#recover').disabled")
    page.locator("#refresh").click();wait(page,"()=>document.querySelector('#status').textContent.includes('reconnect')")
    connect(f2);expect("lost-proof","lost-keys")
    assert page.locator("#save").is_disabled() and len(writes)==n+1
    page.locator("#recover").click();wait(page,"()=>document.querySelector('#status').textContent.includes('operation not found')")
    assert page.locator("#save").is_disabled()
    assert not errors,errors
    assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    print(f"{width}: exact pre-admission 401/429 releases pending only for received proof; previous receipt/drafts retained, explicit new save, malformed proof and 404 fail closed, no replay")
   finally:
    browser.close();http.shutdown();http.server_close();fleet_module.time=time
