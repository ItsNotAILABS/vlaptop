"""Exact scoped public CEX-depth observation, never an executable quote."""
from __future__ import annotations
import json,math,subprocess,threading,time
from datetime import datetime,timezone
from urllib.parse import urlencode
from .market_catalog import valid_id
from .market_budget import public_json,MarketDeferred

CEX={"coinbase","kraken","binanceus","gemini"}
DEPTH=20
MAX_BYTES=1024*1024
HOST="https://paper-arena.senda-ai.trade"

def utc(t):return datetime.fromtimestamp(t,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
def public_depth(asset):
    if not valid_id(asset):raise ValueError("invalid market")
    return public_json(HOST+"/api/v1/book/"+asset+"?"+urlencode({"depth":DEPTH}),MAX_BYTES)

def unavailable(reason):
    return {"status":"unavailable","reason":reason,"source":None,"observed_at":None,
            "bids":[],"asks":[],"quote_authority":False,"depth_authority":False}

def validate_depth(raw,market,now):
    # DEX ladder isn't a resting book; API has no verified mint in the depth body.
    asset=market["id"]
    if market.get("kind")!="crypto" or market.get("symbol")!=asset+"-USD":
        return unavailable("DEX ladder or exact CEX identity not verified")
    allowed=set(market.get("venues",[]))&CEX
    if not allowed:return unavailable("No exact catalog CEX venues")
    if not isinstance(raw,dict) or raw.get("asset")!=asset:return unavailable("Book asset identity mismatch")
    at=raw.get("at")
    try:
        if not isinstance(at,str):raise ValueError()
        stamp=datetime.fromisoformat(at.replace("Z","+00:00"))
        if stamp.utcoffset() is None:raise ValueError()
        age=now-stamp.timestamp()
        if age< -2:raise ValueError()
    except (TypeError,ValueError,OverflowError):return unavailable("Book observation time invalid")
    if age>45:return {**unavailable("Book observation stale"),"status":"stale","observed_at":utc(stamp.timestamp()),"source":"paper-arena-aggregate-book"}
    seen_venues=raw.get("venues")
    if not isinstance(seen_venues,list) or any(not isinstance(v,str) or v not in CEX|{"jupiter"} for v in seen_venues):
        return unavailable("Unknown book venue")
    out={};omitted=0
    for side in ("bids","asks"):
        rows=raw.get(side)
        if not isinstance(rows,list) or not 1<=len(rows)<=DEPTH:return unavailable("Book side invalid")
        levels=[];seen=set()
        for row in rows:
            if not isinstance(row,dict):return unavailable("Book level invalid")
            venue=row.get("venue");price=row.get("price");size=row.get("size")
            if type(price) not in (int,float) or type(size) not in (int,float) or not math.isfinite(price) or not math.isfinite(size) or not 0<price<=1e15 or not 0<size<=1e30:
                return unavailable("Book level invalid")
            if not isinstance(venue,str):return unavailable("Book venue identity mismatch")
            if venue=="jupiter":omitted+=1;continue
            if venue not in allowed or venue not in seen_venues:return unavailable("Book venue identity mismatch")
            pair=(venue,price)
            if pair in seen:return unavailable("Duplicate venue level")
            seen.add(pair);levels.append({"price":price,"size":size,"venue":venue})
        if not levels:return unavailable("No verified two-sided CEX depth")
        prices=[i["price"] for i in levels]
        if prices!=sorted(prices,reverse=side=="bids"):return unavailable("Unordered book levels")
        out[side]=levels
    if out["bids"][0]["price"]>=out["asks"][0]["price"]:return unavailable("Locked or crossed aggregated book")
    return {"status":"fresh","reason":None,"source":"paper-arena-aggregate-book","observed_at":utc(stamp.timestamp()),
            **out,"excluded_jupiter_levels":omitted,"quote_authority":False,"depth_authority":False,
            "scope":"Public aggregated CEX depth; not an executable quote, order route, or DEX resting book"}

class Books:
    def __init__(self, fetch=public_depth):
        self.fetch=fetch;self.cache={};self.lock=threading.Lock();self.stripes=[threading.Lock() for _ in range(32)]
    def observe(self,market):
        if market.get("kind")!="crypto" or market.get("symbol")!=market["id"]+"-USD":
            return unavailable("DEX ladder or exact CEX identity not verified")
        key=(market["id"],tuple(market.get("venues",[])))
        with self.stripes[hash(key)%len(self.stripes)]:
            now=int(time.time())
            with self.lock:r=self.cache.get(key)
            if r and now<r[0]:
                return validate_depth(r[1],market,time.time()) if r[1] is not None else unavailable(r[2])
            reason="Book source unavailable";delay=30
            try:raw=self.fetch(market["id"])
            except MarketDeferred as exc:raw=None;reason=exc.reason;delay=exc.retry_after
            except Exception:raw=None;delay=30
            with self.lock:
                if len(self.cache)>=256 and key not in self.cache:del self.cache[next(iter(self.cache))]
                self.cache[key]=(int(time.time())+max(1,delay),raw,reason)
            return validate_depth(raw,market,time.time()) if raw is not None else unavailable(reason)
