"""Deterministic offline scheduler tests. No real feed access."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
import json,subprocess,time
import pytest
from vlaptop.market_budget import MarketBudget,MarketDeferred,MarketThrottled,retry_seconds,public_json
from vlaptop.charts import Charts,INTERVALS,utc
from vlaptop.market_depth import Books
from vlaptop.market_catalog import MarketCatalog
from chart_fixture_fleet import Fleet
from test_charts import ADMIN,fixture_catalog

ASSETS=("BTC","ETH","SOL","QNT","ZEC","UNI")
INTERVALS_CORE=("1h","15m","5m")
def candles(clock,asset,interval):
    step=INTERVALS[interval];edge=int(clock[0])//step*step
    return {"asset":asset,"granularity":step,"source":"synthetic-test","candles":[
        {"t":utc(edge-i*step),"open":100,"high":101,"low":99,"close":100,"volume":1}
        for i in reversed(range(1,49))]}
def book(clock,asset):
    return {"asset":asset,"at":utc(clock[0]),"venues":["coinbase"],
            "bids":[{"price":99,"size":1,"venue":"coinbase"}],"asks":[{"price":101,"size":1,"venue":"coinbase"}]}
def market(asset):
    return {"id":asset,"symbol":asset+"-USD","kind":"crypto","venues":["coinbase"]}

def test_six_panes_two_viewers_budget_and_boundaries(monkeypatch):
    clock=[1798128000//3600*3600];monkeypatch.setattr(time,"time",lambda:clock[0])
    budget=MarketBudget(clock=lambda:clock[0])
    calls=Counter()
    def get(a,i):calls["candles"]+=1;return candles(clock,a,i)
    def depth(a):calls["depth"]+=1;return book(clock,a)
    rows=[{"asset":a,"kind":"crypto","symbol":a+"-USD","venues":["coinbase"],"min_usd":1}
          for a in ASSETS+tuple("FIX"+str(i) for i in range(766))]
    def catalog(offset,limit):
        calls["catalog"]+=1;items=rows[offset:offset+limit];nxt=offset+len(items)
        return {"offset":offset,"limit":limit,"quote":"USD","source":"synthetic 772 catalog",
                "total":len(rows),"assets":items,"next_offset":nxt if nxt<len(rows) else None}
    charts=Charts(budget.wrap("candles",get),fixture=True)
    books=Books(budget.wrap("depth",depth))
    catalog_cache=MarketCatalog(budget.wrap("catalog",catalog),clock=lambda:clock[0],mode="fixture")
    start=clock[0];cycles=[]
    for n in range(6):
        clock[0]=start+10*n;before=sum(calls.values())
        def view():
            assert catalog_cache.snapshot()["status"]=="fresh"
            for asset in ASSETS:
                for interval in INTERVALS_CORE:assert charts.observe(asset,interval)["status"]=="fresh"
                assert books.observe(market(asset))["status"]=="fresh"
        view();after=sum(calls.values());view()
        assert sum(calls.values())==after
        cycles.append(after-before)
    assert calls=={"candles":18,"depth":12,"catalog":4}
    assert cycles==[28,0,0,6,0,0]
    assert budget.status()["admitted"]==34 and budget.status()["deferred"]==0
    # At the next 5m boundary the 5m data updates after the two-second settle
    # guard, while longer timeframes reuse their same closed snapshots.
    clock[0]=start+300;before=calls["candles"]
    assert charts.observe("BTC","5m")["closed_through"]==utc(start)
    clock[0]+=2
    assert charts.observe("BTC","5m")["closed_through"]==utc(start+300)
    charts.observe("BTC","1h");charts.observe("BTC","15m")
    assert calls["candles"]==before+1

def test_rolling_budget_depth_reserve_and_429_recovery():
    clock=[0];b=MarketBudget(10,2,clock=lambda:clock[0]);calls=[]
    read=lambda: calls.append(clock[0]) or {}
    for _ in range(2):b.fetch("depth",read)
    with pytest.raises(MarketDeferred,match="depth_budget"):b.fetch("depth",read)
    for _ in range(4):b.fetch("candles",read)
    with pytest.raises(MarketDeferred,match="catalog_headroom"):b.fetch("candles",read)
    for _ in range(4):b.fetch("catalog",read)
    with pytest.raises(MarketDeferred):b.fetch("catalog",read)
    assert len(calls)==10
    clock[0]=60
    def throttle():calls.append(clock[0]);raise MarketThrottled(90)
    with pytest.raises(MarketThrottled):b.fetch("candles",throttle)
    for t in (60,70,149):
        clock[0]=t
        with pytest.raises(MarketDeferred,match="provider_cooldown"):b.fetch("depth",read)
    assert len(calls)==11
    clock[0]=150;b.fetch("candles",read)
    with pytest.raises(MarketDeferred,match="provider_recovery_pacing"):b.fetch("catalog",read)
    clock[0]=151;b.fetch("catalog",read)
    assert b.status()["provider_429"]==1 and b.status()["cooldown_seconds"]==0

def test_provider_retry_after_transport(monkeypatch):
    calls=[];now=time.time()
    def run(args,**kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args,0,b"HTTP/1.1 429 Too Many Requests\r\nRetry-After: 120\r\n\r\n{}",b"")
    monkeypatch.setattr(subprocess,"run",run)
    with pytest.raises(MarketThrottled) as e:
        public_json("https://paper-arena.senda-ai.trade/api/v1/candles/BTC?interval=5m",1024)
    assert e.value.retry_after==120 and len(calls)==1
    assert "--location" not in calls[0] and "--insecure" not in calls[0]
    assert retry_seconds(formatdate(now+120,usegmt=True),now) in (119,120)
    assert retry_seconds("bogus")==60
    with pytest.raises(ValueError):public_json("https://evil.invalid/api/v1/candles/BTC",1024)
    assert len(calls)==1

def test_deferred_refresh_is_stale_and_no_retries_before_due(monkeypatch):
    clock=[1798128000//300*300];monkeypatch.setattr(time,"time",lambda:clock[0])
    budget=MarketBudget(clock=lambda:clock[0]);calls=[];failure=[False]
    def fetch(a,i):
        calls.append(clock[0])
        if failure[0]:raise MarketThrottled(90)
        return candles(clock,a,i)
    charts=Charts(budget.wrap("candles",fetch),fixture=True)
    first=charts.observe("BTC","5m");assert first["status"]=="fresh"
    clock[0]+=302;failure[0]=True
    stale=charts.observe("BTC","5m")
    assert stale["status"]=="stale" and stale["candles"]==first["candles"]
    assert stale["source_route"]["primary_error"]=="provider_rate_limited"
    assert stale["source_route"]["retry_after_seconds"]==90
    clock[0]+=30
    assert charts.observe("BTC","5m")["status"]=="stale" and len(calls)==2
    assert charts.observe("ETH","5m")["status"]=="unavailable" and len(calls)==2
    failure[0]=False;clock[0]+=60
    assert charts.observe("BTC","5m")["status"]=="fresh" and len(calls)==3

def test_fleet_scope_dedup_and_no_account_keys_in_public_fetch(tmp_path):
    calls=[]
    def fetch(asset,interval):calls.append((asset,interval));return candles([time.time()],asset,interval)
    f=Fleet(tmp_path,ADMIN,chart_source=fetch,catalog_source=fixture_catalog)
    def grant(n):
        _,seat=f.dispatch("POST","/v2/admin/seats",{"name":"s"+str(n)},ADMIN)
        account="pa_"+str(n)*8
        _,g=f.dispatch("POST","/v2/admin/chart-contract",{"seat":seat["seat"],"principal":"p"+str(n),"account":account,"assets":["BTC"]},ADMIN)
        return g,account
    a,aa=grant(1);b,bb=grant(2)
    def call(pair):
        g,account=pair
        return f.dispatch("POST","/v2/chart/frame",{"account":account,"asset":"BTC","interval":"5m"},g["token"])
    with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(call,[(a,aa),(b,bb)]))
    assert [v[1]["account"] for v in r]==[aa,bb] and all(code==200 for code,_ in r)
    assert calls==[("BTC","5m")]
    assert r[0][1]["snapshot_sha256"]!=r[1][1]["snapshot_sha256"]
    assert f.dispatch("POST","/v2/chart/frame",{"account":bb,"asset":"BTC","interval":"5m"},a["token"])[0]==403


def test_concurrent_global_budget_no_oversubscription():
    b=MarketBudget(48,12,clock=lambda:0)
    hits=[]
    def worker(i):
        try:b.fetch("candles",lambda: hits.append(i))
        except MarketDeferred:return False
        return True
    with ThreadPoolExecutor(max_workers=20) as pool:ok=list(pool.map(worker,range(100)))
    assert sum(ok)==len(hits)==44 and b.status()["window_attempts"]==44
    for _ in range(4):b.fetch("catalog",lambda:None)
    with pytest.raises(MarketDeferred):b.fetch("catalog",lambda:None)
    assert b.status()["window_attempts"]==48

def test_six_pane_429_recovery_has_no_catchup_burst(monkeypatch):
    clock=[1798128000//3600*3600];monkeypatch.setattr(time,"time",lambda:clock[0])
    b=MarketBudget(clock=lambda:clock[0]);attempts=[];throttle=[True]
    def get(asset,interval):
        attempts.append((clock[0],"candles",asset,interval))
        if throttle[0]:throttle[0]=False;raise MarketThrottled(90)
        return candles(clock,asset,interval)
    def depth(asset):
        attempts.append((clock[0],"book",asset))
        return book(clock,asset)
    charts=Charts(b.wrap("candles",get),fixture=True)
    books=Books(b.wrap("depth",depth))
    def view():
        states=[]
        for asset in ASSETS:
            states.extend(charts.observe(asset,interval)["status"] for interval in INTERVALS_CORE)
            states.append(books.observe(market(asset))["status"])
        return states
    start=clock[0];assert view().count("unavailable")==24 and len(attempts)==1
    for delta in (10,30,60,89):
        clock[0]=start+delta;view();view()
        assert len(attempts)==1
    clock[0]=start+90;view();view();assert len(attempts)==2
    clock[0]=start+91;view();view();assert len(attempts)==3
    assert Counter(t for t,*_ in attempts)=={start:1,start+90:1,start+91:1}
