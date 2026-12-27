import json,subprocess
from pathlib import Path
import pytest
from vlaptop.market_catalog import MarketCatalog,read_catalog,public_page
from chart_fixture_fleet import Fleet
from test_charts import ADMIN,sample

def row(a,kind="crypto",venues=None,mint=None):
    d={"asset":a,"kind":kind,"venues":venues if venues is not None else ["coinbase"],"min_usd":1}
    if kind!="cash":d["symbol"]=a+"-USD"
    if mint:d["solana_mint"]=mint
    return d
def page(rows,offset,limit=200):
    data=rows[offset:offset+limit]
    return {"quote":"USD","offset":offset,"limit":limit,"source":"synthetic fixture","total":len(rows),
            "assets":data,"next_offset":offset+len(data) if offset+len(data)<len(rows) else None}

def test_complete_catalog_and_invalid_duplicates():
    rows=[row(f"M{i}") for i in range(225)]+[row("QNT"),row("GLDX","dex",["jupiter"],"A"*32),row("USD","cash",[])]
    offsets=[]
    def get(o,l):offsets.append(o);return page(rows,o,l)
    r=read_catalog(get);idx={x["id"]:x for x in r["markets"]}
    assert offsets==[0,200] and r["remote_total"]==228 and r["unique_ids"]==228
    assert idx["QNT"]["symbol"]=="QNT-USD" and idx["QNT"]["chart_status"]=="not_checked"
    assert idx["GLDX"]["reported_solana_mint"]=="A"*32 and idx["GLDX"]["chart_requestable"] is True
    assert idx["USD"]["chart_requestable"] is False
    rows.append(row("QNT","dex",["jupiter"],"B"*32))
    r=read_catalog(get);assert r["duplicate_rows"]==1
    assert next(x for x in r["markets"] if x["id"]=="QNT")["chart_requestable"] is False
    with pytest.raises(ValueError):read_catalog(lambda o,l:{**page(rows,o,l),"next_offset":o+201})
    with pytest.raises(ValueError):read_catalog(lambda o,l:{**page(rows,o,l),"total":len(rows)+o})
    with pytest.raises(ValueError):read_catalog(lambda o,l:{**page(rows,o,l),"next_offset":None})

def test_current_exact_scope_refresh_and_stale(tmp_path):
    clock=[1000];rows=[row("BTC"),row("USD","cash",[])]
    missed=[False];calls=[]
    def get(o,l):
        if missed[0]:raise RuntimeError("fixture outage")
        return page(rows,o,l)
    def candle(asset,interval):
        calls.append((asset,interval))
        if asset=="GLDX":raise RuntimeError("chart not available in fixture")
        return sample(asset,interval)
    f=Fleet(tmp_path,ADMIN,chart_source=candle,catalog_source=get)
    f.catalog.clock=lambda:clock[0]
    def seat(name):return f.dispatch("POST","/v2/admin/seats",{"name":name},ADMIN)[1]["seat"]
    a,b=seat("all"),seat("subset")
    assert f.dispatch("POST","/v2/admin/chart-contract",{"seat":a,"principal":"alice","account":"pa_aaaaaaaa","assets":["BTC"],"catalog_read":True},ADMIN)[0]==400
    g=f.dispatch("POST","/v2/admin/chart-contract",{"seat":a,"principal":"alice","account":"pa_aaaaaaaa","catalog_read":True},ADMIN)[1]
    h=f.dispatch("POST","/v2/admin/chart-contract",{"seat":b,"principal":"bob","account":"pa_bbbbbbbb","assets":["BTC"]},ADMIN)[1]
    getcat=lambda grant:f.dispatch("GET","/v2/chart/catalog",{},grant["token"])[1]
    all_before=getcat(g);subset=getcat(h)
    assert all_before["scope"]=="all-current-public" and all_before["scope_count"]==2
    assert [r["id"] for r in subset["markets"]]==["BTC"] and subset["remote_total"]==2
    assert f.dispatch("POST","/v2/chart/frame",{"account":"pa_aaaaaaaa","asset":"QNT","interval":"5m"},g["token"])[0]==404
    rows.extend([row("QNT"),row("GLDX","dex",["jupiter"],"A"*32)])
    assert getcat(g)["scope_count"]==2 # bounded cache
    clock[0]+=61
    new=getcat(g);assert new["scope_count"]==4 and new["catalog_revision"]!=all_before["catalog_revision"]
    assert getcat(h)["scope_count"]==1
    payload={"account":"pa_aaaaaaaa","asset":"QNT","interval":"5m","catalog_revision":new["catalog_revision"]}
    assert f.dispatch("POST","/v2/chart/frame",{**payload,"account":"pa_bbbbbbbb"},g["token"])[0]==403
    assert f.dispatch("POST","/v2/chart/frame",{**payload,"asset":"qnt"},g["token"])[0]==400
    assert f.dispatch("POST","/v2/chart/frame",{**payload,"asset":"QNT-USD"},g["token"])[0]==400
    assert f.dispatch("POST","/v2/chart/frame",{**payload,"asset":"USD"},g["token"])[0]==404
    assert f.dispatch("POST","/v2/chart/frame",{**payload,"catalog_revision":all_before["catalog_revision"]},g["token"])[0]==409
    assert f.dispatch("POST","/v2/chart/frame",{**payload,"account":"pa_bbbbbbbb"},h["token"])[0]==400
    code,qnt=f.dispatch("POST","/v2/chart/frame",payload,g["token"])
    assert code==200 and qnt["asset"]=="QNT" and qnt["catalog_market"]["id"]=="QNT" and qnt["status"]=="fresh"
    code,gldx=f.dispatch("POST","/v2/chart/frame",{**payload,"asset":"GLDX"},g["token"])
    assert code==200 and gldx["catalog_market"]["reported_solana_mint"]=="A"*32 and gldx["status"]=="unavailable" and not gldx["candles"]
    assert calls==[("QNT","5m"),("GLDX","5m")] and gldx["trade_authority"] is False
    missed[0]=True;clock[0]+=61
    stale=getcat(g);assert stale["status"]=="stale" and stale["scope_count"]==4
    assert f.dispatch("POST","/v2/chart/frame",payload,g["token"])[0]==409
    assert len(calls)==2 # stale catalog blocks even the scoped observation
    assert f.dispatch("POST","/v1/screen/touch",{"nx":.1,"ny":.2},g["token"])[0]==403

def test_fixed_page_transport(monkeypatch):
    calls=[]
    def run(args,**kwargs):
        calls.append(args);return subprocess.CompletedProcess(args,0,b"HTTP/1.1 200 OK\r\n\r\n{}",b"")
    monkeypatch.setattr(subprocess,"run",run)
    public_page(200)
    assert calls[0][-1]=="https://paper-arena.senda-ai.trade/api/v1/markets?limit=200&offset=200"
    assert "--location" not in calls[0] and "--insecure" not in calls[0] and calls[0][:2]==["curl","--disable"]
    with pytest.raises(ValueError):public_page(-1)

def test_revision_typed_rebind_budget_and_concurrent_viewers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from vlaptop.market_budget import MarketBudget,MarketThrottled
    clock=[1000];rows=[row("QNT"),row("GLDX","dex",["jupiter"],"A"*32)];calls=[];fail=[False]
    def get(o,l):
        calls.append(clock[0])
        if fail[0]:raise MarketThrottled(120)
        return page(rows,o,l)
    f=Fleet(tmp_path,ADMIN,chart_source=sample,catalog_source=get,market_budget=MarketBudget(clock=lambda:clock[0]))
    f.catalog.clock=lambda:clock[0]
    def grant(i):
        _,s=f.dispatch("POST","/v2/admin/seats",{"name":"seat"+str(i)},ADMIN)
        a="pa_"+str(i)*8;_,g=f.dispatch("POST","/v2/admin/chart-contract",{"seat":s["seat"],"principal":"p"+str(i),"account":a,"catalog_read":True},ADMIN);return g,a
    a,b=grant(1),grant(2)
    def cat(pair):return f.dispatch("GET","/v2/chart/catalog",{},pair[0]["token"])
    old=cat(a)[1];assert cat(b)[1]["catalog_revision"]==old["catalog_revision"] and calls==[1000]
    rows.append(row("SOL"));clock[0]+=60
    p={"account":a[1],"asset":"QNT","interval":"5m","catalog_revision":old["catalog_revision"]}
    code,error=f.dispatch("POST","/v2/chart/frame",p,a[0]["token"]);assert code==409 and error["code"]=="catalog_revision_changed" and "jpeg_b64" not in error
    with ThreadPoolExecutor(2) as pool:cats=list(pool.map(cat,[a,b]))
    assert calls==[1000,1060] and cats[0][1]["catalog_revision"]==cats[1][1]["catalog_revision"]
    new=cats[0][1];code,result=f.dispatch("POST","/v2/chart/frame",{**p,"catalog_revision":new["catalog_revision"]},a[0]["token"])
    assert code==200 and result["asset"]=="QNT" and result["interval"]=="5m"
    fail[0]=True;clock[0]+=60
    code,error=f.dispatch("POST","/v2/chart/frame",{**p,"catalog_revision":new["catalog_revision"]},a[0]["token"])
    assert code==409 and error["code"]=="catalog_unavailable" and error["retry_after_seconds"]==120
    for delta in (1,59,60,119):
        clock[0]=1120+delta
        assert cat(a)[1]["retry_after_seconds"]==120-delta
        assert cat(b)[1]["status"]=="stale"
    assert calls==[1000,1060,1120]
    fail[0]=False;clock[0]=1240;assert cat(a)[1]["status"]=="fresh" and calls[-1]==1240
    assert f.dispatch("POST","/v2/chart/frame",{**p,"account":b[1]},a[0]["token"])[0]==403

def test_revocation_during_catalog_rebind(tmp_path):
    from threading import Event,Thread
    entered=Event();release=Event();clock=[1000];calls=[]
    def get(o,l):
        calls.append(o)
        if len(calls)>1:
            entered.set();assert release.wait(5)
        return page([row("QNT"),row("SOL")] if len(calls)>1 else [row("QNT")],o,l)
    f=Fleet(tmp_path,ADMIN,chart_source=sample,catalog_source=get)
    f.catalog.clock=lambda:clock[0]
    def grant(i):
        _,s=f.dispatch("POST","/v2/admin/seats",{"name":"s"+str(i)},ADMIN)
        return f.dispatch("POST","/v2/admin/chart-contract",{"seat":s["seat"],"principal":"p"+str(i),"account":"pa_"+str(i)*8,"catalog_read":True},ADMIN)[1]
    a,b=grant(1),grant(2);assert f.dispatch("GET","/v2/chart/catalog",{},a["token"])[0]==200
    clock[0]+=60;results=[];t=Thread(target=lambda:results.append(f.dispatch("GET","/v2/chart/catalog",{},a["token"])))
    t.start()
    try:
        assert entered.wait(5)
        assert f.dispatch("GET","/v2/session",{},b["token"])[0]==200
        assert f.dispatch("POST","/v2/admin/revoke",{"grant_id":a["grant_id"]},ADMIN)[0]==200
    finally:release.set()
    t.join(5);assert not t.is_alive() and results[0][0]==401
    assert f.dispatch("GET","/v2/chart/catalog",{},a["token"])[0]==401
    assert f.dispatch("GET","/v2/chart/catalog",{},b["token"])[0]==200
    assert len(calls)==2
