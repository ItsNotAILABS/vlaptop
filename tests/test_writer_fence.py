"""Actual SQLite writer, archive, admission and grant lifecycle regressions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace
import sqlite3
import threading
import time
import pytest
from vlaptop.fleet import Fleet
from vlaptop.governed import GovernedKernel
import vlaptop.fleet as fleet_module
import vlaptop.governed as governed
from test_operations import ADMIN, OP, OBS, MEMORY
from fleet_rate_fixture import set_rate

TYPE="/v1/screen/type"
SENSE="/v1/vcomp/sense"
OPERATION="/v1/vcomp/operation?id="


def write(k,ident,text):
    return k.dispatch("POST",TYPE,{"operation_id":ident,"text":text,"click_first":False},OP)


def field(k):return k.dispatch("POST",SENSE,{},OP)[1]["field"]


def test_superseded_writer_never_overwrites_committed_screen(tmp_path,monkeypatch):
    monkeypatch.setattr(governed,"MAX_OPERATIONS",2)
    path=tmp_path/"seat.db";a=GovernedKernel(path,"seat",OP,OBS)
    first=write(a,"first","alpha");assert first[0]==200
    b=GovernedKernel(path,"seat",OP,OBS);assert field(b)=="alpha"
    status,denied=write(a,"stale","must not appear")
    assert status==409 and denied["code"]=="seat_writer_superseded"
    assert denied["admission"]=={"schema":"vlaptop.operation-admission.v1","operation_id":"stale","path":TYPE,"state":"not_started","reason":"writer"}
    assert a.dispatch("POST",SENSE,{},OP)[0]==409
    # Stale host can still answer exact durable receipt reads, never stale pixels.
    assert a.dispatch("GET",OPERATION+"first",{},OP)[1]["response"]==first[1]
    assert b.dispatch("GET",OPERATION+"stale",{},OP)[0]==404
    assert write(b,"second","beta")[0]==200 and write(b,"third","gamma")[0]==200
    assert field(b)=="alphabetagamma"
    assert b.dispatch("GET",OPERATION+"first",{},OP)[1]["response"]==first[1]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM seat_write_permit").fetchone()==(0,)
        assert db.execute("SELECT generation FROM seat_writer").fetchone()==(2,)
        assert db.execute("SELECT count(*) FROM operations_archive").fetchone()==(1,)
        # Pre-generation writer cannot insert a fresh durable intent or note.
        with pytest.raises(sqlite3.IntegrityError,match="seat writer permit required"):
            db.execute("INSERT INTO operations(scope,id,request_sha256,started_ns) VALUES(?,?,?,?)",("role:operator","old-binary","sha",1))
        with pytest.raises(sqlite3.IntegrityError,match="seat writer permit required"):
            db.execute("INSERT INTO notes(body) VALUES(?)",('{}',))
    c=GovernedKernel(path,"seat",OP,OBS);assert field(c)=="alphabetagamma"
    assert write(c,"forth","delta")[0]==200 and field(c)=="alphabetagammadelta"


def test_takeover_between_reservation_and_effect_preserves_uncertain_id(tmp_path,monkeypatch):
    path=tmp_path/"seat.db";a=GovernedKernel(path,"seat",OP,OBS)
    original=a.board.write_transaction;claimed=threading.Event();release=threading.Event();calls=0
    @contextmanager
    def pause_after_intent():
        nonlocal calls
        calls+=1;phase=calls
        with original() as db:yield db
        if phase==1:
            claimed.set();assert release.wait(10)
    monkeypatch.setattr(a.board,"write_transaction",pause_after_intent)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending=pool.submit(write,a,"interrupted","lost")
        try:
            assert claimed.wait(5)
            b=GovernedKernel(path,"seat",OP,OBS)
            assert write(b,"current","safe")[0]==200
        finally:release.set()
        result=pending.result(timeout=10)
    assert result[0]==503 and result[1]["operation"]["state"]=="uncertain"
    assert write(a,"stale-after-reserve","bad")[1]["code"]=="seat_writer_superseded"
    assert field(b)=="safe"
    assert b.dispatch("GET",OPERATION+"interrupted",{},OP)[1]["operation"]["state"]=="uncertain"
    assert write(b,"interrupted","lost")[0]==409
    assert field(b)=="safe"


def test_startup_waits_for_inflight_effect_then_reads_committed_state(tmp_path,monkeypatch):
    path=tmp_path/"seat.db";a=GovernedKernel(path,"seat",OP,OBS)
    entered=threading.Event();release=threading.Event();original=a._invoke
    def slow(*args,**kwargs):
        entered.set();assert release.wait(10);return original(*args,**kwargs)
    monkeypatch.setattr(a,"_invoke",slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        active=pool.submit(write,a,"before_handoff","alpha")
        try:
            assert entered.wait(5)
            takeover=pool.submit(GovernedKernel,path,"seat",OP,OBS)
            time.sleep(.15);assert not takeover.done()
        finally:release.set()
        assert active.result(timeout=10)[0]==200
        b=takeover.result(timeout=10)
    assert field(b)=="alpha" and write(b,"after_handoff","beta")[0]==200
    assert field(b)=="alphabeta"
    assert write(a,"old","bad")[0]==409


def _fleet_grant(f, *, ttl=3600):
    seat=f.dispatch("POST","/v2/admin/seats",{"name":"writer-fixture"},ADMIN)[1]["seat"]
    grant=f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"owner","role":"operator","ttl":ttl},ADMIN)[1]
    return seat,grant


def test_revocation_acknowledges_after_admitted_cross_process_action(tmp_path,monkeypatch):
    a=Fleet(tmp_path,ADMIN);b=Fleet(tmp_path,ADMIN);seat,grant=_fleet_grant(a);token=grant["token"]
    assert a.dispatch("POST",SENSE,{},token)[0]==200
    entered=threading.Event();release=threading.Event();original=a.seats[seat].dispatch_role
    def paused(*args,**kwargs):entered.set();assert release.wait(10);return original(*args,**kwargs)
    monkeypatch.setattr(a.seats[seat],"dispatch_role",paused)
    with ThreadPoolExecutor(max_workers=2) as pool:
        operation=pool.submit(a.dispatch,"POST",MEMORY,{"text":"admitted","operation_id":"first"},token)
        try:
            assert entered.wait(5)
            revoke=pool.submit(b.dispatch,"POST","/v2/admin/revoke",{"grant_id":grant["grant_id"]},ADMIN)
            time.sleep(.15);assert not revoke.done(),"revoke acknowledged before already admitted dispatch completed"
        finally:release.set()
        assert operation.result(timeout=10)[0]==200
        assert revoke.result(timeout=10)[0]==200
    denied=a.dispatch("POST",MEMORY,{"text":"post revoke","operation_id":"after"},token)
    assert denied[0]==401 and denied[1]["admission"]["state"]=="not_started"
    with sqlite3.connect(tmp_path/(seat+".sqlite3")) as db:
        assert db.execute("SELECT count(*) FROM notes").fetchone()==(1,)
        assert db.execute("SELECT count(*) FROM operations WHERE id='after'").fetchone()==(0,)


def test_expiry_after_reservation_is_committed_no_effect_refusal(tmp_path,monkeypatch):
    wall=[int(time.time())];monkeypatch.setattr(fleet_module,"time",SimpleNamespace(time=lambda:wall[0]))
    f=Fleet(tmp_path,ADMIN);seat,grant=_fleet_grant(f,ttl=2);token=grant["token"]
    assert f.dispatch("POST",SENSE,{},token)[0]==200
    board=f.seats[seat].board;original=board.write_transaction;calls=0
    @contextmanager
    def advance_after_reservation():
        nonlocal calls
        calls+=1;phase=calls
        with original() as db:yield db
        if phase==1:wall[0]+=3
    monkeypatch.setattr(board,"write_transaction",advance_after_reservation)
    status,result=f.dispatch("POST",MEMORY,{"text":"should not write","operation_id":"expiry"},token)
    assert status==401 and result["code"]=="credential_expired_before_effect"
    assert result["operation"]["state"]=="committed" and not result["ok"] and "admission" not in result
    rotated=f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"owner","role":"operator"},ADMIN)[1]["token"]
    recovered=f.dispatch("GET",OPERATION+"expiry",{},rotated)[1]["response"]
    assert recovered["receipt"]==result["receipt"] and recovered["code"]=="credential_expired_before_effect"
    assert len(f.dispatch("GET",MEMORY,{},rotated)[1]["notes"])==0


def test_quota_survives_restart_concurrent_hosts_and_clock_rollback(tmp_path,monkeypatch):
    wall=[int(time.time())//60*60+1];monkeypatch.setattr(fleet_module,"time",SimpleNamespace(time=lambda:wall[0]))
    a=Fleet(tmp_path,ADMIN);seat,grant=_fleet_grant(a);token=grant["token"]
    set_rate(a,grant["grant_id"],wall[0]//60,118)
    hosts=[Fleet(tmp_path,ADMIN) for _ in range(6)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        codes=list(pool.map(lambda h:h.dispatch("GET","/v2/session",{},token)[0],hosts))
    assert codes.count(200)==2 and codes.count(429)==4
    f=Fleet(tmp_path,ADMIN);assert f.dispatch("GET","/v2/session",{},token)[0]==429
    wall[0]-=60;assert f.dispatch("GET","/v2/session",{},token)[0]==429
    wall[0]+=120;assert f.dispatch("GET","/v2/session",{},token)[0]==200
    with f.db() as db:assert db.execute("SELECT minute,count FROM grant_rate WHERE grant_id=?",(grant["grant_id"],)).fetchone()==(wall[0]//60,1)


def test_archive_byte_capacity_refuses_without_deleting_any_receipt(tmp_path,monkeypatch):
    monkeypatch.setattr(governed,"MAX_OPERATIONS",1)
    monkeypatch.setattr(governed,"MAX_ARCHIVE_BYTES",1)
    k=GovernedKernel(tmp_path/"seat.db","seat",OP,OBS)
    first=write(k,"first","one")[1]
    status,result=write(k,"second","two");assert status==507 and result["admission"]["reason"]=="storage"
    assert k.dispatch("GET",OPERATION+"first",{},OP)[1]["response"]==first
    assert field(k)=="one"
    with sqlite3.connect(k.board.path) as db:
        assert db.execute("SELECT count,compressed_bytes FROM operation_archive_usage").fetchone()==(0,0)
        assert db.execute("SELECT count(*) FROM seat_write_permit").fetchone()==(0,)

def test_concurrent_admin_issuance_preserves_grant_cap(tmp_path,monkeypatch):
    monkeypatch.setattr(fleet_module,"MAX_GRANTS",1)
    a=Fleet(tmp_path,ADMIN);b=Fleet(tmp_path,ADMIN);seat=a.dispatch("POST","/v2/admin/seats",{"name":"admin-race"},ADMIN)[1]["seat"]
    def issue(f):return f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":"owner","role":"operator"},ADMIN)[0]
    with ThreadPoolExecutor(max_workers=2) as pool:codes=list(pool.map(issue,[a,b]))
    assert codes.count(201)==1 and codes.count(400)==1
    with a.db() as db:assert db.execute("SELECT count(*) FROM grants WHERE revoked=0 AND seat=?",(seat,)).fetchone()==(1,)


def test_observed_expiration_never_revives_after_same_minute_clock_rollback(tmp_path,monkeypatch):
    wall=[int(time.time())//60*60+1];monkeypatch.setattr(fleet_module,"time",SimpleNamespace(time=lambda:wall[0]))
    f=Fleet(tmp_path,ADMIN);seat,grant=_fleet_grant(f,ttl=2);token=grant["token"]
    assert f.dispatch("GET","/v2/session",{},token)[0]==200
    wall[0]+=3;assert f.dispatch("GET","/v2/session",{},token)[0]==401
    wall[0]-=2;reopened=Fleet(tmp_path,ADMIN)
    assert reopened.dispatch("GET","/v2/session",{},token)[0]==401
    denied=reopened.dispatch("POST",MEMORY,{"text":"cannot revive","operation_id":"revived"},token)
    assert denied[0]==401 and denied[1]["admission"]["state"]=="not_started"
    with reopened.db() as db:assert db.execute("SELECT expired FROM grant_clock WHERE grant_id=?",(grant["grant_id"],)).fetchone()==(1,)
