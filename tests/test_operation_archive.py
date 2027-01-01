"""Real SQLite archive continuity, scoped recovery and rollback resistance."""
import json
import sqlite3
import time
import pytest
from vlaptop import HostError, Screen
from vlaptop.fleet import Fleet
from vlaptop.governed import GovernedKernel, digest
import vlaptop.governed as governed
from test_operations import ADMIN, OP, OBS, MEMORY, http


def test_virtual_archive_exact_replay_scope_and_restart(tmp_path,monkeypatch):
    monkeypatch.setattr(governed,"MAX_OPERATIONS",2)
    f=Fleet(tmp_path,ADMIN)
    def seat(name):return f.dispatch("POST","/v2/admin/seats",{"name":name},ADMIN)[1]["seat"]
    a,b=seat("seat-a"),seat("seat-b")
    def grant(seat,principal,role="operator"):
        return f.dispatch("POST","/v2/admin/grants",{"seat":seat,"principal":principal,"role":role},ADMIN)[1]["token"]
    alice,bob,other,observer,rotated=grant(a,"alice"),grant(a,"bob"),grant(b,"alice"),grant(a,"alice","observer"),grant(a,"alice")
    with http(f) as url:
        x=Screen(url,token=alice);original=x.remember("one private note",operation_id="old")
        y=Screen(url,token=bob);y.remember("bob first",operation_id="old")
        for n in range(5):x.remember("note "+str(n),operation_id="new-"+str(n))
        path=tmp_path/(a+".sqlite3")
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT count(*) FROM operations").fetchone()[0]==2
            assert db.execute("SELECT count(*) FROM operations_archive").fetchone()[0]==5
            raw=db.execute("SELECT response_blob FROM operations_archive WHERE scope='fleet:alice' AND id='old'").fetchone()[0]
            assert b"one private note" not in raw # compressed; not a claim of encryption
            count,nbytes=db.execute("SELECT count,compressed_bytes FROM operation_archive_usage").fetchone()
            assert count==5 and nbytes==db.execute("SELECT sum(length(response_blob)) FROM operations_archive").fetchone()[0]
            # Exact old writer SQL cannot reserve any operation without a
            # writer permit, including an already archived operation.
            with pytest.raises(sqlite3.IntegrityError,match="seat writer permit required"):
                db.execute("INSERT INTO operations(scope,id,request_sha256,started_ns) VALUES(?,?,?,?)",("fleet:alice","old","legacy",time.time_ns()))
        # The independent archive guard also blocks a current writer from
        # accidentally reinserting an archived ID.
        with f.seats[a].board.write_transaction() as db:
            with pytest.raises(sqlite3.IntegrityError,match="archived operation id already recorded"):
                db.execute("INSERT INTO operations(scope,id,request_sha256,started_ns) VALUES(?,?,?,?)",("fleet:alice","old","legacy",time.time_ns()))
        assert x.operation("old")["response"]=={k:v for k,v in original.items() if k not in ("seat","principal")}
        assert x.remember("one private note",operation_id="old")==original
        assert len(x.recall()["notes"])==7
        with pytest.raises(HostError) as wrong:x.remember("changed",operation_id="old")
        assert wrong.value.status==409
        assert Screen(url,token=bob).operation("old")["response"]!=original
        for token,status in [(other,404),(observer,403)]:
            with pytest.raises(HostError) as denied:Screen(url,token=token).operation("old")
            assert denied.value.status==status
        recent=x._req("GET","/v1/vcomp/operation?recent=1")
        assert [r["id"] for r in recent["recent"]]==["new-4","new-3","new-2","new-1","new-0","old"]
        assert "private note" not in json.dumps(recent)
    with http(Fleet(tmp_path,ADMIN)) as url:
        x=Screen(url,token=rotated)
        assert x.operation("old")["response"]=={k:v for k,v in original.items() if k not in ("seat","principal")}
        assert x.remember("one private note",operation_id="old")==original
        x.remember("after restart",operation_id="restart")
        assert len(x.recall()["notes"])==8


def test_archive_exhaustion_and_uncertain_are_not_evicted(tmp_path,monkeypatch):
    monkeypatch.setattr(governed,"MAX_OPERATIONS",1)
    monkeypatch.setattr(governed,"MAX_ARCHIVE_ROWS",1)
    k=GovernedKernel(tmp_path/"a.db","a",OP,OBS)
    def action(key,text):return k.dispatch("POST",MEMORY,{"text":text,"operation_id":key},OP)
    first=action("first","one")[1];assert action("second","two")[0]==200
    status,result=action("third","three");assert status==507
    assert result["admission"]=={"schema":"vlaptop.operation-admission.v1","operation_id":"third","path":MEMORY,"state":"not_started","reason":"storage"}
    assert k.dispatch("GET","/v1/vcomp/operation?id=third",{},OP)[0]==404
    assert action("first","one")[1]==first
    assert len(k.dispatch("GET",MEMORY,{},OP)[1]["notes"])==2
    u=GovernedKernel(tmp_path/"u.db","u",OP,OBS)
    with u.board.write_transaction() as db:
        db.execute("INSERT INTO operations(scope,id,request_sha256,started_ns) VALUES(?,?,?,?)",("role:operator","unresolved",digest({"method":"POST","path":MEMORY,"body":{"text":"unknown"}}),1))
    assert u.dispatch("POST",MEMORY,{"text":"later","operation_id":"later"},OP)[0]==507
    assert u.dispatch("GET","/v1/vcomp/operation?id=unresolved",{},OP)[1]["operation"]["state"]=="uncertain"
    with sqlite3.connect(u.board.path) as db:assert db.execute("SELECT count(*) FROM operations_archive").fetchone()[0]==0


def test_archive_transaction_failure_and_integrity_hold(tmp_path,monkeypatch):
    monkeypatch.setattr(governed,"MAX_OPERATIONS",1)
    k=GovernedKernel(tmp_path/"seat.db","seat",OP,OBS)
    def action(ident,text):return k.dispatch("POST",MEMORY,{"text":text,"operation_id":ident},OP)
    first=action("first","one")[1]
    with sqlite3.connect(k.board.path) as db:
        db.execute("CREATE TRIGGER fixture_abort_move BEFORE DELETE ON operations BEGIN SELECT RAISE(ABORT,'fixture archive move failed'); END")
    assert action("second","two")[0]==503
    with sqlite3.connect(k.board.path) as db:
        assert db.execute("SELECT count(*) FROM operations_archive").fetchone()[0]==0
        assert db.execute("SELECT count,compressed_bytes FROM operation_archive_usage").fetchone()==(0,0)
        db.execute("DROP TRIGGER fixture_abort_move")
    assert action("first","one")[1]==first
    assert action("second","two")[0]==200
    with sqlite3.connect(k.board.path) as db:
        with pytest.raises(sqlite3.IntegrityError):db.execute("DELETE FROM operations_archive WHERE id='first'")
        # Fixture intentionally damages compressed bytes after disabling the
        # immutability guard; no replay or stale cached response may escape.
        db.execute("DROP TRIGGER operation_archive_immutable_update")
        db.execute("UPDATE operations_archive SET response_blob=X'00' WHERE id='first'")
    assert k.dispatch("GET","/v1/vcomp/operation?id=first",{},OP)[0]==503
    assert action("first","one")[0]==503
    assert len(k.dispatch("GET",MEMORY,{},OP)[1]["notes"])==2
