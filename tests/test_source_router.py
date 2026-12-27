from datetime import datetime,timezone
import hashlib,json,time,subprocess
import pytest
from vlaptop.charts import Charts,utc,frame
from vlaptop.coinbase_candles import CoinbaseSource,normalize,product_identity,PRODUCTS,_get
from chart_fixture_fleet import Fleet
from test_charts import ADMIN,sample,fixture_catalog

def primary(asset="BTC", stale=False):
    payload=sample(asset,"5m",stale)
    payload["source"]="fixture-arena"
    return payload
def fallback(asset="BTC", stale=False,scale=1, bad=False):
    # Identifiable synthetic data (no Coinbase data copied).
    data=primary(asset,stale)
    for row in data["candles"]:
        for k in ("open","high","low","close"):row[k]*=scale
    data.update(source="coinbase-exchange",market_identity={"origin":"api.exchange.coinbase.com",
        "product_id":PRODUCTS.get(asset,"INVALID"),"base":asset,"quote":"USDT" if bad else "USD"},
        provider_observed_at=utc(int(time.time())))
    return data
def fail(*a):raise RuntimeError("provider unreachable")

def test_primary_preferred_and_private_switch():
    def no(*a):raise AssertionError("fallback should not be called")
    c=Charts(lambda a,i:primary(a),fallback=no)
    assert c.observe("BTC","5m",allow_fallback=True)["source_route"]["selected"]=="arena"
    c=Charts(fail,fallback=lambda a,i:fallback(a))
    off=c.observe("BTC","5m")
    assert off["status"]=="unavailable" and off["source_route"]["fallback_status"]=="not_enabled_or_approved"
    on=c.observe("BTC","5m",allow_fallback=True)
    assert on["source"]=="coinbase-exchange" and on["source_route"]["selected"]=="coinbase_internal_research"
    assert on["market_identity"]["product_id"]=="BTC-USD" and len(on["candles"])==48
    assert on["provider_observed_at"]
    assert c.observe("TSLAX","5m",allow_fallback=True)["status"]=="unavailable"
    assert Charts(fail,fallback=lambda a,i:fallback(a,bad=True)).observe("BTC","5m",allow_fallback=True)["status"]=="unavailable"
    assert Charts(fail,fallback=fail).observe("BTC","5m",allow_fallback=True)["source_route"]["selected"]=="none"
    assert Charts(fail,fallback=lambda a,i:fallback(a,True)).observe("BTC","5m",allow_fallback=True)["status"]=="stale"

def test_overlap_discrepancy_and_no_splicing():
    frozen=int(time.time())//300*300
    p=primary(stale=True);f=fallback()
    # Realistic overlapping aligned fixture prices, different time range.
    for row in p["candles"]:
        ts=int(datetime.fromisoformat(row["t"]).timestamp())
        level=100+(ts//300)%100
        row.update(open=level,high=level+1,low=level-1,close=level+.5)
    for row in f["candles"]:
        ts=int(datetime.fromisoformat(row["t"]).timestamp())
        level=100+(ts//300)%100
        row.update(open=level,high=level+1,low=level-1,close=level+.5)
    c=Charts(lambda a,i:p,fallback=lambda a,i:f)
    data=c.observe("BTC","5m",allow_fallback=True)
    assert data["source_route"]["comparison"]["status"]=="within_guardrail"
    assert data["source"]=="coinbase-exchange" and data["candles"][-1]["close"]==f["candles"][-1]["close"]
    for row in f["candles"]:
        for key in ("open","high","low","close"):row[key]*=1.2
    data=Charts(lambda a,i:p,fallback=lambda a,i:f).observe("BTC","5m",allow_fallback=True)
    assert data["source_route"]["fallback_status"]=="rejected_discrepancy"
    assert data["status"]=="stale" and data["source"]=="fixture-arena"

def fixture_rows(start,end,gran):
    return [[t,99,101,100,100.5,2] for t in range(start,end,gran)][::-1]
def metadata(product="BTC-USD",quote="USD"):
    return {"id":product,"base_currency":"BTC","quote_currency":quote,"status":"online","trading_disabled":False}

def test_exact_metadata_and_4h_contiguous_aggregation_cache():
    now=1800000000;now-=now%14400
    start=now-50*14400
    with pytest.raises(ValueError):product_identity(metadata(quote="USDC"),"BTC")
    with pytest.raises(ValueError):product_identity(metadata(product="XBT-USD"),"BTC")
    with pytest.raises(ValueError):product_identity({**metadata(),"status":"delisted"},"BTC")
    raw=fixture_rows(start,now,3600)
    result=normalize(raw,"BTC","4h",start,now,now)
    assert len(result)==48 and result[-1]["volume"]==8 and result[-1]["t"]==utc(now-14400)
    corrupted=raw[:20]+raw[21:]
    with pytest.raises(ValueError):normalize(corrupted,"BTC","4h",start,now,now)
    with pytest.raises(ValueError):normalize(raw+[raw[-1]],"BTC","4h",start,now,now)
    calls=[]
    def get(product,**kwargs):
        calls.append((product,kwargs))
        return fixture_rows(kwargs["start"],kwargs["end"],kwargs["gran"]) if kwargs else metadata(product)
    clock=[now]
    source=CoinbaseSource(get=get,clock=lambda:clock[0])
    data=source("BTC","4h")
    assert data["market_identity"]["product_id"]=="BTC-USD"
    assert calls[1][1]["gran"]==3600 and len(calls)==2
    clock[0]+=30;source("BTC","4h");assert len(calls)==2
    with pytest.raises(ValueError):source("SPYX","5m")
    assert len(calls)==2

def test_fixed_public_get_and_bounded_query(monkeypatch):
    calls=[]
    def run(args,**kwargs):
        calls.append((args,kwargs));return subprocess.CompletedProcess(args,0,b"[]",b"")
    monkeypatch.setattr(subprocess,"run",run)
    _get("BTC-USD",start=0,end=3000,gran=300)
    args,kw=calls[0]
    assert args[:2]==["curl","--disable"] and args[-1].startswith("https://api.exchange.coinbase.com/products/BTC-USD/candles?")
    assert "--location" not in args and "--insecure" not in args and "Authorization" not in " ".join(args)
    assert kw["timeout"]==14 and "shell" not in kw
    for bad in ["https://example.com","XBT-USD","BTC-USDC"]:
        with pytest.raises(ValueError):_get(bad)
    with pytest.raises(ValueError):_get("BTC-USD",start=0,end=1000000,gran=300)
    assert len(calls)==1

def test_fleet_double_opt_in_and_frame_scope(tmp_path):
    calls=[]
    def cb(a,i):calls.append((a,i));return fallback(a)
    f=Fleet(tmp_path,ADMIN,chart_source=fail,catalog_source=fixture_catalog,chart_fallback_source=cb)
    def seat(f,name):return f.dispatch("POST","/v2/admin/seats",{"name":name},ADMIN)[1]["seat"]
    a=seat(f,"a")
    body={"seat":a,"principal":"alice","account":"pa_aaaaaaaa","assets":["BTC"]}
    assert f.dispatch("POST","/v2/admin/chart-contract",{**body,"internal_research":True},ADMIN)[0]==403
    g=f.dispatch("POST","/v2/admin/chart-contract",body,ADMIN)[1]
    p={"account":"pa_aaaaaaaa","asset":"BTC","interval":"5m"}
    assert f.dispatch("POST","/v2/chart/frame",p,g["token"])[1]["status"]=="unavailable"
    assert not calls
    f=Fleet(tmp_path,ADMIN,chart_source=fail,catalog_source=fixture_catalog,chart_fallback_source=cb,internal_coinbase_research=True)
    # Existing/public grants remain off after process opt-in.
    assert f.dispatch("GET","/v2/chart/contract",{},g["token"])[1]["coinbase_internal_fallback"] is False
    assert f.dispatch("POST","/v2/chart/frame",p,g["token"])[1]["status"]=="unavailable"
    assert f.dispatch("POST","/v2/admin/chart-contract",{**body,"internal_research":True},ADMIN)[0]==409
    b=seat(f,"b")
    grant=f.dispatch("POST","/v2/admin/chart-contract",{"seat":b,"principal":"bob","account":"pa_bbbbbbbb","assets":["BTC"],"internal_research":True},ADMIN)[1]
    payload={**p,"account":"pa_bbbbbbbb"}
    code,data=f.dispatch("POST","/v2/chart/frame",payload,grant["token"])
    assert code==200 and data["source_route"]["selected"]=="coinbase_internal_research"
    assert data["market_identity"]["product_id"]=="BTC-USD" and data["trade_authority"] is False
    assert calls==[("BTC","5m")]
    f=Fleet(tmp_path,ADMIN,chart_source=fail,catalog_source=fixture_catalog,chart_fallback_source=cb)
    assert f.dispatch("GET","/v2/chart/contract",{},grant["token"])[1]["coinbase_internal_fallback"] is False
    assert f.dispatch("POST","/v2/chart/frame",payload,grant["token"])[1]["status"]=="unavailable"
    assert calls==[("BTC","5m")]

def test_old_db_migrates_default_off_and_timeout_label(tmp_path):
    import sqlite3
    from vlaptop.charts import failure_code
    p=tmp_path/"fleet.sqlite3";tmp_path.mkdir(exist_ok=True)
    with sqlite3.connect(p) as db:
        db.execute("CREATE TABLE seats(id TEXT PRIMARY KEY, name TEXT NOT NULL)")
        db.execute("INSERT INTO seats VALUES('fixture','legacy')")
        db.execute("CREATE TABLE chart_contracts(seat TEXT PRIMARY KEY, principal TEXT NOT NULL, account TEXT UNIQUE NOT NULL, assets TEXT NOT NULL, sequence INTEGER NOT NULL DEFAULT 0)")
        db.execute("INSERT INTO chart_contracts VALUES('fixture','alice','pa_aaaaaaaa','[\"BTC\"]',7)")
    f=Fleet(tmp_path,ADMIN)
    with f.db() as db:
        assert db.execute("SELECT sequence,internal_research,catalog_read FROM chart_contracts").fetchone()==(7,0,0)
    e=subprocess.CalledProcessError(28,["curl"])
    assert failure_code(e)=="timeout" and failure_code(ValueError("private"))=="failed_validation_or_cached_unavailable"
    c=Charts(lambda a,i:(_ for _ in ()).throw(e))
    d=c.observe("BTC","5m")
    assert d["source_route"]["primary_error"]=="timeout" and d["status"]=="unavailable"
