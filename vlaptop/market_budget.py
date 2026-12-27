"""Single-egress, process-shared, public-market-only admission and HTTP transport.

Every page, candle, and book attempt consumes the same rolling budget. No
queue that waits or retries on a caller's behalf: rejected reads get an
honest stale/unavailable response, preventing catch-up bursts.
"""
from __future__ import annotations
import json,math,subprocess,threading,time
from collections import deque
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

HOST="paper-arena.senda-ai.trade"
LANES={"candles","depth","catalog"}
DEFAULT_LIMIT=48
DEFAULT_DEPTH=12


class MarketDeferred(RuntimeError):
    def __init__(self,reason,retry_after):
        super().__init__(reason)
        self.reason=reason
        self.retry_after=max(1,math.ceil(retry_after))


class MarketThrottled(MarketDeferred):
    def __init__(self,retry_after):
        super().__init__("provider_rate_limited",retry_after)


def retry_seconds(value,now=None):
    """Parse Retry-After seconds or HTTP date; never shorten a valid delay."""
    try:
        s=value.strip()
        if s.isascii() and s.isdecimal():
            return max(1,int(s)) if len(s)<=12 else 10**12
        d=parsedate_to_datetime(s)
        if d.tzinfo is None:d=d.replace(tzinfo=timezone.utc)
        return max(1,math.ceil(d.timestamp()-(time.time() if now is None else now)))
    except (AttributeError,ValueError,TypeError,OverflowError):
        return 60


class MarketBudget:
    def __init__(self,limit=DEFAULT_LIMIT,depth_limit=DEFAULT_DEPTH,*,clock=time.monotonic):
        if type(limit) is not int or not 1<=limit<60 or type(depth_limit) is not int or not 1<=depth_limit<=limit:
            raise ValueError("market budget must be below 60/minute and include bounded depth quota")
        self.limit=limit;self.depth_limit=depth_limit;self.clock=clock
        self.lock=threading.Lock();self.attempts=deque();self.depth=deque();self.non_catalog=deque()
        self.catalog_reserve=min(4,max(0,limit-1))
        self.cooldown_until=0;self.recovery_until=0;self.next_recovery=0
        self.admitted=0;self.deferred=0;self.throttles=0

    def _claim(self,lane):
        if lane not in LANES:raise ValueError("invalid market route lane")
        with self.lock:
            now=self.clock()
            while self.attempts and now-self.attempts[0]>=60:self.attempts.popleft()
            while self.depth and now-self.depth[0]>=60:self.depth.popleft()
            while self.non_catalog and now-self.non_catalog[0]>=60:self.non_catalog.popleft()
            wait=[]
            if now<self.cooldown_until:wait.append(("provider_cooldown",self.cooldown_until-now))
            if len(self.attempts)>=self.limit:wait.append(("shared_market_budget",60-(now-self.attempts[0])))
            if lane!="catalog" and len(self.non_catalog)>=self.limit-self.catalog_reserve:wait.append(("catalog_headroom",60-(now-self.non_catalog[0])))
            if lane=="depth" and len(self.depth)>=self.depth_limit:wait.append(("depth_budget",60-(now-self.depth[0])))
            if now<self.recovery_until and now<self.next_recovery:wait.append(("provider_recovery_pacing",self.next_recovery-now))
            if wait:
                self.deferred+=1
                reason,delay=max(wait,key=lambda x:x[1]);raise MarketDeferred(reason,delay)
            self.attempts.append(now)
            if lane!="catalog":self.non_catalog.append(now)
            if lane=="depth":self.depth.append(now)
            if now<self.recovery_until:self.next_recovery=now+1
            self.admitted+=1

    def fetch(self,lane,read,*args):
        self._claim(lane)
        try:return read(*args)
        except MarketThrottled as exc:
            with self.lock:
                now=self.clock();self.throttles+=1
                self.cooldown_until=max(self.cooldown_until,now+exc.retry_after)
                self.recovery_until=self.cooldown_until+60
                self.next_recovery=max(self.next_recovery,self.cooldown_until)
            raise

    def wrap(self,lane,read):
        return lambda *args:self.fetch(lane,read,*args)

    def status(self):
        with self.lock:
            now=self.clock()
            return {"limit":self.limit,"depth_limit":self.depth_limit,"catalog_reserve":self.catalog_reserve,
                    "window_attempts":sum(now-x<60 for x in self.attempts),
                    "window_depth":sum(now-x<60 for x in self.depth),
                    "cooldown_seconds":max(0,math.ceil(self.cooldown_until-now)),
                    "admitted":self.admitted,"deferred":self.deferred,"provider_429":self.throttles}


def public_json(url,max_bytes):
    """One bounded, credential-free GET to fixed Arena market routes.
    Curl includes response headers so a provider HTTP429 Retry-After is
    visible. Reject redirects/other HTTP errors, no direct retry.
    """
    p=urlsplit(url)
    if p.scheme!="https" or p.netloc!=HOST or p.fragment or not (
      p.path=="/api/v1/markets" or p.path.startswith("/api/v1/candles/") or p.path.startswith("/api/v1/book/")):
        raise ValueError("only fixed Arena market reads")
    args=["curl","--disable","--silent","--show-error","--include","--suppress-connect-headers",
          "--proto","=https","--connect-timeout","5","--max-time","12","--max-filesize",str(max_bytes),
          "--request","GET","--header","Accept: application/json","--user-agent","vLaptop-chart/1","--url",url]
    r=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=14,check=True)
    raw=r.stdout
    if len(raw)>max_bytes+65536:raise ValueError("oversized market response")
    # Curl --include returns an HTTP header block, including interim 1xx
    # responses. CONNECT headers are explicitly suppressed.
    while True:
        head,sep,body=raw.partition(b"\r\n\r\n")
        if not sep or len(head)>65536:raise ValueError("invalid market HTTP headers")
        lines=head.decode("iso-8859-1").split("\r\n")
        parts=lines[0].split()
        if len(parts)<2 or not parts[0].startswith("HTTP/") or not parts[1].isdigit():
            raise ValueError("invalid market HTTP status")
        status=int(parts[1])
        if 100<=status<200:raw=body;continue
        break
    if status==429:
        delays=[retry_seconds(line.split(":",1)[1]) for line in lines[1:] if line.lower().startswith("retry-after:")]
        raise MarketThrottled(max(delays,default=60))
    if not 200<=status<300:
        raise subprocess.CalledProcessError(22,args)
    if len(body)>max_bytes:raise ValueError("oversized market JSON body")
    return json.loads(body)
