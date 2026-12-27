from datetime import datetime, timezone
import base64
import hashlib
import time
from pathlib import Path
from chart_fixture_fleet import Fleet
from vlaptop.charts import validate, public_candles

ADMIN="fixture-admin-"+"a"*40
def fixture_catalog(offset,limit):
    rows=[{"asset":a,"kind":"crypto","symbol":a+"-USD","venues":["coinbase"],"min_usd":1} for a in ("BTC","ETH","SOL","QNT","ZEC","UNI")]
    return {"offset":offset,"limit":limit,"quote":"USD","total":len(rows),"source":"synthetic catalog fixture","next_offset":None,"assets":rows}

def sample(asset, interval, stale=False):
    step=300; now=int(time.time()); start=(now//step-60)*step
    if stale:start-=3600
    return {"asset":asset,"granularity":step,"source":"fixture","candles":[
        {"t":datetime.fromtimestamp(start+i*step,timezone.utc).isoformat(),"open":100+i,"close":100+i+.5,"high":101+i,"low":99+i,"volume":i+1}
        for i in range(60)]}
def setup(tmp_path, source=sample):
    f=Fleet(tmp_path,ADMIN,chart_source=source,catalog_source=fixture_catalog)
    def provision(name):return f.dispatch("POST","/v2/admin/seats",{"name":name},ADMIN)[1]["seat"]
    a,b=provision("a"),provision("b")
    def grant(seat,principal,account,assets=["BTC"]):
        return f.dispatch("POST","/v2/admin/chart-contract",dict(seat=seat,principal=principal,account=account,assets=assets),ADMIN)
    return f,a,b,grant
def test_contract_scope_and_sequence(tmp_path):
    f,a,b,grant=setup(tmp_path)
    code,g=grant(a,"alice","pa_aaaaaaaa");assert code==201
    code,h=grant(b,"bob","pa_bbbbbbbb");assert code==201
    assert grant(a,"alice","pa_bbbbbbbb")[0]==409
    assert grant(b,"alice","pa_aaaaaaaa")[0]==409
    assert grant(a,"mallory","pa_aaaaaaaa")[0]==409
    call=lambda method,path,body={},t=g["token"]:f.dispatch(method,path,body,t)
    c=call("GET","/v2/chart/contract")[1]
    assert c["account"]=="pa_aaaaaaaa" and c["trade_authority"] is False
    assert call("GET","/v2/chart/contract",t=h["token"])[1]["account"]=="pa_bbbbbbbb"
    payload={"account":c["account"],"asset":"BTC","interval":"5m"}
    assert call("POST","/v2/chart/frame",payload,t=h["token"])[0]==403
    assert call("POST","/v2/chart/frame",{**payload,"asset":"ETH"})[0]==400
    for method,path,body in [("GET","/v1/vcomp/memory",{}),("POST","/v1/screen/touch",{"nx":.2,"ny":.2}),("POST","/api/v1/buy",{}),("POST","/v1/screen/see",{"which":"machine"})]:
        assert call(method,path,body)[0]==403
    status,frame=call("POST","/v2/chart/frame",payload)
    assert status==200 and frame["sequence"]==1 and frame["status"]=="fresh" and frame["trade_authority"] is False
    jpeg=base64.b64decode(frame["jpeg_b64"]);assert hashlib.sha256(jpeg).hexdigest()==frame["sha256"] and jpeg[:2]==b"\xff\xd8"
    (tmp_path/"synthetic-market-frame.jpg").write_bytes(jpeg)
    assert call("POST","/v2/chart/frame",payload)[1]["sequence"]==2
    f=Fleet(tmp_path,ADMIN,chart_source=sample,catalog_source=fixture_catalog)
    assert call("POST","/v2/chart/frame",payload)[1]["sequence"]==3
    assert f.dispatch("POST","/v2/admin/revoke",{"grant_id":g["grant_id"]},ADMIN)[0]==200
    assert call("GET","/v2/chart/contract")[0]==401
    _,rotated=grant(a,"alice","pa_aaaaaaaa")
    assert call("POST","/v2/chart/frame",payload,t=rotated["token"])[1]["sequence"]==4
    assert f.dispatch("POST","/v2/admin/grants",{"seat":a,"principal":"alice","role":"chart"},ADMIN)[0]==400

def test_bad_and_stale_observations(tmp_path):
    for case,source,expected in [
        ("stale",lambda a,i:sample(a,i,True),"stale"),
        ("wrong",lambda a,i:sample("ETH",i),"unavailable"),
        ("gapped",lambda a,i:{**sample(a,i),"candles":sample(a,i)["candles"][:30]+sample(a,i)["candles"][31:]},"unavailable"),
        ("error",lambda a,i:None,"unavailable")]:
        f,a,b,grant=setup(tmp_path/case,source)
        g=grant(a,"alice","pa_aaaaaaaa")[1]
        status,d=f.dispatch("POST","/v2/chart/frame",{"account":"pa_aaaaaaaa","asset":"BTC","interval":"5m"},g["token"])
        assert status==200 and d["status"]==expected and d["trade_authority"] is False
        if expected=="unavailable":assert d["candles"]==[] and d["closed_through"] is None

def test_other_seat_available_and_revocation_during_chart_read(tmp_path):
    import threading
    entered=threading.Event(); proceed=threading.Event()
    def blocked(asset,interval):
        entered.set()
        assert proceed.wait(10)
        return sample(asset,interval)
    f,a,b,grant=setup(tmp_path,blocked)
    g=grant(a,"alice","pa_aaaaaaaa")[1];h=grant(b,"bob","pa_bbbbbbbb")[1]
    result=[]
    thread=threading.Thread(target=lambda:result.append(f.dispatch("POST","/v2/chart/frame",{"account":"pa_aaaaaaaa","asset":"BTC","interval":"5m"},g["token"])))
    thread.start()
    try:
        assert entered.wait(5)
        assert f.dispatch("GET","/v2/chart/contract",{},h["token"])[0]==200
        assert f.dispatch("POST","/v2/admin/revoke",{"grant_id":g["grant_id"]},ADMIN)[0]==200
    finally:proceed.set()
    thread.join(15)
    assert not thread.is_alive() and result[0][0]==401

def test_public_transport_fixed_host_no_credentials(monkeypatch):
    import subprocess
    from vlaptop import charts
    calls=[]
    def run(args,**kwargs):
        calls.append((args,kwargs))
        return subprocess.CompletedProcess(args,0,b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{"asset":"BTC"}',b'')
    monkeypatch.setattr(charts.subprocess,"run",run)
    assert charts.public_candles("BTC","5m")=={"asset":"BTC"}
    args,kw=calls[0]
    assert args[:2]==["curl","--disable"] and args[-1]=="https://paper-arena.senda-ai.trade/api/v1/candles/BTC?interval=5m"
    assert "--location" not in args and "--insecure" not in args and "--noproxy" not in args
    assert "--request" in args and args[args.index("--request")+1]=="GET"
    assert args[args.index("--header")+1]=="Accept: application/json"
    assert kw["timeout"]==14 and kw["check"] and "shell" not in kw
    import pytest
    for asset,interval in [("https://example.com","5m"),("BTC","../../orders"),("BTC?key=abc","5m")]:
        with pytest.raises(ValueError):charts.public_candles(asset,interval)
    assert len(calls)==1
