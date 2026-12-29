import concurrent.futures
import contextlib
import json
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from vlaptop import HostError, NetworkError, Screen, ScreenError
from vlaptop.fleet import Fleet
from vlaptop.governed import GovernedKernel, server

OP, OBS, ADMIN = "o" * 40, "r" * 40, "a" * 40
MEMORY = "/v1/vcomp/memory"


@contextlib.contextmanager
def http(kernel):
    service = server(kernel, 0)
    thread = threading.Thread(target=service.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{service.server_port}"
    finally:
        service.shutdown()
        service.server_close()
        thread.join()


def test_http_receipt_recovery_after_restart(tmp_path):
    dbpath = tmp_path / "seat.db"
    with http(GovernedKernel(dbpath, "seat", OP, OBS)) as host:
        pc = Screen(host, token=OP)
        # Client deliberately keeps only the operation ID, then loses its session.
        first = pc.type("once", click_first=False, operation_id="write-1")
        note = pc.remember("durable note", operation_id="note-1")
    with http(GovernedKernel(dbpath, "seat", OP, OBS)) as host:
        pc = Screen(host, token=OP)
        # New client instance and new server instance, same persisted seat.
        assert pc.operation("write-1")["response"] == first
        assert pc.type("once", click_first=False, operation_id="write-1") == first
        assert pc.sense()["field"] == "once"
        assert pc.remember("durable note", operation_id="note-1") == note
        assert [x["text"] for x in pc.recall()["notes"]] == ["durable note"]
        with pytest.raises(HostError) as conflict:
            pc.type("changed", click_first=False, operation_id="write-1")
        assert conflict.value.status == 409
        assert pc.sense()["field"] == "once"
        for token, status in ((OBS, 403), ("bad", 401)):
            with pytest.raises(HostError) as error:
                Screen(host, token=token).operation("write-1")
            assert error.value.status == status
    with sqlite3.connect(dbpath) as con:
        rows = [json.loads(r[0]) for r in con.execute("SELECT body FROM receipts")]
        assert sum(r.get("operation_id") == "write-1" for r in rows) == 1
        assert sum(r.get("operation_id") == "note-1" for r in rows) == 1
        assert con.execute("SELECT count(*) FROM operations").fetchone() == (2,)


def test_keyed_concurrent_http_retries_apply_once(tmp_path):
    with http(GovernedKernel(tmp_path / "seat.db", "seat", OP, OBS)) as host:
        def attempt(_):
            return Screen(host, token=OP).remember("race", operation_id="same-operation")
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(attempt, range(6)))
        assert all(r == results[0] for r in results)
        assert Screen(host, token=OBS).recall()["notes"] == [{"text": "race", "kind": "note", "tags": []}]


def test_actual_child_process_crash_preserves_ambiguity(tmp_path):
    dbpath = tmp_path / "seat.db"
    countfile = tmp_path / "fixture-command-count.txt"
    # Simulates an unconfirmed command via a local test double, not a real Docker
    # execution. The actual HTTP server process is killed before receipt commit.
    script = """
import os, sys
from pathlib import Path
from vlaptop.governed import GovernedKernel, server
class RunnerFixture:
    def run(self, command, timeout):
        with Path(sys.argv[2]).open("a") as f:
            f.write("fixture invoked\\n")
        return {"ok": True, "out": "fixture result"}
k=GovernedKernel(sys.argv[1], "seat", "o"*40, "r"*40)
k.board.runner=RunnerFixture()
invoke=k._invoke
def crash_after_action(*args, **kwargs):
    result=invoke(*args, **kwargs)
    if args[1]=="/v1/vcomp/shell":
        os._exit(77)
    return result
k._invoke=crash_after_action
s=server(k,0)
print(s.server_port,flush=True)
s.serve_forever()
"""
    proc = subprocess.Popen([sys.executable, "-u", "-c", script, str(dbpath), str(countfile)],
                            cwd=Path(__file__).resolve().parents[1],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        port = proc.stdout.readline().strip()
        assert port.isdigit(), proc.stderr.read()
        pc = Screen("http://127.0.0.1:"+port, token=OP)
        with pytest.raises(NetworkError):
            pc.shell("fixture only", timeout=2, operation_id="crash-1")
        assert proc.wait(timeout=5) == 77
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        proc.stdout.close()
        proc.stderr.close()
    assert countfile.read_text().splitlines() == ["fixture invoked"]

    # Fresh process's adapter is only the unavailable real runner. It must not
    # try the request; replace it with an assertive sentinel if this regresses.
    restarted = GovernedKernel(dbpath, "seat", OP, OBS)
    class MustNotRun:
        def run(self, *_args, **_kw):
            pytest.fail("uncertain operation re-executed")
    restarted.board.runner = MustNotRun()
    with http(restarted) as host:
        pc = Screen(host, token=OP)
        recovered = pc.operation("crash-1")
        assert recovered["operation"]["state"] == "uncertain"
        assert recovered["response"] is None
        with pytest.raises(HostError) as retry:
            pc.shell("fixture only", timeout=2, operation_id="crash-1")
        assert retry.value.status == 409
        assert retry.value.body["operation"]["state"] == "uncertain"
    assert countfile.read_text().splitlines() == ["fixture invoked"]


def test_note_state_and_receipt_atomic_on_failure(tmp_path, monkeypatch):
    dbpath = tmp_path / "seat.db"
    kernel = GovernedKernel(dbpath, "seat", OP, OBS)
    def fail_save(*_args, **_kwargs):
        raise sqlite3.OperationalError("fixture commit failure")
    with monkeypatch.context() as m:
        m.setattr(kernel.board, "persist", fail_save)
        code, result = kernel.dispatch("POST", MEMORY, {"text": "not committed", "operation_id": "fault-1"}, OP)
        assert code == 503 and result["operation"]["state"] == "uncertain"
    restarted = GovernedKernel(dbpath, "seat", OP, OBS)
    with http(restarted) as host:
        pc = Screen(host, token=OP)
        assert pc.recall()["notes"] == []
        assert pc.operation("fault-1")["operation"]["state"] == "uncertain"
        with pytest.raises(HostError) as refused:
            pc.durable_action(MEMORY, "fault-1", text="not committed")
        assert refused.value.status == 409

    with monkeypatch.context() as m:
        m.setattr(restarted.board, "persist", fail_save)
        code, _ = restarted.dispatch("POST", "/v1/screen/type",
                            {"text": "not persisted", "click_first": False, "operation_id": "fault-2"}, OP)
        assert code == 503 and restarted.board.field == ""


def test_http_fleet_scope_rotation_and_revocation(tmp_path):
    f = Fleet(tmp_path, ADMIN)
    def seat(name):
        return f.dispatch("POST", "/v2/admin/seats", {"name": name}, ADMIN)[1]["seat"]
    a, b = seat("a"), seat("b")
    def grant(s, principal, role="operator"):
        return f.dispatch("POST", "/v2/admin/grants",
            {"seat": s, "principal": principal, "role": role}, ADMIN)[1]
    alice, bob, other, observer = grant(a,"alice"),grant(a,"bob"),grant(b,"alice"),grant(a,"alice","observer")
    # Rotation to another grant for the same authorized principal can recover.
    rotated = grant(a,"alice")
    with http(f) as host:
        x = Screen(host, token=alice["token"])
        original = x.remember("alice note", operation_id="handoff")
        reader = Screen(host, token=rotated["token"])
        assert reader.operation("handoff")["response"]["receipt"] == original["receipt"]
        assert reader.remember("alice note", operation_id="handoff")["receipt"] == original["receipt"]
        for grant_data, code in ((bob,404),(other,404),(observer,403)):
            with pytest.raises(HostError) as refusal:
                Screen(host, token=grant_data["token"]).operation("handoff")
            assert refusal.value.status == code
        assert "/v1/vcomp/shell" not in x.kernel()["durable_operations"]["paths"]
        with pytest.raises(ScreenError):
            x.shell("never", operation_id="must-not-send")
        f.dispatch("POST", "/v2/admin/revoke", {"grant_id":alice["grant_id"]}, ADMIN)
        with pytest.raises(HostError) as expired:
            x.operation("handoff")
        assert expired.value.status == 401
    with http(Fleet(tmp_path, ADMIN)) as host:
        assert Screen(host, token=rotated["token"]).operation("handoff")["response"]["receipt"] == original["receipt"]


def test_legacy_capability_gate_and_capacity(tmp_path, monkeypatch):
    class Legacy(Screen):
        def __init__(self):
            super().__init__()
            self.calls = []
        def _req(self, method, path, body=None):
            self.calls.append((method,path,body))
            return {"ok":True}
    legacy = Legacy()
    with pytest.raises(ScreenError):
        legacy.type("cannot safely retry", operation_id="key")
    assert legacy.calls == [("GET","/v1/screen/kernel",None)]
    import vlaptop.governed as g
    monkeypatch.setattr(g,"MAX_OPERATIONS",1)
    monkeypatch.setattr(g,"MAX_ARCHIVE_ROWS",0)
    with http(GovernedKernel(tmp_path / "seat.db","seat",OP,OBS)) as host:
        pc=Screen(host,token=OP)
        committed=pc.remember("first",operation_id="one")
        with pytest.raises(HostError) as quota:
            pc.remember("second",operation_id="two")
        assert quota.value.status==507
        # Existing record remains recoverable after capacity is reached.
        assert pc.remember("first",operation_id="one")==committed
        assert len(pc.recall()["notes"])==1


def test_shell_response_is_json_without_cycle(tmp_path):
    with http(GovernedKernel(tmp_path / "seat.db", "seat", OP, OBS)) as host:
        pc=Screen(host,token=OP)
        # No container image configured: refusal is a real backend result, not execution.
        result=pc.shell("echo disabled",operation_id="blocked")
        assert result["ok"] is False
        assert result["execution"]["error"]=="container execution unavailable"
        assert pc.operation("blocked")["response"]==result

def test_recent_receipts_metadata_scoped_across_fresh_clients(tmp_path):
    f = Fleet(tmp_path, ADMIN)
    def seat(name):
        return f.dispatch("POST", "/v2/admin/seats", {"name": name}, ADMIN)[1]["seat"]
    def grant(s, p, role="operator"):
        return f.dispatch("POST", "/v2/admin/grants", {"seat": s, "principal":p, "role":role}, ADMIN)[1]["token"]
    a,b=seat("receipts-a"),seat("receipts-b")
    alice=grant(a,"alice")
    rotated=grant(a,"alice")
    bob=grant(a,"bob")
    other=grant(b,"alice")
    obs=grant(a,"alice","observer")
    endpoint="/v1/vcomp/operation?recent=1"
    with http(f) as host:
        owner=Screen(host,token=alice)
        owner.remember("private payload",operation_id="discovery-1")
        fresh=Screen(host,token=rotated)
        listing=fresh._req("GET",endpoint)
        assert listing["unresolved_id"] is None
        assert [r["id"] for r in listing["recent"]]==["discovery-1"]
        assert "private payload" not in json.dumps(listing)
        assert fresh.operation("discovery-1")["response"]["receipt"]["operation_id"]=="discovery-1"
        for t in (bob,other):
            assert Screen(host,token=t)._req("GET",endpoint)["recent"]==[]
        with pytest.raises(HostError) as denied:
            Screen(host, token=obs)._req("GET",endpoint)
        assert denied.value.status==403
    with http(Fleet(tmp_path, ADMIN)) as host:
        assert Screen(host,token=rotated)._req("GET",endpoint)["recent"][0]["id"]=="discovery-1"

def test_recent_metadata_keeps_older_unresolved_visible(tmp_path):
    k=GovernedKernel(tmp_path/"seat.db","seat",OP,OBS)
    with sqlite3.connect(k.board.path) as db:
        db.execute("INSERT INTO operations(scope,id,request_sha256,started_ns) VALUES(?,?,?,?)",
                   ("role:operator","uncertain-old","fixture-hash",1))
        db.executemany("INSERT INTO operations(scope,id,request_sha256,started_ns,finished_ns,status,response) VALUES(?,?,?,?,?,?,?)",
                       [("role:operator",f"committed-{i}","fixture",i+2,i+3,200,'{"ok":true}') for i in range(22)])
    with http(k) as host:
        r=Screen(host,token=OP)._req("GET","/v1/vcomp/operation?recent=1")
        assert r["unresolved_id"]=="uncertain-old"
        assert len(r["recent"])==20
        assert all(x["id"]!="uncertain-old" for x in r["recent"])
        assert all("response" not in x and "request_sha256" not in x for x in r["recent"])
