"""Optional public-market observation extension for the original governed Fleet.
No credentials to a financial venue are accepted. No execution route is mounted.
The base Fleet authenticates the exact chart grant before calling this extension.
"""
import json,os,re,time
from .fleet import SAFE,err
from .charts import Charts, ACCOUNT, ASSET, INTERVALS, CONTRACT, frame, public_candles
from .coinbase_candles import CoinbaseSource
from .market_catalog import MarketCatalog,valid_id,digest as catalog_digest
from .market_depth import Books
from .multi_workstation import collect,EXTRAS
from .chart_workstation import LAYOUTS
from .market_budget import MarketBudget
from .market_catalog import public_page
from .market_depth import public_depth

class ChartWorkstation:
    def __init__(self, *, chart_source=None, chart_fallback_source=None, internal_coinbase_research=False,
                 catalog_source=None, book_source=None, market_budget=None):
        self.internal_coinbase_research=internal_coinbase_research is True
        fallback=None
        if self.internal_coinbase_research:
            fallback=chart_fallback_source if chart_fallback_source is not None else CoinbaseSource() if chart_source is None else None
        self.market_budget=market_budget if market_budget is not None else MarketBudget(
            int(os.environ.get("VLAPTOP_ARENA_REQUESTS_PER_MIN","48")),
            int(os.environ.get("VLAPTOP_ARENA_DEPTH_PER_MIN","12")))
        self.charts=Charts(self.market_budget.wrap("candles",public_candles if chart_source is None else chart_source),
                           fallback=fallback,fixture=chart_source is not None)
        self.catalog=MarketCatalog(self.market_budget.wrap("catalog",public_page if catalog_source is None else catalog_source),
                                   mode="remote" if catalog_source is None else "fixture")
        depth_source=public_depth if book_source is None and chart_source is None else book_source if book_source is not None else lambda asset: None
        self.books=Books(self.market_budget.wrap("depth",depth_source))
        self.fleet=None
    def attach(self,fleet):
        if self.fleet is not None:raise ValueError("chart module already bound to a Fleet")
        self.fleet=fleet
        with fleet.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS chart_contracts(
                   seat TEXT PRIMARY KEY REFERENCES seats(id), principal TEXT NOT NULL,
                   account TEXT UNIQUE NOT NULL, assets TEXT NOT NULL, sequence INTEGER NOT NULL DEFAULT 0,
                   internal_research INTEGER NOT NULL DEFAULT 0, catalog_read INTEGER NOT NULL DEFAULT 0)""")
            columns={r[1] for r in db.execute("PRAGMA table_info(chart_contracts)")}
            if "internal_research" not in columns:db.execute("ALTER TABLE chart_contracts ADD COLUMN internal_research INTEGER NOT NULL DEFAULT 0")
            if "catalog_read" not in columns:db.execute("ALTER TABLE chart_contracts ADD COLUMN catalog_read INTEGER NOT NULL DEFAULT 0")
    def admin(self,body):
        with self.fleet.db() as db:
            db.execute("BEGIN IMMEDIATE")
            seat,principal,account,assets=(body.get(k) for k in ("seat","principal","account","assets"))
            all_catalog=body.get("catalog_read",False)
            if type(all_catalog) is not bool:return err(400,"invalid catalog scope")
            if all_catalog and assets is None:assets=[]
            if not isinstance(seat,str) or not db.execute("SELECT 1 FROM seats WHERE id=?",(seat,)).fetchone():
                return err(404,"seat not found")
            if not isinstance(account,str) or not ACCOUNT.fullmatch(account) or not isinstance(principal,str) or not SAFE.fullmatch(principal):
                return err(400,"invalid account or principal")
            if not isinstance(assets,list) or (all_catalog and assets) or (not all_catalog and not 1<=len(assets)<=2048) or any(not valid_id(a) for a in assets) or len(set(assets))!=len(assets):
                return err(400,"invalid allowed assets")
            internal=body.get("internal_research",False)
            if type(internal) is not bool or (internal and not self.internal_coinbase_research):
                return err(403,"private internal research fallback not enabled")
            encoded=json.dumps(sorted(assets),separators=(",",":"))
            existing=db.execute("SELECT principal,account,assets,internal_research,catalog_read FROM chart_contracts WHERE seat=?",(seat,)).fetchone()
            if existing is not None and existing!=(principal,account,encoded,int(internal),int(all_catalog)):
                return err(409,"chart contract is immutable")
            if db.execute("SELECT 1 FROM chart_contracts WHERE account=? AND seat!=?",(account,seat)).fetchone():
                return err(409,"account already bound")
            try:
                grant=self.fleet.issue(db,seat,principal,"chart",body.get("ttl",3600),chart=True)
            except ValueError as exc:
                return err(400,str(exc))
            db.execute("INSERT OR IGNORE INTO chart_contracts(seat,principal,account,assets,internal_research,catalog_read) VALUES(?,?,?,?,?,?)",(seat,principal,account,encoded,int(internal),int(all_catalog)))
            self.fleet.audit(db,"chart-contract",seat,"ok")
            return 201,{"ok":True,**grant,"account":account,"assets":sorted(assets),"internal_research":internal,"catalog_read":all_catalog,"trade_authority":False}
    def read(self,method,path,body,grant,digest):
        ident,seat,principal,role,expires=grant
        with self.fleet.db() as db:
            row=db.execute("SELECT account,assets,internal_research,catalog_read FROM chart_contracts WHERE seat=? AND principal=?",(seat,principal)).fetchone()
            if row is None:
                return err(403,"chart contract unavailable")
            contract={"schema":CONTRACT,"ok":True,"account":row[0],"seat":seat,"principal":principal,"assets":json.loads(row[1]),"intervals":list(INTERVALS),"trade_authority":False,"market_origin":"paper-arena.senda-ai.trade","coinbase_internal_fallback":bool(row[2] and self.internal_coinbase_research),"catalog_read":bool(row[3]),"catalog_path":"/v2/chart/catalog","workstation_path":"/v2/chart/workstation"}
            if method=="GET" and path=="/v2/chart/contract":
                return 200,contract
            listing=method=="GET" and path=="/v2/chart/catalog"
            multi=method=="POST" and path=="/v2/chart/workstation"
            if not listing:
                if method!="POST" or path not in ("/v2/chart/frame","/v2/chart/workstation"):
                    return err(403,"chart grant is read only")
                allowed_keys={"account","asset","layout","catalog_revision"}|({"extras"} if multi else {"interval"})
                required={"account","asset"} if multi else {"account","asset","interval"}
                if set(body)-allowed_keys or not required<=set(body) or body.get("account")!=row[0]:
                    return err(403,"account binding mismatch")
                asset,interval=body.get("asset"),body.get("interval")
                extras=body.get("extras",[])
                if multi and (not isinstance(extras,list) or len(extras)>2 or any(not isinstance(x,str) or x not in EXTRAS for x in extras) or len(set(extras))!=len(extras)):
                    return err(400,"invalid optional timeframe")
                layout=body.get("layout","desktop")
                if not isinstance(layout,str) or layout not in LAYOUTS:
                    return err(400,"invalid display layout")
                if not valid_id(asset) or (not contract["catalog_read"] and asset not in contract["assets"]) or (not multi and (not isinstance(interval,str) or interval not in INTERVALS)):
                    return err(400,"market outside contract")
                revision=body.get("catalog_revision")
                if revision is not None and (not isinstance(revision,str) or not re.fullmatch(r"[a-f0-9]{64}",revision)):
                    return err(400,"invalid catalog revision")
        # Never hold Fleet lock over catalog/feed I/O or frame rendering.
        self.fleet.lock.release()
        try:
            snapshot=self.catalog.snapshot()
            if snapshot is not None:
                allowed=[r for r in snapshot["markets"] if contract["catalog_read"] or r["id"] in contract["assets"]]
                if listing:
                    result=(200,{**snapshot,"schema":"vlaptop.chart.catalog.v1","ok":True,"markets":allowed,
                                 "account":contract["account"],"seat":seat,"principal":principal,
                                 "scope":"all-current-public" if contract["catalog_read"] else "explicit-subset",
                                 "scope_count":len(allowed),"scope_sha256":catalog_digest(allowed),"trade_authority":False})
                else:
                    matches=[r for r in allowed if r["id"]==asset]
                    if snapshot["status"]!="fresh":result=(409,{"ok":False,"error":"catalog stale or unavailable","code":"catalog_unavailable","retry_after_seconds":snapshot.get("retry_after_seconds",60)})
                    elif revision is not None and revision!=snapshot["catalog_revision"]:result=(409,{"ok":False,"error":"catalog revision changed","code":"catalog_revision_changed"})
                    elif len(matches)!=1 or not matches[0]["chart_requestable"]:result=(404,{"ok":False,"error":"market not currently chart-requestable","code":"market_unavailable"})
                    else:
                        contract["catalog_market"]=matches[0]
                        contract["catalog_revision"]=snapshot["catalog_revision"]
                        contract["catalog_mode"]=snapshot["mode"]
                        contract["catalog_scope_total"]=len(allowed)
                        contract["assets"]=[asset]+[r["id"] for r in allowed if r["id"]!=asset and r["chart_requestable"]]
                        result=None
            else:result=None
            if not listing and result is None:
                # Reserve a frame sequence after catalog validation.
                with self.fleet.db() as db:
                    db.execute("UPDATE chart_contracts SET sequence=sequence+1 WHERE seat=?",(seat,))
                    seq=db.execute("SELECT sequence FROM chart_contracts WHERE seat=?",(seat,)).fetchone()[0]
                market=contract.get("catalog_market")
                allow_cb=contract["coinbase_internal_fallback"] and (market is None or (
                    market["kind"]=="crypto" and "coinbase" in market["venues"] and market["symbol"]==asset+"-USD"))
                result=(200,collect(contract,asset,extras,self.charts,self.books,seq,layout,allow_cb) if multi else frame(contract,asset,interval,seq,self.charts.observe(asset,interval,allow_fallback=allow_cb),layout))
        finally:
            self.fleet.lock.acquire()
        with self.fleet.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current=db.execute("SELECT expires FROM grants WHERE id=? AND digest=? AND revoked=0",(ident,digest)).fetchone()
            if not current or self.fleet.observe_grant_clock(db,ident,current[0],int(time.time()))[0]!="active":
                return err(401,"credential expired or revoked")
        return result
