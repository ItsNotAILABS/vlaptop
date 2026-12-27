"""Professional chart framebuffer for the same immutable read-only market snapshot."""
from __future__ import annotations
import io
import math

DESKTOP=(1280,720)
MOBILE=(720,960)
LAYOUTS={"desktop":DESKTOP,"mobile":MOBILE}

def indicators(rows):
    values=[r["close"] for r in rows]
    def ema(period):
        out=[None]*len(values)
        if len(values)<period:return out
        value=sum(values[:period])/period
        out[period-1]=value
        alpha=2/(period+1)
        for i in range(period,len(values)):
            value += alpha*(values[i]-value)
            out[i]=value
        return out
    rsi=[None]*len(values); period=14
    if len(values)>period:
        changes=[b-a for a,b in zip(values,values[1:])]
        gains=[max(x,0) for x in changes];losses=[max(-x,0) for x in changes]
        gain=sum(gains[:period])/period;loss=sum(losses[:period])/period
        def score(g,l):return 50.0 if g==0 and l==0 else 100.0 if l==0 else 100-100/(1+g/l)
        rsi[period]=score(gain,loss)
        for i in range(period,len(changes)):
            gain=(gain*(period-1)+gains[i])/period
            loss=(loss*(period-1)+losses[i])/period
            rsi[i+1]=score(gain,loss)
    return {"ema9":ema(9),"ema21":ema(21),"rsi14":rsi,
            "method":"EMA seeded by SMA; RSI Wilder 14; closed candles only"}

def format_num(x):
    if x is None:return "-"
    if x==0:return "0"
    if abs(x)<.00001:return f"{x:.5g}"
    if abs(x)<1:return f"{x:.7f}".rstrip("0").rstrip(".")
    return f"{x:,.2f}"

def render_workstation(snapshot, layout):
    # Optional Pillow extra; legacy RGB renderer is kept as explicit fallback.
    from PIL import Image,ImageDraw,ImageFont
    w,h=LAYOUTS[layout]; mobile=layout=="mobile"
    im=Image.new("RGB",(w,h),"#090b10"); d=ImageDraw.Draw(im)
    fonts={}
    def text(x,y,value,size=17,color="#dbe1eb",anchor=None):
        font=fonts.setdefault(size,ImageFont.load_default(size=size))
        d.text((x,y),str(value),font=font,fill=color,anchor=anchor)
    def line(x1,y1,x2,y2,color="#252b36",width=1):d.line((x1,y1,x2,y2),fill=color,width=width)
    def box(x,y,x2,y2,fill,stroke=None,r=8):d.rounded_rectangle((x,y,x2,y2),r,fill=fill,outline=stroke,width=1)
    orange="#ff9345"; green="#44d8a4"; red="#ff6377"; muted="#97a3b5"; small="#838da0"; ink="#f2f5fa"
    rows=snapshot["candles"]; ind=snapshot["indicators"]; latest=rows[-1] if rows else None
    status=snapshot["status"]; statecolor=green if status=="fresh" else orange
    d.rectangle((0,0,w,63),fill="#131720")
    text(20,12,"vLaptop",26,ink);text(20,38,"PAPER ARENA  /  MARKET WORKSTATION",12,orange)
    text(w-20,13,status.upper()+"  /  READ ONLY",17,statecolor,"ra")
    text(w-20,37,snapshot["account"],13,muted,"ra")
    content_x=20 if mobile else 218
    right=w-24
    if not mobile:
        d.rectangle((0,64,194,h),fill="#10141c");line(194,64,194,h)
        text(20,83,"WATCHLIST",15,muted)
        for i,a in enumerate(snapshot["assets"][:12]):
            yy=115+i*36
            if a==snapshot["asset"]:box(12,yy-5,181,yy+27,"#2e2119","#8e4d29")
            text(24,yy,a,19,orange if a==snapshot["asset"] else ink)
            if a==snapshot["asset"]:text(173,yy+2,"ACTIVE",10,orange,"ra")
        if len(snapshot["assets"])>12:text(24,557,f"+{len(snapshot['assets'])-12} more",14,muted)
        text(20,h-66,"Scope: public market",13,muted)
        text(20,h-43,"No execution authority",13,orange)
    yy=83
    text(content_x,yy,snapshot["asset"]+"  /  "+snapshot["interval"],28,ink)
    text(right,yy+7,"Frame "+str(snapshot["sequence"]),14,muted,"ra")
    yy+=45
    if latest:
        text(content_x,yy,format_num(latest["close"]),44,ink)
        change=(latest["close"]/rows[0]["open"]-1)*100
        text(content_x+(270 if mobile else 320),yy+17,f"{change:+.2f}% window",18,green if change>=0 else red)
    else:text(content_x,yy,"Market unavailable",36,orange)
    yy+=59
    source=str(snapshot.get("source") or "Unavailable")
    route=snapshot.get("source_route",{}).get("selected")
    source_line=("Coinbase Exchange "+str(snapshot.get("market_identity",{}).get("product_id") or "")+" / internal research fallback"
                 if route=="coinbase_internal_research" else "Paper Arena public candles  /  "+source)
    if snapshot.get("source_route",{}).get("fallback_status")=="rejected_discrepancy":
        source_line+=" / fallback rejected"
    if status=="unavailable":
        reason=snapshot.get("source_route",{}).get("primary_error")
        if reason:source_line+=" / "+reason.replace("_"," ")
    text(content_x,yy,source_line,17,orange if route=="coinbase_internal_research" else muted)
    yy+=27
    text(content_x,yy,"Closed through "+str(snapshot.get("closed_through") or "-").replace("T"," "),15,muted)
    yy+=29
    if latest:
        labels=[("O",latest["open"]),("H",latest["high"]),("L",latest["low"]),("C",latest["close"])]
        slot=(right-content_x)//4
        for i,(key,value) in enumerate(labels):text(content_x+i*slot,yy,key+" "+format_num(value),16,ink)
    yy+=33
    plot_top=yy
    plot_bottom=h-(249 if mobile else 213)
    volume_top=plot_bottom+18; volume_bottom=h-(156 if mobile else 137)
    rsi_top=volume_bottom+18; rsi_bottom=h-65
    plot_right=right-93; plot_width=plot_right-content_x
    for top,bottom in [(plot_top,plot_bottom),(volume_top,volume_bottom),(rsi_top,rsi_bottom)]:
        box(content_x,top,right,bottom,"#10141b","#242b36",5)
    if not rows:
        text(content_x+18,plot_top+30,"No verified closed candles",24,orange)
        text(content_x+18,plot_top+64,"No price or signal inferred.",18,muted)
    else:
        lo=min(r["low"] for r in rows);hi=max(r["high"] for r in rows);span=hi-lo or max(abs(hi)*.001,1e-9)
        lo-=span*.05; hi+=span*.05; span=hi-lo
        yprice=lambda value:plot_bottom-10-(value-lo)/span*(plot_bottom-plot_top-20)
        pitch=plot_width/len(rows); xprice=lambda i:content_x+(i+.5)*pitch
        for i in range(5):
            v=lo+span*i/4; y=yprice(v);line(content_x,y,plot_right,y)
            text(right-7,y,format_num(v),14,muted,"rm")
        for i,r in enumerate(rows):
            xx=xprice(i);color=green if r["close"]>=r["open"] else red
            line(xx,yprice(r["high"]),xx,yprice(r["low"]),color,1)
            a,b=sorted((yprice(r["open"]),yprice(r["close"])))
            d.rectangle((round(xx-pitch*.31),round(a),round(xx+pitch*.31),max(round(a)+2,round(b))),fill=color)
        for key,col in [("ema9","#ffc56b"),("ema21","#739aff")]:
            points=[(xprice(i),yprice(v)) for i,v in enumerate(ind[key]) if v is not None]
            if len(points)>1:d.line(points,fill=col,width=2)
        text(content_x+10,plot_top+7,"EMA 9",13,"#ffc56b");text(content_x+82,plot_top+7,"EMA 21",13,"#739aff")
        vol_max=max(r["volume"] for r in rows) or 1
        for i,r in enumerate(rows):
            if r["volume"]<=0:continue
            xx=xprice(i);height=r["volume"]/vol_max*(volume_bottom-volume_top-18)
            col="#227e66" if r["close"]>=r["open"] else "#973746"
            d.rectangle((round(xx-pitch*.31),round(volume_bottom-height-3),round(xx+pitch*.31),volume_bottom-3),fill=col)
        text(content_x+8,volume_top+3,"VOLUME",12,muted)
        for v in (30,70):
            y=rsi_bottom-4-v/100*(rsi_bottom-rsi_top-8)
            line(content_x,y,plot_right,y,"#35424f");text(right-9,y,str(v),12,small,"rm")
        points=[(xprice(i),rsi_bottom-4-v/100*(rsi_bottom-rsi_top-8)) for i,v in enumerate(ind["rsi14"]) if v is not None]
        if len(points)>1:d.line(points,fill="#c6a2ff",width=2)
        text(content_x+8,rsi_top+3,"RSI 14 / "+format_num(ind["rsi14"][-1]),12,"#c6a2ff")
        text(content_x,rsi_bottom+7,rows[0]["t"][5:16].replace("T"," "),12,muted)
        text(plot_right,rsi_bottom+7,rows[-1]["t"][5:16].replace("T"," "),12,muted,"ra")
    line(content_x,h-32,right,h-32)
    text(content_x,h-25,"Public observation / not an executable quote",13,orange)
    text(right,h-25,snapshot["snapshot_sha256"][:10],12,muted,"ra")
    data=io.BytesIO();im.save(data,format="JPEG",quality=90,subsampling=0,optimize=True)
    return data.getvalue(),{"w":w,"h":h}
