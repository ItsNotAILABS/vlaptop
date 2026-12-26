import base64,hashlib,json,time,io
from vlaptop.charts import Charts,utc,timestamp,INTERVALS
from vlaptop.market_depth import validate_depth,unavailable,Books
from chart_fixture_fleet import Fleet
from test_charts import ADMIN,fixture_catalog

def data(asset,interval,cutoff=None):
    now=int(time.time());step=INTERVALS[interval];end=now//step*step
    rows=[{"t":utc(end-step*i),"open":100,"close":101,"low":99,"high":102,"volume":i+1} for i in reversed(range(60))]
    result={"asset":asset,"granularity":step,"source":"synthetic-test","candles":rows}
    if cutoff is not None:result["_fixture_cutoff"]=utc(cutoff)
    return result
def book(asset="BTC",at=None,ask=101,venue="coinbase"):
    return {"asset":asset,"at":utc(int(time.time()) if at is None else at),"venues":[venue],"bids":[{"price":100,"size":1,"venue":venue}],"asks":[{"price":ask,"size":2,"venue":venue}]}

def test_original_cutoff_never_promotes_incomplete_archived_bar():
    now=int(time.time());original=now//300*300-600+60
    observations=Charts(lambda a,i:data(a,i,original),fixture=True)
    d=observations.observe("BTC","5m")
    assert d["status"]=="stale" and d["observation_mode"]=="archive"
    assert d["provider_observed_at"] is None and timestamp(d["acquisition_cutoff"])==original
    assert max(timestamp(x["t"])+300 for x in d["candles"])<=original
    assert d["closed_through"]==utc(original//300*300)
    later=observations.observe("BTC","5m",cutoff=now)
    assert later["closed_through"]==d["closed_through"] and later["status"]=="stale"

def test_depth_strict_venue_stale_crossed_and_dex():
    market={"id":"BTC","symbol":"BTC-USD","kind":"crypto","venues":["coinbase","jupiter"]}
    good=validate_depth(book(),market,time.time())
    assert good["status"]=="fresh" and good["quote_authority"] is False
    assert validate_depth(book(asset="ETH"),market,time.time())["status"]=="unavailable"
    assert validate_depth(book(ask=99),market,time.time())["status"]=="unavailable"
    assert validate_depth(book(venue="x"),market,time.time())["status"]=="unavailable"
    stale=validate_depth(book(at=int(time.time())-60),market,time.time())
    assert stale["status"]=="stale" and stale["bids"]==[]
    assert validate_depth(book(),{**market,"kind":"dex"},time.time())["status"]=="unavailable"
    r=book();r["venues"].append("jupiter");r["asks"].append({"price":102,"size":1,"venue":"jupiter"})
    good=validate_depth(r,market,time.time())
    assert good["status"]=="fresh" and good["excluded_jupiter_levels"]==1 and len(good["asks"])==1

def test_scoped_multi_snapshot_partial_and_exact_digest(tmp_path):
    now=int(time.time());cutoff=now//3600*3600
    def fetch(asset,interval):
        if interval=="15m":raise ValueError("fixture missing")
        return data(asset,interval,cutoff)
    f=Fleet(tmp_path,ADMIN,chart_source=fetch,catalog_source=fixture_catalog,book_source=book)
    seat=f.dispatch("POST","/v2/admin/seats",{"name":"fixture"},ADMIN)[1]["seat"]
    grant=f.dispatch("POST","/v2/admin/chart-contract",{"seat":seat,"principal":"alice","account":"pa_aaaaaaaa","catalog_read":True},ADMIN)[1]
    catalog=f.dispatch("GET","/v2/chart/catalog",{},grant["token"])[1]
    p={"account":"pa_aaaaaaaa","asset":"BTC","catalog_revision":catalog["catalog_revision"],"extras":["1m","4h"]}
    assert f.dispatch("POST","/v2/chart/workstation",{**p,"account":"pa_bbbbbbbb"},grant["token"])[0]==403
    assert f.dispatch("POST","/v2/chart/workstation",{**p,"extras":["1h"]},grant["token"])[0]==400
    assert f.dispatch("POST","/v2/chart/workstation",{**p,"catalog_revision":"a"*64},grant["token"])[0]==409
    code,d=f.dispatch("POST","/v2/chart/workstation",p,grant["token"])
    assert code==200 and d["schema"]=="vlaptop.workstation.snapshot.v1" and d["trade_authority"] is False and d["quote"] is None
    assert d["cutoff"]==utc(cutoff) and [r["interval"] for r in d["intervals"]]==["1h","15m","5m","1m","4h"]
    panels={i["interval"]:i for i in d["intervals"]}
    assert panels["15m"]["status"]=="unavailable" and panels["15m"]["candles"]==[]
    assert panels["1h"]["status"]=="stale"
    for i,r in panels.items():assert all(timestamp(b["t"])+INTERVALS[i]<=cutoff for b in r["candles"])
    assert d["book"]["status"]=="fresh" and d["book"]["quote_authority"] is False
    excluded={"schema","ok","snapshot_sha256","layout","render_engine","frame","mime","jpeg_b64","sha256"}
    core={k:v for k,v in d.items() if k not in excluded}
    assert hashlib.sha256(json.dumps(core,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()==d["snapshot_sha256"]
    assert hashlib.sha256(base64.b64decode(d["jpeg_b64"])).hexdigest()==d["sha256"]
    f.catalog.last_failure="fixture outage";assert f.dispatch("POST","/v2/chart/workstation",p,grant["token"])[0]==409

def test_default_server_not_exposing_chart_assets(tmp_path):
    from vlaptop.governed import server
    import urllib.request,urllib.error,threading
    from pathlib import Path
    f=Fleet(tmp_path,ADMIN,chart_source=lambda a,i:data(a,i),catalog_source=fixture_catalog)
    server_obj=server(f,0,portal=Path("vlaptop/portal.html").read_text())
    th=threading.Thread(target=server_obj.serve_forever,daemon=True);th.start()
    root="http://127.0.0.1:"+str(server_obj.server_port)
    try:
        with urllib.request.urlopen(root+"/") as r:assert "script-src 'unsafe-inline'; style-src" in r.headers["Content-Security-Policy"]
        for path in ("/assets/tradingview-lightweight-5.4.0.mjs","/assets/../fleet.sqlite3"):
            try:urllib.request.urlopen(root+path)
            except urllib.error.HTTPError as r:assert r.code in (401,403,404)
            else:raise AssertionError("arbitrary static file served")
    finally:server_obj.shutdown();server_obj.server_close();th.join()
