"""Real Fleet portal: revoked grant fences display, transport timeouts recover safely."""
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright, Error as PlaywrightError
from vlaptop.fleet import Fleet
from vlaptop.governed import server

def wait(page,condition,timeout=25):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if page.evaluate(condition):return
        page.wait_for_timeout(80)
    raise AssertionError(condition+" / "+page.locator("#status").inner_text()+" / "+page.locator("#operation").inner_text())

with sync_playwright() as p:
 for width in tuple(map(int,os.environ.get("VLAPTOP_TEST_WIDTHS","1280,390").split(","))):
  with TemporaryDirectory() as tmp:
   admin="fixture-"+"a"*40;fleet=Fleet(tmp,admin)
   seat=fleet.dispatch("POST","/v2/admin/seats",{"name":"liveness-fixture"},admin)[1]["seat"]
   def grant(principal="operator",role="operator"):
    return fleet.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":principal,"role":role},admin)[1]
   a,b,observer=grant(),grant(),grant("watch","observer")
   http=server(fleet,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=http.serve_forever,daemon=True).start()
   base="http://127.0.0.1:"+str(http.server_port)
   browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   page=ctx.new_page();frames=[];writes=[];errors=[]
   paths=("/v1/vcomp/memory","/v1/screen/type","/v1/screen/touch","/v2/seat/control")
   def requests(r):
    if r.method!="POST":return
    path=r.url.removeprefix(base)
    if path=="/v1/screen/see":frames.append(r.post_data_json)
    if path in paths:writes.append(r.post_data_json)
   page.on("request",requests);page.on("pageerror",lambda err:errors.append(str(err)))
   def connect(g):
    page.locator("#token").fill(g["token"]);page.locator("#connect").click()
    wait(page,"()=>!document.querySelector('#connect').disabled && !document.querySelector('#screen').hidden")
   def ready():wait(page,"()=>!document.querySelector('#type').disabled && !document.querySelector('#save').disabled")
   def drafts(note,text):
    page.locator("#note").fill(note);page.locator("#text").fill(text)
   def expect(note,text):
    assert (page.locator("#note").input_value(),page.locator("#text").input_value())==(note,text)
   def revoke(g):assert fleet.dispatch("POST","/v2/admin/revoke",{"grant_id":g["grant_id"]},admin)[0]==200
   def blocked():
    assert page.locator("#screen").is_hidden() and page.locator("#save").is_disabled() and page.locator("#type").is_disabled()
    assert page.locator("#live").is_disabled() and "off" in page.locator("#live").inner_text()
    assert "reconnect" in page.locator("#status").inner_text().lower()
    assert "No authenticated session" in page.locator("#session-info").inner_text()
    expect("","")
   try:
    page.goto(base);connect(a);ready();drafts("private-note","private-keyboard")
    page.locator("#live").click();revoke(a)
    wait(page,"()=>document.querySelector('#status').textContent.includes('expired') || document.querySelector('#status').textContent.includes('reconnect')")
    blocked();n=len(frames);page.wait_for_timeout(1900);assert len(frames)==n and not writes
    # Same operator reconnect restores private drafts only after authenticated fresh image.
    connect(b);ready();expect("private-note","private-keyboard")
    # An actual stalled read is aborted, releasing busy without reopening stale input.
    held=[]
    page.route("**/v1/screen/see",lambda route:held.append(route),times=1)
    n=len(frames);page.locator("#refresh").click()
    wait(page,"()=>!document.querySelector('#connect').disabled && document.querySelector('#status').textContent.includes('timed out')",20)
    assert len(frames)==n+1 and page.locator("#type").is_disabled()
    assert "stale" in page.locator("#frame-status").inner_text().lower()
    expect("private-note","private-keyboard")
    # Release the intercepted read after the browser has already aborted it.
    try:held.pop().abort()
    except PlaywrightError:pass
    # A later explicit refresh is independent.
    page.locator("#refresh").click();ready();expect("private-note","private-keyboard")
    # Commit on real server but hold response beyond the transport deadline.
    lost=[]
    def hold_reply(route):
     r=route.fetch();assert r.status==200 and r.json()["operation"]["state"]=="committed";lost.append((route,r))
    page.route("**/v1/vcomp/memory",hold_reply,times=1)
    n=len(writes);page.locator("#save").click()
    wait(page,"()=>!document.querySelector('#recover').disabled && document.querySelector('#operation').textContent.includes('verify receipt before retrying')",25)
    assert len(writes)==n+1 and page.locator("#save").is_disabled()
    # Revoke while receipt is pending. An actual 401 on refresh must hide the seat;
    # local pending operation metadata survives reauth and recovery must not resend.
    revoke(b);page.locator("#refresh").click()
    wait(page,"()=>document.querySelector('#status').textContent.includes('reconnect')");blocked()
    c=grant();connect(c);expect("private-note","private-keyboard")
    assert page.locator("#save").is_disabled()
    page.locator("#recover").click();ready();expect("","private-keyboard")
    assert len(writes)==n+1
    # An abandoned response cannot unlock or erase a newer input.
    route,response=lost.pop()
    try:route.fulfill(response=response)
    except PlaywrightError:pass
    page.wait_for_timeout(150);expect("","private-keyboard");assert len(writes)==n+1
    # Observer revocation fences a stale image too.
    page.locator("#disconnect").click();connect(observer);revoke(observer)
    page.locator("#refresh").click();wait(page,"()=>document.querySelector('#status').textContent.includes('reconnect')");blocked()
    assert not errors,errors
    assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    print(f"{width}: real revocation stops Live and masks seat, read timeout releases busy, committed mutation timeout + revoke/reconnect recovers exact receipt once, observer revoked")
   finally:
    browser.close();http.shutdown();http.server_close()
