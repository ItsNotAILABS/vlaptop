import sqlite3
from vlaptop.fleet import Fleet

def test_quota_survives_restart(tmp_path):
    admin="a"*40
    f=Fleet(tmp_path,admin)
    _,s=f.dispatch("POST","/v2/admin/seats",{"name":"private"},admin)
    _,g=f.dispatch("POST","/v2/admin/grants",{"seat":s["seat"],"principal":"agent","role":"observer"},admin)
    token=g["token"]
    for i in range(120):
        assert f.dispatch("GET","/v2/session",{},token)[0]==200
    f=Fleet(tmp_path,admin)
    assert f.dispatch("GET","/v2/session",{},token)[0]==429

def test_memory_cap_and_audit(tmp_path):
    admin="a"*40
    f=Fleet(tmp_path,admin)
    _,s=f.dispatch("POST","/v2/admin/seats",{"name":"private"},admin)
    _,g=f.dispatch("POST","/v2/admin/grants",{"seat":s["seat"],"principal":"human","role":"operator"},admin)
    token=g["token"]
    assert f.dispatch("POST","/v1/vcomp/memory",{"text":"private"},token)[0]==200
    with sqlite3.connect(tmp_path/(s["seat"]+".sqlite3")) as db:
        db.executemany("INSERT INTO notes(body) VALUES(?)",[('{"text":"note"}',)]*1999)
    assert f.dispatch("POST","/v1/vcomp/memory",{"text":"overflow"},token)[0]==429
    with sqlite3.connect(f.db_path) as db:
        assert db.execute("SELECT count(*) FROM audit WHERE action='request:POST:/v1/vcomp/memory' AND subject=?",(g["grant_id"],)).fetchone()[0]==1
