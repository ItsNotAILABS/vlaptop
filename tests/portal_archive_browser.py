"""Actual loopback browser: continuous virtual seat and archived lost receipt."""
import os,sqlite3,time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.governed import server
import vlaptop.governed as governed

governed.MAX_OPERATIONS=2
governed.MAX_ARCHIVE_ROWS=3

def wait(page,condition):
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        if page.evaluate(condition):return
        page.wait_for_timeout(50)
    raise AssertionError(condition+" / "+page.locator("#operation").inner_text()+" / "+page.locator("#status").inner_text())

with sync_playwright() as p:
 for width in tuple(map(int,os.environ.get("VLAPTOP_TEST_WIDTHS","1280,390").split(","))):
  with TemporaryDirectory() as tmp:
   admin="fixture-"+"a"*40;f=Fleet(tmp,admin)
   seat=f.dispatch("POST","/v2/admin/seats",{"name":"archive-fixture"},admin)[1]["seat"]
   def grant(principal):return f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":principal,"role":"operator"},admin)[1]["token"]
   token,other=grant("browser"),grant("agent")
   host=server(f,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=host.serve_forever,daemon=True).start()
   base="http://127.0.0.1:"+str(host.server_port);browser=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--no-zygote"])
   ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
   page=ctx.new_page();writes=[];errors=[]
   page.on("request",lambda r:writes.append(r.post_data_json) if r.method=="POST" and r.url==base+"/v1/vcomp/memory" else None);page.on("pageerror",lambda e:errors.append(str(e)))
   def ready():wait(page,"()=>!document.querySelector('#save').disabled && !document.querySelector('#type').disabled")
   def save(note):page.locator("#note").fill(note);page.locator("#save").click();ready()
   try:
    page.goto(base);page.locator("#token").fill(token);page.locator("#connect").click();ready()
    save("first note");save("second note")
    def lost(route):
     r=route.fetch();assert r.status==200 and r.json()["operation"]["state"]=="committed";route.abort()
    page.route("**/v1/vcomp/memory",lost,times=1);page.locator("#note").fill("lost response note");page.locator("#text").fill("unrelated keyboard draft");page.locator("#save").click()
    wait(page,"()=>document.querySelector('#operation').textContent.includes('verify receipt before retrying') && !document.querySelector('#recover').disabled")
    target=writes[-1]["operation_id"]
    # A separate authorized agent advances the same virtual seat while the
    # browser waits for a committed response. The browser's receipt is archived.
    for n in (4,5):assert f.dispatch("POST","/v1/vcomp/memory",{"text":"agent "+str(n),"operation_id":"agent-"+str(n)},other)[0]==200
    with sqlite3.connect(Path(tmp)/(seat+".sqlite3")) as db:
     assert db.execute("SELECT count(*) FROM operations_archive WHERE id=?",(target,)).fetchone()[0]==1
    page.locator("#recover").click();ready();assert len(writes)==3
    assert target in page.locator("#operation").inner_text() and "committed" in page.locator("#operation").inner_text()
    assert page.locator("#note").input_value()=="" and page.locator("#text").input_value()=="unrelated keyboard draft"
    page.locator("#note").fill("do not lose my draft");page.locator("#save").click()
    wait(page,"()=>document.querySelector('#operation').textContent.includes('not started') && document.querySelector('#save').disabled")
    refused=writes[-1]["operation_id"];assert f.dispatch("GET","/v1/vcomp/operation?id="+refused,{},token)[0]==404
    assert page.locator("#note").input_value()=="do not lose my draft" and page.locator("#text").input_value()=="unrelated keyboard draft"
    assert not page.locator("#recall").is_disabled() and not page.locator("#recover").is_disabled()
    # Recovery restores the previous committed receipt, not a nonexistent
    # refused operation; input stays paused until a new seat is connected.
    page.locator("#recover").click();wait(page,"()=>document.querySelector('#operation').textContent.includes('committed') && !document.querySelector('#recover').disabled")
    assert target in page.locator("#operation").inner_text();assert len(writes)==4 and page.locator("#save").is_disabled()
    page.locator("#recall").click();wait(page,"()=>document.querySelector('#notes').textContent.includes('lost response note')")
    assert len(f.dispatch("GET","/v1/vcomp/memory",{},token)[1]["notes"])==5
    assert not errors,errors;assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    print(f"{width}: five continuous virtual writes; archived lost receipt recovered once, exact storage refusal preserves drafts and read access, no resend")
   finally:browser.close();host.shutdown();host.server_close()
