import base64, hashlib, io, json
import pytest
from vlaptop.chart_workstation import indicators
from chart_fixture_fleet import Fleet
from test_charts import ADMIN, setup, sample

def test_indicators_reference():
    def rows(seq):return [{"close":x} for x in seq]
    a=indicators(rows(list(range(1,31))))
    assert a["ema9"][:8]==[None]*8 and a["ema9"][8]==5
    assert a["ema9"][-1]==26 and a["ema21"][-1]==20 and a["rsi14"][14]==100
    assert indicators(rows([5]*30))["rsi14"][-1]==50
    assert indicators(rows(list(range(30,0,-1))))["rsi14"][-1]==0
    assert indicators(rows([1,2]))["ema21"]==[None,None]

def test_snapshot_hash_screen_layout_and_scope(tmp_path):
    Image=pytest.importorskip("PIL.Image")
    f,a,b,grant=setup(tmp_path)
    g=grant(a,"alice","pa_aaaaaaaa",["BTC","SOL"])[1]
    payload={"account":"pa_aaaaaaaa","asset":"BTC","interval":"5m"}
    keys=["account","seat","principal","asset","interval","sequence","captured_at","closed_through","status","source","assets","candles","market_identity","source_route","provider_observed_at","acquisition_cutoff","source_acquisition_cutoff","observation_mode","catalog_market","catalog_revision","catalog_mode","catalog_scope_total","indicators","trade_authority"]
    for layout,shape in [("desktop",(1280,720)),("mobile",(720,960))]:
        code,x=f.dispatch("POST","/v2/chart/frame",{**payload,"layout":layout},g["token"])
        assert code==200 and x["render_engine"]=="pillow-workstation"
        raw=base64.b64decode(x["jpeg_b64"]);im=Image.open(io.BytesIO(raw));assert im.size==shape and x["frame"]==dict(w=shape[0],h=shape[1])
        digest=hashlib.sha256(json.dumps({k:x[k] for k in keys},sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
        assert x["snapshot_sha256"]==digest
        assert x["indicators"]==indicators(x["candles"])
        assert x["assets"]==["BTC","SOL"] and x["trade_authority"] is False
        im.save(tmp_path/(layout+".jpg"))
    assert f.dispatch("POST","/v2/chart/frame",{**payload,"layout":"../../not-allowed"},g["token"])[0]==400
    assert f.dispatch("POST","/v2/chart/frame",{**payload,"account":"pa_bbbbbbbb","layout":"desktop"},g["token"])[0]==403
