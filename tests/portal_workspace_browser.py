from pathlib import Path
import os
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright, expect
from vlaptop.fleet import Fleet
from vlaptop.governed import server
with TemporaryDirectory() as tmp:
 f=Fleet(tmp,"x"*40)
 _,s=f.dispatch("POST","/v2/admin/seats",{"name":"Virtual-Lab-Fixture"},"x"*40)
 def grant(role,principal):
  return f.dispatch("POST","/v2/admin/grants",{"seat":s["seat"],"role":role,"principal":principal},"x"*40)[1]["token"]
 operator=grant("operator","fixture-operator");observer=grant("observer","fixture-observer")
 http=server(f,0,portal=Path("vlaptop/portal.html").read_text())
 Thread(target=http.serve_forever,daemon=True).start()
 address="http://127.0.0.1:"+str(http.server_port)
 with sync_playwright() as p:
  for width in (1440,390):
   b=p.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
   pg=b.new_page(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
   errs=[];pg.on("pageerror",lambda e:errs.append(str(e)))
   pg.goto(address);pg.locator("#token").fill(operator);pg.locator("#connect").click();expect(pg.locator("#focus-editor")).to_be_enabled(timeout=20000)
   pg.locator("#focus-editor").click();expect(pg.locator("#key-all")).to_be_enabled()
   pg.locator("#key-all").click();expect(pg.locator("#type")).to_be_enabled()
   pg.locator("#text").fill("VIRTUAL LAB");pg.locator("#type").click();expect(pg.locator("#type")).to_be_enabled()
   pg.locator("#key-back").click();expect(pg.locator("#key-back")).to_be_enabled()
   assert f.dispatch("POST","/v1/vcomp/sense",{},operator)[1]["field"]=="VIRTUAL LA"
   pg.locator("#pointer-mode").select_option("move")
   box=pg.locator("#screen").bounding_box();pg.locator("#screen").click(position={"x":int(box["width"]*.8),"y":int(box["height"]*.7)})
   expect(pg.locator("#pointer-mode")).to_be_enabled()
   pg.locator("#pointer-mode").select_option("tap")
   pg.locator("#text").fill("B"); pg.locator("#type").click();expect(pg.locator("#type")).to_be_enabled()
   assert f.dispatch("POST","/v1/vcomp/sense",{},operator)[1]["field"]=="VIRTUAL LAB"
   # Commit once then lose transport acknowledgement; recovery is read-only.
   def drop(route):
    route.fetch();route.abort()
   pg.route("**/v2/seat/control",drop)
   pg.locator("#key-back").click();expect(pg.locator("#recover")).to_be_enabled()
   expect(pg.locator("#key-back")).to_be_disabled()
   pg.unroute("**/v2/seat/control",drop)
   pg.locator("#recover").click(); expect(pg.locator("#operation")).to_contain_text("committed")
   expect(pg.locator("#key-back")).to_be_enabled()
   assert f.dispatch("POST","/v1/vcomp/sense",{},operator)[1]["field"]=="VIRTUAL LA"
   pg.locator("#refresh").click();expect(pg.locator("#screen")).to_be_visible();expect(pg.locator("#key-back")).to_be_enabled()
   assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
   assert pg.evaluate("!JSON.stringify(sessionStorage).includes(document.getElementById('token').value || 'NO_SUCH_TOKEN')")
   if os.environ.get("VLAPTOP_CAPTURE_DIR"):
    pg.screenshot(path=str(Path(os.environ["VLAPTOP_CAPTURE_DIR"])/f"vlaptop-general-{width}.png"),full_page=True)
   pg.locator("#disconnect").click();pg.locator("#token").fill(observer);pg.locator("#connect").click();expect(pg.locator("#screen")).to_be_visible();expect(pg.locator("#key-back")).to_be_disabled();expect(pg.locator("#type")).to_be_disabled()
   assert not errs,errs
   print(width,"real loopback seat browser input, persisted edit, pointer, lost receipt recovery, observer denied, no overflow")
   b.close()
 http.shutdown()
