"""One scoped multi-timeframe snapshot and deterministic host composite."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import base64,hashlib,json,time,io
from .charts import utc,timestamp,restrict_snapshot,unavailable
from .chart_workstation import indicators,format_num
from .market_depth import unavailable as missing_book
from .board import Board
from .jpeg import encode_jpeg

CORE=("1h","15m","5m")
EXTRAS=("1m","4h")
SCHEMA="vlaptop.workstation.snapshot.v1"

def render_composite(snapshot,layout):
    try:from PIL import Image,ImageDraw,ImageFont
    except ImportError:
        b=Board(640,360);b._fill((10,14,22))
        b._text(10,10,"VLAPTOP MULTI TIMEFRAME / LIMIT RENDERER",(255,170,75))
        b._text(10,30,snapshot["asset"]+" "+snapshot["account"]+" SNAPSHOT "+snapshot["snapshot_sha256"][:12],(220,225,230))
        for i,p in enumerate(snapshot["intervals"]):
            b._text(10,60+i*32,p["interval"]+" / "+p["status"]+" / "+str(p["source"] or "UNAVAILABLE"),(230,230,230))
        return encode_jpeg(bytes(b.pixels),640,360),{"w":640,"h":360},"legacy-summary"
    mobile=layout=="mobile"; panels=snapshot["intervals"];cols=1 if mobile else 3
    w=900 if mobile else 1680; margin=20;top=100
    panel_h=365 if mobile else 435
    rows=(len(panels)+cols-1)//cols
    h=top+rows*(panel_h+12)+138
    pcw=(w-2*margin-(cols-1)*12)//cols
    im=Image.new("RGB",(w,h),"#090b10");d=ImageDraw.Draw(im);fonts={}
    fg="#e8eef5"; muted="#9baabd";green="#44d8a4";red="#ff6377";orange="#ff9345"
    def text(x,y,value,size=17,color=fg,anchor=None):
        if size not in fonts:fonts[size]=ImageFont.load_default(size=size)
        d.text((x,y),str(value),font=fonts[size],fill=color,anchor=anchor)
    def line(a,b,c,e,col="#293441",width=1):d.line((a,b,c,e),fill=col,width=width)
    d.rectangle((0,0,w,78),fill="#131720")
    text(20,12,"vLaptop  /  "+snapshot["asset"]+" MARKET WORKSTATION",26)
    text(20,47,"Read only  /  "+snapshot["account"]+"  /  cutoff "+snapshot["cutoff"],15,muted)
    text(w-20,52,"Snapshot "+snapshot["snapshot_sha256"][:12],14,orange,"ra")
    text(w-20,15,"HOST FRAME "+str(snapshot["sequence"]),17,green,"ra")
    labels={"1h":"DIRECTION","15m":"SETUP","5m":"ENTRY","1m":"INSPECTION","4h":"CONTEXT"}
    for i,p in enumerate(panels):
        x=margin+(i%cols)*(pcw+12);y=top+(i//cols)*(panel_h+12);r=x+pcw
        d.rounded_rectangle((x,y,r,y+panel_h),10,fill="#111720",outline="#2b3647")
        text(x+12,y+12,p["interval"]+" / "+labels[p["interval"]],20)
        text(r-12,y+15,("ARCHIVE / " if p.get("observation_mode")=="archive" else "")+p["status"].upper(),13,green if p["status"]=="fresh" else orange,"ra")
        source=p.get("source") or "Unavailable"
        text(x+12,y+40,str(source)+" / "+str(p.get("closed_through") or "No closed bars"),13,muted)
        bars=p["candles"]
        if not bars:
            text(x+20,y+100,"No verified closed candles",18,orange)
            text(x+20,y+129,"No signal inferred",15,muted);continue
        text(x+12,y+62,format_num(bars[-1]["close"]),28)
        left=x+12;right=r-76;pt=y+108;bottom=y+panel_h-72;vb=y+panel_h-23
        lo=min(b["low"] for b in bars);hi=max(b["high"] for b in bars);span=hi-lo or max(hi*.001,1e-10)
        lo-=span*.05;hi+=span*.05;span=hi-lo
        yp=lambda v:bottom-(v-lo)/span*(bottom-pt)
        pitch=(right-left)/len(bars);xp=lambda j:left+(j+.5)*pitch
        for n in range(4):
            v=lo+span*n/3;yy=yp(v);line(left,yy,right,yy);text(r-8,yy,format_num(v),12,muted,"rm")
        maxv=max(b["volume"] for b in bars) or 1
        for j,b in enumerate(bars):
            xx=xp(j);col=green if b["close"]>=b["open"] else red
            line(xx,yp(b["high"]),xx,yp(b["low"]),col)
            a,c=sorted((yp(b["open"]),yp(b["close"])))
            d.rectangle((round(xx-pitch*.3),round(a),round(xx+pitch*.3),max(round(a)+1,round(c))),fill=col)
            if b["volume"]>0:d.rectangle((round(xx-pitch*.3),round(vb-32*b["volume"]/maxv),round(xx+pitch*.3),vb),fill="#277d65" if col==green else "#a13f50")
        for key,col in (("ema9","#ffca70"),("ema21","#739aff")):
            points=[(xp(j),yp(v)) for j,v in enumerate(p["indicators"][key]) if v is not None]
            if len(points)>1:d.line(points,fill=col,width=2)
        text(left,bottom+3,"VOLUME  /  EMA9 + EMA21",11,muted)
        text(right,vb+3,bars[-1]["t"][11:16],11,muted,"ra")
    by=top+rows*(panel_h+12)
    d.rounded_rectangle((margin,by,w-margin,h-20),8,fill="#131720",outline="#2b3647")
    book=snapshot["book"]
    text(margin+12,by+9,"PUBLIC DEPTH / "+book["status"].upper(),18,green if book["status"]=="fresh" else orange)
    if book["status"]=="fresh":
        bid=book["bids"][0];ask=book["asks"][0]
        text(margin+12,by+38,"Bid "+format_num(bid["price"])+" x "+format_num(bid["size"])+" / "+bid["venue"],15,green)
        text(margin+12,by+64,"Ask "+format_num(ask["price"])+" x "+format_num(ask["size"])+" / "+ask["venue"],15,red)
        text(w-margin-12,by+94,str(book["observed_at"]),13,muted,"ra")
    else:text(margin+12,by+39,str(book.get("reason") or "Depth unavailable"),15,muted)
    text(margin+12,by+94,"No executable quote or trading authority",13,orange)
    out=io.BytesIO();im.save(out,format="JPEG",quality=90,subsampling=0,optimize=True)
    return out.getvalue(),{"w":w,"h":h},"pillow-composite"

def collect(contract,asset,extras,charts,books,seq,layout,allow_fallback):
    requested=int(time.time());ordered=list(CORE)+[x for x in EXTRAS if x in extras]
    with ThreadPoolExecutor(max_workers=6) as pool:
        pending={i:pool.submit(charts.observe,asset,i,allow_fallback=allow_fallback,cutoff=requested) for i in ordered}
        depth_future=pool.submit(books.observe,contract["catalog_market"])
        results={}
        for i,f in pending.items():
            try:results[i]=f.result()
            except Exception:results[i]=unavailable(asset)
        try:book=depth_future.result()
        except Exception:book=missing_book("Book source unavailable")
    # All intervals share the earliest conservative bound across the actual
    # observations/replays, then independently retain their source/time/status.
    cutoff=min([requested]+[timestamp(r["acquisition_cutoff"]) for r in results.values() if r.get("acquisition_cutoff")])
    now=int(time.time()); panels=[]
    if book.get("status")=="fresh" and (not book.get("observed_at") or now-timestamp(book["observed_at"])>45):
        book={**missing_book("Book observation stale at snapshot completion"),"status":"stale","source":book.get("source"),"observed_at":book.get("observed_at")}
    for i in ordered:
        o=restrict_snapshot(results[i],asset,i,cutoff,now)
        panels.append({"interval":i,"status":o["status"],"source":o["source"],"closed_through":o["closed_through"],
                       "provider_observed_at":o.get("provider_observed_at"),"acquisition_cutoff":o.get("acquisition_cutoff"),"source_acquisition_cutoff":o.get("source_acquisition_cutoff"),"observation_mode":o.get("observation_mode"),
                       "market_identity":o.get("market_identity"),"source_route":o.get("source_route"),"candles":o["candles"],
                       "indicators":indicators(o["candles"])})
    core={"account":contract["account"],"asset":asset,"seat":contract["seat"],"principal":contract["principal"],
          "sequence":seq,"cutoff":utc(cutoff),"captured_at":utc(now),"intervals":panels,
          "catalog_market":contract["catalog_market"],"catalog_revision":contract["catalog_revision"],
          "catalog_mode":contract["catalog_mode"],"quote":None,"book":book,"authority":"read_only","trade_authority":False}
    core["snapshot_sha256"]=hashlib.sha256(json.dumps(core,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    jpeg,dimensions,engine=render_composite(core,layout)
    return {"schema":SCHEMA,"ok":True,**core,"layout":layout,"render_engine":engine,
            "frame":dimensions,"mime":"image/jpeg","jpeg_b64":base64.b64encode(jpeg).decode(),
            "sha256":hashlib.sha256(jpeg).hexdigest()}
