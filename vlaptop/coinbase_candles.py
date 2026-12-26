"""Optional private research-only exact Coinbase Exchange candle fallback.

No credentials, order routes, redirects, public redistribution, aliases, or
cross-provider bars. Runtime enablement is a separate explicit authorization.
"""
from datetime import datetime, timezone
import json
import math
import subprocess
import threading
import time
from urllib.parse import urlencode

HOST="https://api.exchange.coinbase.com"
# Deliberately small canonical crypto-spot shortlist; not the Arena catalog.
# Each product must also verify exact live metadata prior to use.
PRODUCTS={asset:asset+"-USD" for asset in (
    "BTC","ETH","SOL","XRP","ADA","LINK","DOGE","AVAX","LTC","UNI","NEAR","BCH","XLM","AAVE","SUI","ZEC"
)}
STEPS={"1m":60,"5m":300,"15m":900,"1h":3600,"4h":14400,"1d":86400}
MAX_BYTES=1024*1024

def utc(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")

def _get(product, *, start=None,end=None,gran=None):
    if product not in PRODUCTS.values():raise ValueError("product not approved")
    url=HOST+"/products/"+product
    if start is not None or end is not None or gran is not None:
        if type(start) is not int or type(end) is not int or gran not in (60,300,900,3600,86400) or start>=end or (end-start)>300*gran or start%gran or end%gran:
            raise ValueError("invalid candle range")
        url+="/candles?"+urlencode({"granularity":gran,"start":utc(start),"end":utc(end)})
    r=subprocess.run(["curl","--disable","--silent","--show-error","--fail",
        "--proto","=https","--connect-timeout","5","--max-time","12","--max-filesize",str(MAX_BYTES),
        "--request","GET","--header","Accept: application/json","--user-agent","vLaptop-chart/1","--url",url],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=14,check=True)
    if len(r.stdout)>MAX_BYTES:raise ValueError("oversized response")
    return json.loads(r.stdout)

def product_identity(meta,asset):
    if asset not in PRODUCTS or not isinstance(meta,dict):raise ValueError("product unavailable")
    if (meta.get("id"),meta.get("base_currency"),meta.get("quote_currency"),meta.get("status"))!=(PRODUCTS[asset],asset,"USD","online"):
        raise ValueError("exact product identity mismatch")
    if meta.get("trading_disabled") is not False:
        raise ValueError("product disabled or status unknown")
    return {"origin":"api.exchange.coinbase.com","product_id":PRODUCTS[asset],"base":asset,"quote":"USD",
            "scope":"exact Coinbase Exchange spot symbol, not Arena instrument identity or executable quote"}

def normalize(rows,asset,interval,start,end,now):
    step=STEPS[interval];gran=3600 if interval=="4h" else step
    if not isinstance(rows,list) or len(rows)>300:raise ValueError("invalid candle response")
    seen=set(); normalized=[]
    for row in rows:
        if not isinstance(row,list) or len(row)!=6:raise ValueError("invalid Coinbase candle")
        ts,l,h,o,c,v=row
        if type(ts) not in (int,float) or not math.isfinite(ts) or int(ts)!=ts or int(ts)%gran or ts>now:
            raise ValueError("unaligned or future interval")
        ts=int(ts)
        if ts in seen:raise ValueError("duplicate interval")
        seen.add(ts)
        if any(type(x) not in (int,float) or not math.isfinite(x) for x in (l,h,o,c,v)) or l<=0 or not l<=min(o,c)<=max(o,c)<=h or v<0:
            raise ValueError("invalid OHLCV")
        # Coinbase may return data before declared start; drop outside range.
        if not start<=ts<end or ts+gran>now:continue
        normalized.append((ts,o,h,l,c,v))
    normalized.sort()
    if not normalized or any(b[0]-a[0]!=gran for a,b in zip(normalized,normalized[1:])):
        raise ValueError("missing Coinbase intervals")
    if interval=="4h":
        grouped={}
        for row in normalized:grouped.setdefault(row[0]//step*step,[]).append(row)
        closed=[]
        for bucket,group in sorted(grouped.items()):
            expected=list(range(bucket,bucket+step,gran))
            if [r[0] for r in group]!=expected:
                if bucket in (min(grouped),max(grouped)):continue
                raise ValueError("incomplete internal 4h group")
            total=sum(r[5] for r in group)
            if not math.isfinite(total):raise ValueError("invalid grouped volume")
            closed.append((bucket,group[0][1],max(r[2] for r in group),min(r[3] for r in group),group[-1][4],total))
        normalized=closed
    if len(normalized)<24 or any(b[0]-a[0]!=step for a,b in zip(normalized,normalized[1:])):
        raise ValueError("insufficient contiguous fallback history")
    return [{"t":utc(ts),"open":o,"high":h,"low":l,"close":c,"volume":v} for ts,o,h,l,c,v in normalized[-48:]]

class CoinbaseSource:
    """REST candles intentionally cached >=60s, normally one interval; private only."""
    def __init__(self,get=_get, clock=time.time):
        self.get=get;self.clock=clock;self.lock=threading.RLock();self.products={};self.candles={}
    def __call__(self,asset,interval):
        if asset not in PRODUCTS or interval not in STEPS:raise ValueError("fallback outside shortlist")
        key=(asset,interval);now=int(self.clock());step=STEPS[interval]
        with self.lock:
            cached=self.candles.get(key)
            if cached and now-cached[0]<max(60,min(step,300)):
                if cached[1] is None:raise ValueError("cached source unavailable")
                return cached[1]
            try:
                product=self.products.get(asset)
                if not product or now-product[0]>=900:
                    identity=product_identity(self.get(PRODUCTS[asset]),asset)
                    self.products[asset]=(int(self.clock()),identity)
                else:identity=product[1]
                end=now//step*step;start=end-50*step;gran=3600 if interval=="4h" else step
                raw=self.get(PRODUCTS[asset],start=start,end=end,gran=gran)
                bars=normalize(raw,asset,interval,start,end,int(self.clock()))
                data={"asset":asset,"granularity":step,"source":"coinbase-exchange","candles":bars,
                      "market_identity":identity,"source_acquisition_cutoff":utc(now),"provider_observed_at":utc(int(self.clock()))}
                self.candles[key]=(int(self.clock()),data)
                return data
            except Exception:
                self.candles[key]=(int(self.clock()),None)
                raise
