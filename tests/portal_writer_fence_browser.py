"""Actual browser and two loopback Fleet instances sharing a durable seat."""
import os,time,sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server

class SwitchableHost:
    def __init__(self,fleet):self.current=fleet
    def dispatch(self,*args,**kwargs):return self.current.dispatch(*args,**kwargs)


def wait(page,condition):
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        if page.evaluate(condition):return
        page.wait_for_timeout(50)
    raise AssertionError(condition+" / "+page.locator("#operation").inner_text()+" / "+page.locator("#status").inner_text())

with sync_playwright() as p:
 for width in tuple(map(int,os.environ.get("VLAPTOP_TEST_WIDTHS","1280,390").split(","))):
  with TemporaryDirectory() as tmp:
   admin="fixture-"+"a"*40;old=Fleet(tmp,admin);seat=old.dispatch("POST","/v2/admin/seats",{"name":"writer-fixture"},admin)[1]["seat"]
   token=old.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"owner","role":"operator"},admin)[1]["token"]
   router=SwitchableHost(old);service=server(router,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=service.serve_forever,daemon=True).start()
   base="http://127.0.0.1:"+str(service.server_port);browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--no-zygote"])
   ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   page=ctx.new_page();writes=[];errors=[]
   page.on("request",lambda r:writes.append((r.url.removeprefix(base),r.post_data_json)) if r.method=="POST" and r.url.removeprefix(base) in ("/v1/vcomp/memory","/v1/screen/type","/v2/seat/control") else None);page.on("pageerror",lambda e:errors.append(str(e)))
   def ready():wait(page,"()=>!document.querySelector('#save').disabled && !document.querySelector('#type').disabled")
   def connect():page.locator("#token").fill(token);page.locator("#connect").click();ready()
   try:
    page.goto(base);connect();page.locator("#text").fill("before");page.locator("#type").click();ready();first=writes[-1][1]["operation_id"]
    # Another server claims this seat database, but the browser's existing
    # connection still reaches the superseded process until the router changes.
    current=Fleet(tmp,admin);seen=current.dispatch("POST","/v1/vcomp/sense",{},token);assert seen[0]==200 and seen[1]["field"]=="before"
    page.locator("#note").fill("retain after writer change");page.locator("#text").fill("after");page.locator("#save").click()
    wait(page,"()=>document.querySelector('#screen').hidden && document.querySelector('#status').textContent.includes('writer changed') && document.querySelector('#operation').textContent.includes('not started')")
    denied=writes[-1][1]["operation_id"];assert current.dispatch("GET","/v1/vcomp/operation?id="+denied,{},token)[0]==404
    assert page.locator("#save").is_disabled() and page.locator("#type").is_disabled()
    assert len(writes)==2
    # A mistaken reconnect to the old server must also retain the same
    # scope's exact drafts, not reveal a stale frame or send a mutation.
    page.locator("#token").fill(token);page.locator("#connect").click()
    wait(page,"()=>!document.querySelector('#connect').disabled && document.querySelector('#screen').hidden && document.querySelector('#status').textContent.toLowerCase().includes('writer superseded')")
    assert len(writes)==2
    router.current=current;connect();assert len(writes)==2
    assert page.locator("#note").input_value()=="retain after writer change" and page.locator("#text").input_value()=="after"
    page.locator("#recover").click();wait(page,"()=>document.querySelector('#operation').textContent.includes('committed') && !document.querySelector('#save').disabled")
    assert first in page.locator("#operation").inner_text();assert len(writes)==2
    page.locator("#save").click();ready();page.locator("#type").click();ready()
    assert len(writes)==4 and current.dispatch("POST","/v1/vcomp/sense",{},token)[1]["field"]=="beforeafter"
    notes=current.dispatch("GET","/v1/vcomp/memory",{},token)[1]["notes"];assert [n["text"] for n in notes]==["retain after writer change"]
    with sqlite3.connect(Path(tmp)/(seat+".sqlite3")) as db:
     assert db.execute("SELECT count(*) FROM seat_write_permit").fetchone()==(0,)
     assert db.execute("SELECT generation FROM seat_writer").fetchone()==(2,)
    assert not errors,errors;assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    print(f"{width}: superseded writer hides stale screen, exact refusal retained unsent drafts, current host reconnect recovered prior receipt; explicit writes applied once")
   finally:browser.close();service.shutdown();service.server_close()
