"""Read-only, account-labelled market observation frames; never a trading credential."""
from __future__ import annotations
import base64
from datetime import datetime, timezone
import hashlib
import json
import math
import re
import threading
import time
import subprocess
from urllib.parse import urlencode
from .board import Board
from .jpeg import encode_jpeg
from .chart_workstation import indicators,render_workstation,LAYOUTS
from .coinbase_candles import PRODUCTS
from .market_catalog import ID
from .market_budget import public_json,MarketDeferred

ORIGIN = "https://paper-arena.senda-ai.trade"
INTERVALS = {"1m":60, "5m":300, "15m":900, "1h":3600, "4h":14400,"1d":86400}
ACCOUNT = re.compile(r"pa_[a-z0-9]{8}")
ASSET = ID
SOURCE = re.compile(r"[a-zA-Z0-9_.-]{1,40}")
MAX_BARS = 48
MAX_BYTES = 1024 * 1024
CONTRACT = "vlaptop.chart.contract.v1"
FRAME = "vlaptop.chart.frame.v1"

def public_candles(asset, interval):
    if not ASSET.fullmatch(asset) or interval not in INTERVALS:
        raise ValueError("invalid market")
    url = ORIGIN + "/api/v1/candles/" + asset + "?" + urlencode({"interval":interval})
    return public_json(url,MAX_BYTES)

def utc(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")

def validate(payload, asset, interval, now, *, cutoff=None):
    cutoff=now if cutoff is None else min(now,cutoff)
    step=INTERVALS[interval]
    if not isinstance(payload,dict) or payload.get("asset")!=asset or payload.get("granularity")!=step:
        raise ValueError("market identity mismatch")
    source=payload.get("source")
    if not isinstance(source,str) or not SOURCE.fullmatch(source):
        raise ValueError("unidentified source")
    series=payload.get("candles")
    if not isinstance(series,list) or len(series)>1000:
        raise ValueError("invalid series")
    bars=[]
    previous=None
    for row in series:
        if not isinstance(row,dict):
            raise ValueError("invalid candle")
        stamp=row.get("t")
        if not isinstance(stamp,str):
            raise ValueError("invalid time")
        d=datetime.fromisoformat(stamp.replace("Z","+00:00"))
        if d.utcoffset() is None:
            raise ValueError("timezone required")
        ts=d.timestamp()
        if ts%step!=0 or (previous is not None and ts<=previous) or ts>now:
            raise ValueError("invalid ordering or future candle")
        previous=ts
        prices=[row.get(k) for k in ("open","high","low","close","volume")]
        if any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for v in prices):
            raise ValueError("invalid OHLCV")
        o,h,l,c,v=prices
        if l<=0 or not l<=min(o,c)<=max(o,c)<=h:
            raise ValueError("invalid OHLC bounds")
        if ts+step>cutoff:
            continue
        bars.append({"t":utc(ts),"open":o,"high":h,"low":l,"close":c,"volume":v})
    bars=bars[-MAX_BARS:]
    if len(bars)<12:
        raise ValueError("insufficient closed candles")
    times=[datetime.fromisoformat(r["t"].replace("Z","+00:00")).timestamp() for r in bars]
    if any(b-a!=step for a,b in zip(times,times[1:])):
        raise ValueError("candle gaps")
    close=times[-1]+step
    return {"source":source,"candles":bars,"closed_through":utc(close),
            "status":"fresh" if now-close<=2*step else "stale",
            "closed_ts":close}

def failure_code(exc):
    if isinstance(exc,MarketDeferred):return exc.reason
    if isinstance(exc,subprocess.TimeoutExpired):return "timeout"
    if isinstance(exc,subprocess.CalledProcessError):
        return "timeout" if exc.returncode==28 else "http_error" if exc.returncode==22 else "transport_error"
    if isinstance(exc,json.JSONDecodeError):return "invalid_payload"
    if isinstance(exc,ValueError):return "failed_validation_or_cached_unavailable"
    return "provider_error"

def unavailable(asset):
    return {"status":"unavailable","source":None,"candles":[],"closed_through":None,
            "market_identity":{"origin":None,"asset":asset,"scope":"no verified market data"},
            "provider_observed_at":None}

def primary_identity(asset):
    return {"origin":"paper-arena.senda-ai.trade","asset":asset,"scope":"provider-reported symbol; no mint or executable quote proof"}

def validate_fallback(payload,asset,interval,now,*,cutoff=None):
    if asset not in PRODUCTS or not isinstance(payload,dict) or payload.get("source")!="coinbase-exchange":
        raise ValueError("invalid fallback source")
    ident=payload.get("market_identity")
    if not isinstance(ident,dict) or (ident.get("origin"),ident.get("product_id"),ident.get("base"),ident.get("quote"))!=("api.exchange.coinbase.com",PRODUCTS[asset],asset,"USD"):
        raise ValueError("fallback identity mismatch")
    observed=payload.get("provider_observed_at")
    if not isinstance(observed,str):raise ValueError("missing fallback observation time")
    ts=datetime.fromisoformat(observed.replace("Z","+00:00"))
    if ts.utcoffset() is None or ts.timestamp()>now:raise ValueError("invalid fallback observation time")
    source_cutoff=timestamp(payload["source_acquisition_cutoff"]) if payload.get("source_acquisition_cutoff") else ts.timestamp()
    if source_cutoff>ts.timestamp():raise ValueError("invalid source acquisition cutoff")
    effective=min(now if cutoff is None else cutoff,source_cutoff)
    data=validate(payload,asset,interval,now,cutoff=effective)
    if len(data["candles"])<24:raise ValueError("insufficient fallback history")
    data.update(market_identity={"origin":"api.exchange.coinbase.com","product_id":PRODUCTS[asset],"base":asset,"quote":"USD",
                                "scope":"exact Coinbase Exchange spot symbol; no Arena instrument identity or executable quote proof"},
                provider_observed_at=utc(ts.timestamp()),acquisition_cutoff=utc(effective),source_acquisition_cutoff=utc(source_cutoff))
    return data

def compare(primary,fallback):
    a={r["t"]:r["close"] for r in primary["candles"]}
    overlapping=[abs(r["close"]-a[r["t"]])/a[r["t"]] for r in fallback["candles"] if r["t"] in a]
    if not overlapping:return {"status":"not_comparable","overlap":0,"max_close_deviation_pct":None}
    maximum=max(overlapping)*100
    return {"status":"discrepancy" if not math.isfinite(maximum) or maximum>2 else "within_guardrail",
            "overlap":len(overlapping),"max_close_deviation_pct":maximum if math.isfinite(maximum) else None}

def timestamp(value):
    if not isinstance(value,str):raise ValueError("timestamp required")
    d=datetime.fromisoformat(value.replace("Z","+00:00"))
    if d.utcoffset() is None:raise ValueError("timezone required")
    return d.timestamp()

def restrict_snapshot(data,asset,interval,cutoff,now):
    # Previously captured closed bars cannot become more complete by replaying
    # a response later; only restrict an already validated historical snapshot.
    result=dict(data)
    original=result.get("acquisition_cutoff")
    bound=min(cutoff,timestamp(original)) if original else cutoff
    result["source_acquisition_cutoff"]=result.get("source_acquisition_cutoff",original)
    result["acquisition_cutoff"]=utc(bound)
    step=INTERVALS[interval]
    rows=[r for r in result["candles"] if timestamp(r["t"])+step<=bound]
    if len(rows)<12 and result["candles"]:
        result.update(status="unavailable",candles=[],closed_through=None,closed_ts=None,cutoff_error="insufficient closed history at acquisition cutoff")
    elif rows:
        closed=timestamp(rows[-1]["t"])+step
        result.update(candles=rows,closed_through=utc(closed),closed_ts=closed,status="fresh" if now-closed<=2*step and result.get("observation_mode")!="archive" and not result.get("refresh_deferred") else "stale")
    return result

class Charts:
    def __init__(self, fetch=public_candles, *, fallback=None, fixture=False):
        self.fetch=fetch;self.fallback=fallback;self.fixture=fixture;self.cache={}
        self.lock=threading.Lock()
        # Fixed stripes keep the lock set bounded; never hold the global lock over I/O.
        self.stripes=[threading.Lock() for _ in range(64)]
    def observe(self,asset,interval,*,allow_fallback=False,cutoff=None):
        allowed=allow_fallback is True and self.fallback is not None and asset in PRODUCTS
        key=(asset,interval,allowed)
        with self.stripes[hash(key)%len(self.stripes)]:
            now=int(time.time());bound=now if cutoff is None else min(now,cutoff)
            with self.lock:row=self.cache.get(key)
            if row is not None and now<row[0]:
                return restrict_snapshot(row[1],asset,interval,bound,now)
            primary_error=None;retry_delay=60;primary_deferred=False
            try:
                started=int(time.time())
                raw=self.fetch(asset,interval)
                observed=int(time.time())
                if self.fixture and isinstance(raw,dict):
                    if raw.get("_fixture_acquired_at"):
                        original=timestamp(raw["_fixture_acquired_at"])
                        if original>started:raise ValueError("fixture acquisition timestamp future")
                        started=min(started,original);observed=original
                    if raw.get("_fixture_cutoff"):
                        original_cutoff=timestamp(raw["_fixture_cutoff"])
                        if original_cutoff>started:raise ValueError("fixture cutoff future")
                        started=min(started,original_cutoff)
                        if not raw.get("_fixture_acquired_at"):observed=None
                acquired=min(bound,started)
                primary=validate(raw,asset,interval,int(time.time()),cutoff=acquired)
                primary.update(market_identity=primary_identity(asset),provider_observed_at=utc(observed) if observed is not None else None,acquisition_cutoff=utc(acquired),source_acquisition_cutoff=utc(started),observation_mode="archive" if self.fixture and isinstance(raw,dict) and (raw.get("_fixture_cutoff") or raw.get("_fixture_acquired_at")) else "fixture" if self.fixture else "remote")
                if primary["observation_mode"]=="archive":primary["status"]="stale"
            except Exception as exc:
                primary=unavailable(asset);primary_error=failure_code(exc)
                if isinstance(exc,MarketDeferred):retry_delay=exc.retry_after;primary_deferred=True
                if row is not None and row[1].get("candles") and row[1].get("source_route",{}).get("selected")=="arena":
                    primary={**row[1],"status":"stale","refresh_deferred":True}
                elif isinstance(exc,MarketDeferred):
                    primary["refresh_deferred"]=True
            route={"selected":"arena" if primary["source"] else "none","primary_status":primary["status"],
                   "fallback_status":"not_requested" if allowed else "not_enabled_or_approved","primary_error":primary_error,"fallback_error":None,"comparison":None,"evaluated_at":utc(int(time.time()))}
            if primary_error:route["retry_after_seconds"]=retry_delay
            result=primary
            if primary["status"]!="fresh" and allowed and not primary_deferred:
                try:fallback=validate_fallback(self.fallback(asset,interval),asset,interval,int(time.time()),cutoff=bound)
                except Exception as exc:fallback=unavailable(asset);route["fallback_error"]=failure_code(exc)
                route["fallback_status"]=fallback["status"]
                if primary["candles"] and fallback["candles"]:
                    route["comparison"]=compare(primary,fallback)
                discrepant=route["comparison"] is not None and route["comparison"]["status"]=="discrepancy"
                # Whole-snapshot switch only. Fresh primary always wins; don't replace
                # valid stale primary with stale fallback, and reject discrepant overlap.
                if not discrepant and (fallback["status"]=="fresh" or (primary["status"]=="unavailable" and fallback["status"]=="stale")):
                    result=fallback;route["selected"]="coinbase_internal_research"
                elif discrepant:route["fallback_status"]="rejected_discrepancy"
            result={**result,"source_route":route}
            now=int(time.time())
            if result.get("closed_ts") is not None:
                result["status"]="fresh" if now-result["closed_ts"]<=2*INTERVALS[interval] and result.get("observation_mode")!="archive" and not result.get("refresh_deferred") else "stale"
            step=INTERVALS[interval]
            # Fresh closed bars are immutable through the next interval edge;
            # allow a small provider settle window. Stale/unavailable retries
            # are bounded, and provider cooldown is never shortened.
            latest=result.get("closed_ts")
            if result["status"]=="fresh" and latest is not None and latest>=now//step*step:
                due=max(now+1,latest+step+2)
            elif primary_error:due=now+max(1,retry_delay)
            else:due=now+60
            with self.lock:
                if len(self.cache)>=256 and key not in self.cache:del self.cache[next(iter(self.cache))]
                self.cache[key]=(due,result)
            return restrict_snapshot(result,asset,interval,bound,now)

def render(account,asset,interval,observed,seq,stamp):
    w,h=640,360
    b=Board(w,h)
    b._fill((9,15,23))
    b._fill_rect(0,0,w,29,(20,35,44))
    text=(225,237,241); muted=(137,164,176)
    good=(65,226,165); bad=(255,111,113); amber=(248,190,87)
    b._text(12,9,"VLAPTOP MARKET OBSERVER | PAPER ARENA",text)
    b._text(12,41,account+" | "+asset+" / "+interval.upper(),text)
    state=observed["status"].upper()
    b._text(12,55,state+" | FRAME "+str(seq)+" | "+stamp,good if state=="FRESH" else amber)
    b._text(12,69,"SOURCE "+str(observed.get("source") or "NONE")+(" INTERNAL ONLY" if observed.get("source_route",{}).get("selected")=="coinbase_internal_research" else "")+" | CLOSED "+str(observed.get("closed_through") or "UNAVAILABLE"),muted)
    rows=observed["candles"]
    if rows:
        x,y,cw,ch=16,92,558,196
        lo=min(r["low"] for r in rows); hi=max(r["high"] for r in rows)
        span=hi-lo or max(abs(hi)*.001,1e-9)
        py=lambda price: y+ch-round((price-lo)/span*ch)
        for i in range(5):
            yy=y+round(i*ch/4)
            b._fill_rect(x,yy,cw,1,(39,57,68))
            b._text(x+cw+6,yy-2,f"{hi-span*i/4:.5g}",muted)
        pitch=cw/len(rows)
        vmax=max(r["volume"] for r in rows) or 1
        for i,r in enumerate(rows):
            xx=x+round((i+.5)*pitch); col=good if r["close"]>=r["open"] else bad
            top=py(r["high"]); bottom=py(r["low"])
            b._fill_rect(xx,top,1,max(1,bottom-top+1),col)
            top=min(py(r["open"]),py(r["close"])); height=max(1,abs(py(r["open"])-py(r["close"])))
            bw=max(2,round(pitch*.65)); b._fill_rect(xx-bw//2,top,bw,height,col)
            vh=max(1,round(29*r["volume"]/vmax)); b._fill_rect(xx-bw//2,327-vh,bw,vh,col)
        b._text(x,334,rows[0]["t"][11:16],muted)
        b._text(x+cw-20,334,rows[-1]["t"][11:16],muted)
        b._text(12,345,"PUBLIC CANDLES | READ ONLY | NO EXECUTION AUTHORITY",muted)
    else:
        b._text(22,180,"NO VERIFIED CANDLES - DO NOT INFER A MARKET SIGNAL",amber)
    return encode_jpeg(bytes(b.pixels),w,h,quality=85)

def frame(contract,asset,interval,seq,obs,layout="desktop"):
    stamp=utc(int(time.time()))
    core={"account":contract["account"],"seat":contract["seat"],"principal":contract["principal"],
          "asset":asset,"interval":interval,"sequence":seq,"captured_at":stamp,
          "closed_through":obs["closed_through"],"status":obs["status"],"source":obs["source"],
          "assets":contract.get("assets",[asset]),"candles":obs["candles"],
          "market_identity":obs.get("market_identity",primary_identity(asset)),
          "source_route":obs.get("source_route",{"selected":"arena","primary_status":obs["status"],"fallback_status":"not_enabled_or_approved","comparison":None}),
          "provider_observed_at":obs.get("provider_observed_at",stamp if obs["source"] else None),
          "acquisition_cutoff":obs.get("acquisition_cutoff"),"source_acquisition_cutoff":obs.get("source_acquisition_cutoff"),"observation_mode":obs.get("observation_mode"),
          "catalog_market":contract.get("catalog_market"),"catalog_revision":contract.get("catalog_revision"),"catalog_mode":contract.get("catalog_mode"),"catalog_scope_total":contract.get("catalog_scope_total"),
          "indicators":indicators(obs["candles"]),"trade_authority":False}
    core["snapshot_sha256"]=hashlib.sha256(json.dumps(core,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    try:
        jpeg,dimensions=render_workstation(core,layout)
        engine="pillow-workstation"
    except ImportError:
        jpeg=render(contract["account"],asset,interval,obs,seq,stamp)
        dimensions={"w":640,"h":360};engine="legacy-rgb"
    return {"schema":FRAME,"ok":True,**core,"layout":layout,
            "render_engine":engine,"mime":"image/jpeg","frame":dimensions,"jpeg_b64":base64.b64encode(jpeg).decode(),
            "sha256":hashlib.sha256(jpeg).hexdigest()}
