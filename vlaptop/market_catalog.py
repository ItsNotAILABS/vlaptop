"""Bounded, complete remote Arena market catalog; exact IDs only."""
from __future__ import annotations
from datetime import datetime,timezone
import hashlib
import json
import math
import re
import subprocess
import threading
import time
from urllib.parse import urlencode
from .market_budget import public_json,MarketDeferred

HOST="https://paper-arena.senda-ai.trade"
ID=re.compile(r"[A-Z0-9]{1,20}")
LABEL=re.compile(r"[a-zA-Z0-9_.-]{1,40}")
MINT=re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
PAGE=200
MAX_ROWS=5000
MAX_BYTES=1024*1024

def valid_id(a):return isinstance(a,str) and ID.fullmatch(a) is not None and a not in {"CONSTRUCTOR"}
def utc(t):return datetime.fromtimestamp(t,timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
def digest(obj):return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def public_page(offset,limit=PAGE):
    if type(offset) is not int or not 0<=offset<MAX_ROWS or limit!=PAGE:raise ValueError("invalid catalog page")
    url=HOST+"/api/v1/markets?"+urlencode({"limit":limit,"offset":offset})
    return public_json(url,MAX_BYTES)

def read_catalog(get_page):
    rows=[];total=None;offset=0;source=None
    started=time.monotonic()
    while True:
        if time.monotonic()-started>60:raise ValueError("catalog deadline exceeded")
        page=get_page(offset,PAGE)
        if not isinstance(page,dict) or page.get("offset")!=offset or page.get("quote")!="USD" or page.get("limit")!=PAGE:raise ValueError("catalog pagination identity mismatch")
        count=page.get("total")
        if type(count) is not int or not 0<count<=MAX_ROWS or (total is not None and count!=total):raise ValueError("catalog size changed or exceeded bound")
        total=count
        label=page.get("source")
        if not isinstance(label,str) or not 1<=len(label)<=250 or (source is not None and label!=source):raise ValueError("catalog source mismatch")
        source=label
        items=page.get("assets")
        if not isinstance(items,list) or not 1<=len(items)<=PAGE or offset+len(items)>total:raise ValueError("invalid page size")
        rows.extend(items)
        nxt=page.get("next_offset")
        if nxt is None:
            if len(rows)!=total:raise ValueError("incomplete catalog")
            break
        if type(nxt) is not int or nxt!=offset+len(items) or nxt>=total:raise ValueError("pagination gap")
        offset=nxt
    grouped={};rejected=0
    def numeric(v):return v if type(v) in (int,float) and math.isfinite(v) and v>=0 else None
    for row in rows:
        if not isinstance(row,dict) or not valid_id(row.get("asset")):rejected+=1;continue
        a=row["asset"];kind=row.get("kind");symbol=row.get("symbol")
        venues=row.get("venues")
        if not isinstance(kind,str) or not LABEL.fullmatch(kind) or not isinstance(venues,list) or not all(isinstance(v,str) and LABEL.fullmatch(v) for v in venues) or len(venues)>20:
            rejected+=1;grouped.setdefault(a,[]).append({"id":a,"asset":a,"symbol":None,"kind":"invalid","venues":[],"min_usd":None,"reported_solana_mint":None,"reported_dex_liquidity_usd":None,"chart_status":"unsupported","chart_requestable":False});continue
        mint=row.get("solana_mint");mint=mint if isinstance(mint,str) and MINT.fullmatch(mint) else None
        eligible=kind in {"crypto","dex"} and symbol==a+"-USD" and bool(venues) and (kind!="dex" or mint is not None)
        rec={"id":a,"asset":a,"symbol":symbol if isinstance(symbol,str) and len(symbol)<=32 else None,
             "kind":kind,"venues":sorted(set(venues)),"min_usd":numeric(row.get("min_usd")),
             "reported_solana_mint":mint,"reported_dex_liquidity_usd":numeric(row.get("dex_liquidity_usd")),
             "chart_status":"not_checked" if eligible else "unsupported",
             "chart_requestable":eligible}
        grouped.setdefault(a,[]).append(rec)
    markets=[];duplicates=0
    for a,options in sorted(grouped.items()):
        if len(options)==1:markets.append(options[0]);continue
        duplicates+=len(options)-1
        markets.append({"id":a,"asset":a,"kind":"ambiguous","symbol":None,"venues":[],
                        "reported_solana_mint":None,"reported_dex_liquidity_usd":None,"min_usd":None,
                        "chart_status":"ambiguous","chart_requestable":False,"records_count":len(options)})
    identities=[{k:r.get(k) for k in ("id","symbol","kind","venues","reported_solana_mint","chart_requestable","records_count")} for r in markets]
    return {"markets":markets,"remote_total":total,"unique_ids":len(markets),"rejected_rows":rejected,
            "duplicate_rows":duplicates,"source":source,"quote":"USD","catalog_revision":digest(identities),"catalog_sha256":digest(markets)}

class MarketCatalog:
    def __init__(self,get_page=public_page,clock=time.time,*,mode="remote"):
        self.get_page=get_page;self.clock=clock;self.mode=mode;self.lock=threading.Lock();self.data=None;self.last_attempt=None;self.last_failure=None;self.retry_at=0

    def snapshot(self):
        with self.lock:
            now=int(self.clock())
            if (self.last_attempt is None or now-self.last_attempt>=60) and now>=self.retry_at:
                try:
                    result=read_catalog(self.get_page)
                    result["fetched_at"]=utc(int(self.clock()))
                    self.data=result;self.last_failure=None;self.retry_at=0
                except MarketDeferred as exc:
                    self.last_failure=exc.reason;self.retry_at=int(self.clock())+max(60,exc.retry_after)
                except subprocess.TimeoutExpired:self.last_failure="catalog timeout"
                except subprocess.CalledProcessError as exc:self.last_failure="catalog timeout" if exc.returncode==28 else "catalog HTTP error" if exc.returncode==22 else "catalog transport error"
                except (ValueError,TypeError,KeyError):self.last_failure="catalog validation failed"
                except Exception:self.last_failure="catalog source unavailable"
                self.last_attempt=int(self.clock())
            retry_after=max(1,(self.last_attempt or now)+60-now,self.retry_at-now) if self.last_failure else 0
            if self.data is None:
                return {"status":"unavailable","mode":self.mode,"markets":[],"remote_total":None,"error":self.last_failure,
                        "catalog_revision":None,"catalog_sha256":None,"fetched_at":None,"retry_after_seconds":retry_after}
            return {**self.data,"mode":self.mode,"status":"stale" if self.last_failure else "fresh","error":self.last_failure,"retry_after_seconds":retry_after}
