"""Actual canonical portal, chart and virtual seats coexist, synthetic data only."""
import os,time,hashlib,base64
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.chart_extension import ChartWorkstation
from vlaptop.governed import server
from test_charts import ADMIN,fixture_catalog
from test_market_budget import candles,book

def wait(pg,condition,timeout=25):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if pg.evaluate(condition):return
        pg.wait_for_timeout(100)
    raise AssertionError(condition+" / "+pg.locator("#frame-status").inner_text()+" / "+pg.locator("#status").inner_text())

with TemporaryDirectory() as tmp:
    def fetch(a,i):return candles([time.time()],a,i)
    f=Fleet(tmp,ADMIN,chart_workstation=ChartWorkstation(chart_source=fetch,catalog_source=fixture_catalog,book_source=lambda a:book([time.time()],a)))
    def provision(i):
        code,s=f.dispatch("POST","/v2/admin/seats",{"name":"fixture-"+str(i)},ADMIN);assert code==201
        seat=s["seat"];account="pa_"+str(i)*8
        body={"seat":seat,"principal":"p"+str(i),"account":account,"assets":["BTC","ETH","SOL"]}
        code,g=f.dispatch("POST","/v2/admin/chart-contract",body,ADMIN);assert code==201
        code,op=f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"operator","role":"operator"},ADMIN);assert code==201
        return g,op,account,body
    a,op,aa,abody=provision(1);b,_,bb,_=provision(2)
    http=server(f,0,portal=Path("vlaptop/portal.html").read_text())
    Thread(target=http.serve_forever,daemon=True).start()
    base="http://127.0.0.1:"+str(http.server_port)
    try:
      with sync_playwright() as play:
       for width in (1440,390):
        browser=play.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
        ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
        ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
        pg=ctx.new_page();errors=[];frames=[]
        pg.on("pageerror",lambda e:errors.append(str(e)))
        def response(r):
            if r.url in (base+"/v2/chart/workstation",base+"/v2/chart/frame") and r.status==200:frames.append(r.json())
        pg.on("response",response)
        pg.add_init_script("""(() => {
          let hidden=false,hold=false,q=[];
          Object.defineProperty(document,"hidden",{configurable:true,get:()=>hidden});
          window.fixtureVisibility=v=>{hidden=v;document.dispatchEvent(new Event("visibilitychange"))};
          const decode=HTMLImageElement.prototype.decode;
          window.fixtureHold=()=>{hold=true};window.fixtureWaiting=()=>q.length;window.fixtureRelease=()=>q.shift()?.();
          HTMLImageElement.prototype.decode=async function(){const h=hold;hold=false;await decode.call(this);if(h)await new Promise(r=>q.push(r));};
        })();""")
        pg.goto(base)
        def connect(token):
            pg.locator("#token").fill(token);pg.locator("#connect").click()
            wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled")
        def check(account,asset):
            d=frames[-1];assert d["account"]==account and d["asset"]==asset and d["trade_authority"] is False
            assert hashlib.sha256(base64.b64decode(d["jpeg_b64"])).hexdigest()==d["sha256"]
            assert pg.locator("#frame-status").inner_text().find(d["snapshot_sha256"][:12])!=-1
            assert pg.locator("#type").is_disabled() and pg.locator("#recall").is_disabled()
        connect(op["token"])
        assert pg.locator("#chart-workbench").is_hidden()
        pg.locator("#focus-editor").click();wait(pg,"()=>!document.querySelector('#type').disabled")
        pg.locator("#key-all").click();wait(pg,"()=>!document.querySelector('#type').disabled")
        pg.locator("#text").fill("CANONICAL FIXTURE");pg.locator("#type").click();wait(pg,"()=>!document.querySelector('#type').disabled")
        assert f.dispatch("POST","/v1/vcomp/sense",{},op["token"])[1]["field"]=="CANONICAL FIXTURE"
        pg.locator("#disconnect").click();connect(a["token"]);check(aa,"BTC")
        pg.locator("#chart-market").select_option("ETH");wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled")
        check(aa,"ETH")
        pg.locator("#chart-interval").select_option("5m");wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled")
        check(aa,"ETH")
        pg.evaluate("fixtureHold()");pg.locator("#refresh").click();wait(pg,"()=>fixtureWaiting()>0")
        pg.evaluate("fixtureVisibility(true)");pg.evaluate("fixtureVisibility(false)");pg.evaluate("fixtureRelease()")
        wait(pg,"()=>!document.querySelector('#refresh').disabled")
        assert pg.locator("#screen").is_hidden()
        pg.locator("#refresh").click();wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled");check(aa,"ETH")
        pg.locator("#live").click();pg.evaluate("fixtureVisibility(true)");pg.evaluate("fixtureVisibility(false)")
        wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled");check(aa,"ETH")
        pg.locator("#live").click()
        # Late decode from A cannot overwrite B after disconnect while busy.
        pg.evaluate("fixtureHold()");pg.locator("#refresh").click();wait(pg,"()=>fixtureWaiting()>0")
        pg.locator("#disconnect").click();connect(b["token"]);check(bb,"BTC")
        pg.evaluate("fixtureRelease()");pg.wait_for_timeout(200);check(bb,"BTC")
        assert f.dispatch("POST","/v2/chart/frame",{"account":aa,"asset":"BTC","interval":"5m"},b["token"])[0]==403
        assert f.dispatch("POST","/v1/screen/touch",{"nx":.5,"ny":.5},b["token"])[0]==403
        assert f.dispatch("POST","/v1/vcomp/sense",{},op["token"])[1]["field"]=="CANONICAL FIXTURE"
        # Revoke the currently connected A grant, new scoped request denied, then rotate.
        f.dispatch("POST","/v2/admin/revoke",{"grant_id":a["grant_id"]},ADMIN)
        pg.locator("#disconnect").click()
        pg.locator("#token").fill(a["token"]);pg.locator("#connect").click()
        wait(pg,"()=>document.querySelector('#status').textContent.includes('invalid or expired')")
        assert pg.locator("#screen").is_hidden()
        code,a=f.dispatch("POST","/v2/admin/chart-contract",abody,ADMIN);assert code==201
        connect(a["token"]);check(aa,"BTC")
        assert not errors,errors
        assert pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
        browser.close()
        print(f"{width}: original operator persists on same seat, multi/single market chart, Live/manual resume, late frame isolation, revoked reconnect denied, rotated grant, cross-account/touch denied")
    finally:http.shutdown();http.server_close()
