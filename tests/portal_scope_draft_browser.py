"""Actual loopback authentication boundaries preserve same-scope drafts only."""
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server

def wait(page, condition):
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        if page.evaluate(condition):
            return
        page.wait_for_timeout(60)
    raise AssertionError(condition+" / "+page.locator("#status").inner_text())

with sync_playwright() as p:
 for width in tuple(map(int,os.environ.get("VLAPTOP_TEST_WIDTHS","1280,390").split(","))):
  with TemporaryDirectory() as tmp:
   admin="fixture-"+"a"*40; fleet=Fleet(tmp,admin)
   def seat(name):return fleet.dispatch("POST","/v2/admin/seats",{"name":name},admin)[1]["seat"]
   a,b=seat("scope-alpha"),seat("scope-beta")
   def grant(s,principal,role="operator"):return fleet.dispatch("POST","/v2/admin/grants",{"seat":s,"principal":principal,"role":role},admin)[1]["token"]
   ka,ka2,kb,kobs,kother=grant(a,"alice"),grant(a,"alice"),grant(b,"alice"),grant(a,"alice","observer"),grant(a,"bob")
   http=server(fleet,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=http.serve_forever,daemon=True).start()
   base="http://127.0.0.1:"+str(http.server_port)
   browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   page=ctx.new_page();writes=[];errors=[]
   paths=("/v1/vcomp/memory","/v1/screen/type","/v1/screen/touch","/v2/seat/control")
   page.on("request",lambda r:writes.append(r.post_data_json) if r.method=="POST" and r.url.removeprefix(base) in paths else None)
   page.on("pageerror",lambda err:errors.append(str(err)))
   def connect(k,success=True):
    page.locator("#token").fill(k);page.locator("#connect").click()
    wait(page,"()=>!document.querySelector('#connect').disabled")
    if success:assert not page.locator("#screen").is_hidden()
   def drafts(note,text):
    page.locator("#note").fill(note);page.locator("#text").fill(text)
   def expect(note,text):
    actual=(page.locator("#note").input_value(),page.locator("#text").input_value())
    assert actual==(note,text),(actual,(note,text))
   def ready():wait(page,"()=>!document.querySelector('#type').disabled && !document.querySelector('#save').disabled")
   try:
    page.goto(base);connect(ka);ready();drafts("private-a","keyboard-a")
    # Same principal but *different* exact seat must not retain either input.
    connect(kb);ready();expect("","")
    drafts("private-b","keyboard-b")
    connect(ka);ready();expect("","")
    # Same seat, same principal, changed role still cannot see drafts.
    drafts("observer-private","observer-keyboard")
    connect(kobs);expect("","");assert page.locator("#type").is_disabled()
    connect(ka);ready();expect("","")
    # Different principal same seat must not inherit input.
    drafts("principal-private","principal-keyboard")
    connect(kother);ready();expect("","")
    connect(ka);ready()
    # Failed auth hides drafts; rotating credential back to same exact operator restores them.
    drafts("resume-note","resume-keyboard")
    connect("invalid-fixture-credential",False);expect("","")
    assert page.locator("#screen").is_hidden() and "No authenticated session" in page.locator("#session-info").inner_text()
    connect(ka2);ready();expect("resume-note","resume-keyboard")
    # Lost committed reply retains a receipt association across same-scope re-authentication.
    def drop(route):
     r=route.fetch();assert r.status==200 and r.json()["operation"]["state"]=="committed";route.abort()
    page.route("**/v1/vcomp/memory",drop,times=1);n=len(writes)
    page.locator("#save").click()
    wait(page,"()=>document.querySelector('#operation').textContent.includes('verify receipt before retrying') && !document.querySelector('#recover').disabled")
    assert len(writes)==n+1
    connect(ka);expect("resume-note","resume-keyboard")
    assert page.locator("#type").is_disabled()
    page.locator("#recover").click();ready()
    expect("","resume-keyboard");assert len(writes)==n+1
    assert "resume-keyboard" not in page.evaluate("()=>Object.values(sessionStorage).join('|')")
    # A late session reply after explicit Disconnect cannot restore a quarantined draft.
    drafts("late-note","late-keyboard")
    def delayed(route):
     r=route.fetch();expect("","")
     page.locator("#disconnect").click()
     route.fulfill(response=r)
    page.route("**/v2/session",delayed,times=1)
    page.locator("#token").fill(ka2);page.locator("#connect").click()
    wait(page,"()=>!document.querySelector('#connect').disabled")
    expect("","");assert page.locator("#screen").is_hidden()
    connect(ka);ready();expect("","")
    assert len(writes)==n+1 and not errors,errors
    assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    print(f"{width}: exact same operator reconnect preserves draft+receipt; cross-seat/principal/observer, failed auth and late disconnect hide or discard drafts; no resend")
   finally:
    browser.close();http.shutdown();http.server_close()
