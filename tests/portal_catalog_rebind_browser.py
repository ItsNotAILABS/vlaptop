from fleet_rate_fixture import set_rate,clear_rate
"""Actual loopback revision recovery, no market calls beyond synthetic fixtures."""
import os,time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright
from vlaptop.fleet import Fleet
from vlaptop.chart_extension import ChartWorkstation
from vlaptop.governed import server
from vlaptop.market_budget import MarketBudget,MarketThrottled
from test_charts import ADMIN
from test_market_catalog import row,page
from test_market_budget import candles

def wait(pg,condition,timeout=20):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if pg.evaluate(condition):return
        pg.wait_for_timeout(80)
    raise AssertionError(condition+" / "+pg.locator("#frame-status").inner_text()+" / "+pg.locator("#status").inner_text())

with sync_playwright() as play:
 for width in (1440,390):
  with TemporaryDirectory() as tmp:
    clock=[1000];rows=[row("QNT"),row("GLDX","dex",["jupiter"],"A"*32),row("BTC")];failure=[False];calls=[]
    def get(o,l):
        calls.append(clock[0])
        if failure[0]:raise MarketThrottled(120)
        return page(rows,o,l)
    ext=ChartWorkstation(catalog_source=get,chart_source=lambda a,i:candles([time.time()],a,i),market_budget=MarketBudget(clock=lambda:clock[0]))
    ext.catalog.clock=lambda:clock[0]
    f=Fleet(tmp,ADMIN,chart_workstation=ext)
    def grant(i):
        _,s=f.dispatch("POST","/v2/admin/seats",{"name":"fixture-"+str(i)},ADMIN)
        body={"seat":s["seat"],"principal":"p"+str(i),"account":"pa_"+str(i)*8,"catalog_read":True}
        code,g=f.dispatch("POST","/v2/admin/chart-contract",body,ADMIN);assert code==201
        return g,body
    a,abody=grant(1);b,bbody=grant(2)
    http=server(f,0,portal=Path("vlaptop/portal.html").read_text());Thread(target=http.serve_forever,daemon=True).start()
    base="http://127.0.0.1:"+str(http.server_port)
    browser=play.chromium.launch(executable_path=os.environ.get("VLAPTOP_CHROMIUM"),args=["--no-sandbox","--disable-gpu","--single-process","--no-zygote"])
    ctx=browser.new_context(viewport={"width":width,"height":900},is_mobile=width<500,has_touch=width<500)
    ctx.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base+"/") else r.abort())
    pg=ctx.new_page();events=[];errors=[];requests=[]
    pg.on("request",lambda r:requests.append((r.url.removeprefix(base),r.method)) if r.url.startswith(base+"/v2/chart/") else None)
    pg.on("pageerror",lambda err:errors.append(str(err)))
    pg.add_init_script("""(() => {const real=Date.now.bind(Date);let add=0;Date.now=()=>real()+add;window.advanceFixtureClock=(ms)=>add+=ms;})();""")
    def response(r):
        path=r.url.removeprefix(base)
        if path in ("/v2/chart/frame","/v2/chart/workstation","/v2/chart/catalog"):
            d=r.json();events.append((path,r.status,d.get("code"),r.request.post_data_json if r.request.method=="POST" else None,d))
    pg.on("response",response)
    def ready():wait(pg,"()=>!document.querySelector('#screen').hidden && !document.querySelector('#refresh').disabled")
    def idle():wait(pg,"()=>!document.querySelector('#refresh').disabled")
    def connect(g):
        pg.locator("#token").fill(g["token"]);pg.locator("#connect").click();ready()
    def select(asset,interval="5m"):
        pg.locator("#chart-market").select_option(asset);ready()
        pg.locator("#chart-interval").select_option(interval);ready()
    def assert_current(g,asset,interval="5m"):
        d=events[-1][4];assert d["account"]==g["account"] and d["asset"]==asset and d["interval"]==interval and not d["trade_authority"]
    def advance(delta):clock[0]+=delta;pg.evaluate("(ms)=>advanceFixtureClock(ms)",delta*1000)
    try:
        pg.goto(base);connect(a);select("QNT")
        start=len(events);rows.append(row("SOL"));advance(60)
        pg.locator("#live").click();deadline=time.monotonic()+10
        while len(events)<start+3 and time.monotonic()<deadline:pg.wait_for_timeout(80)
        ready();pg.locator("#live").click()
        e=events[start:];assert [(x[0],x[1],x[2]) for x in e]==[("/v2/chart/frame",409,"catalog_revision_changed"),("/v2/chart/catalog",200,None),("/v2/chart/frame",200,None)],[(x[0],x[1],x[2]) for x in e]
        assert e[0][3]["asset"]==e[2][3]["asset"]=="QNT" and e[0][3]["interval"]==e[2][3]["interval"]=="5m" and e[0][3]["catalog_revision"]!=e[2][3]["catalog_revision"]
        assert_current(a,"QNT")
        # B: selected DEX mint remapping pauses even though ticker still exists.
        select("GLDX");assert pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth");start=len(events);rows[1]=row("GLDX","dex",["jupiter"],"B"*32);advance(60)
        pg.locator("#refresh").click();idle()
        assert [(x[0],x[1]) for x in events[start:]]==[("/v2/chart/frame",409),("/v2/chart/catalog",200)]
        assert pg.locator("#screen").is_hidden() and pg.locator("#chart-market").input_value()=="" and "Select a market explicitly" in pg.locator("#frame-status").inner_text()
        pg.locator("#live").click();pg.wait_for_timeout(1600);assert len(events)==start+2
        # Explicit same ticker is allowed now, then a removal requires a fresh choice again.
        pg.locator("#chart-market").select_option("GLDX");ready();assert_current(a,"GLDX")
        rows.pop(1);advance(60);start=len(events);pg.locator("#refresh").click();idle()
        assert len(events)==start+2 and pg.locator("#chart-market").input_value()=="" and pg.locator("#screen").is_hidden()
        select("QNT");assert_current(a,"QNT")
        # Duplicate exact ticker becomes ambiguous; no fuzzy substitute.
        rows.append(row("QNT"));advance(60);start=len(events);pg.locator("#refresh").click();idle()
        assert len(events)==start+2 and pg.locator("#chart-market").input_value()=="" and pg.locator("#screen").is_hidden()
        rows.pop();advance(60);pg.locator("#chart-catalog-refresh").click();idle();assert pg.locator("#chart-market").input_value()==""
        select("QNT");assert_current(a,"QNT")
        # C: mutate catalog between actual first reload and retry. Exactly 2 frames / 1 catalog GET.
        rows.append(row("ETH"));advance(60)
        def change_after_catalog(route):
            response=route.fetch();rows.append(row("HYPE"));clock[0]+=60;route.fulfill(response=response)
        pg.route("**/v2/chart/catalog",change_after_catalog,times=1)
        start=len(events);pg.locator("#refresh").click();idle()
        assert [(x[0],x[1]) for x in events[start:]]==[("/v2/chart/frame",409),("/v2/chart/catalog",200),("/v2/chart/frame",409)]
        assert "deferred" in pg.locator("#frame-status").inner_text()
        end=len(events);pg.locator("#refresh").click();pg.locator("#chart-catalog-refresh").click();pg.wait_for_timeout(1600);assert len(events)==end
        # After backoff, one catalog reload, then one matching frame.
        advance(60);pg.locator("#refresh").click();ready();assert_current(a,"QNT")
        assert [(x[0],x[1]) for x in events[end:]]==[("/v2/chart/catalog",200),("/v2/chart/frame",200)]
        # Provider 429 becomes a catalog unavailable typed refusal with 120s.
        failure[0]=True;advance(60);start=len(events);pg.locator("#refresh").click();idle()
        assert len(events)==start+1 and events[-1][2]=="catalog_unavailable" and events[-1][4]["retry_after_seconds"]==120
        end=len(events);advance(60);pg.locator("#refresh").click();pg.locator("#chart-catalog-refresh").click();assert len(events)==end
        failure[0]=False;advance(60);pg.locator("#refresh").click();ready();assert_current(a,"QNT")
        # Actual Fleet HTTP 429, rather than the upstream catalog's typed 409.
        with f.lock:set_rate(f,a["grant_id"],int(time.time())//60,120)
        end=len(requests);pg.locator("#refresh").click()
        wait(pg,"()=>document.querySelector('#frame-status').textContent.includes('deferred')")
        assert requests[end:]==[("/v2/chart/frame","POST")]
        pg.locator("#refresh").click();pg.locator("#chart-catalog-refresh").click();pg.wait_for_timeout(100)
        assert requests[end:]==[("/v2/chart/frame","POST")]
        with f.lock:clear_rate(f,a["grant_id"])
        advance(60);pg.locator("#refresh").click();ready();assert_current(a,"QNT")
        # A late catalog response cannot be applied to B after disconnect.
        rows.append(row("UNI"));advance(60);held=[]
        def hold(route):held.append((route,route.fetch()))
        pg.route("**/v2/chart/catalog",hold,times=1)
        pg.locator("#refresh").click();wait(pg,"()=>document.querySelector('#frame-status').textContent.includes('checking exact market')")
        limit=time.monotonic()+10
        while not held and time.monotonic()<limit:pg.wait_for_timeout(80)
        assert held
        pg.locator("#disconnect").click();connect(b);before=pg.locator("#frame-status").inner_text()
        held[0][0].fulfill(response=held[0][1]);pg.wait_for_timeout(500)
        assert pg.locator("#frame-status").inner_text()==before and b["account"] in pg.locator("#chart-scope").inner_text()
        # Revoked chart session: no automatic catalog retry (and no manual retry).
        f.dispatch("POST","/v2/admin/revoke",{"grant_id":b["grant_id"]},ADMIN)
        end=len(requests);pg.locator("#refresh").click()
        wait(pg,"()=>document.querySelector('#frame-status').textContent.includes('reconnect required')")
        idle();assert requests[end:]==[("/v2/chart/workstation","POST")]
        limit=time.monotonic()+5
        while not any(x[0]=="/v2/chart/workstation" and x[1]==401 for x in events) and time.monotonic()<limit:pg.wait_for_timeout(80)
        assert any(x[0]=="/v2/chart/workstation" and x[1]==401 for x in events)
        pg.locator("#live").click();pg.locator("#refresh").click();pg.wait_for_timeout(1600);assert requests[end:]==[("/v2/chart/workstation","POST")]
        assert not errors,errors
        assert pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
        print(f"{width}: exact QNT rebind, GLDX remap/removal and ambiguous exact ticker explicit choice, repeated 409 bounded, provider 429 cooldown, late old seat ignored, revoked no retry")
    finally:browser.close();http.shutdown();http.server_close()
