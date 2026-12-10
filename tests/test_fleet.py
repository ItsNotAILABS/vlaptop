import sqlite3
import concurrent.futures
from vlaptop.fleet import Fleet

ADMIN="a"*40

def provision(f,name):
    status,seat=f.dispatch("POST","/v2/admin/seats",{"name":name},ADMIN)
    assert status==201
    return seat["seat"]

def grant(f,s,role="operator",principal="user"):
    status,g=f.dispatch("POST","/v2/admin/grants",{"seat":s,"role":role,"principal":principal},ADMIN)
    assert status==201
    return g

def test_tenant_boundary_recovery_revocation(tmp_path):
    f=Fleet(tmp_path,ADMIN)
    a,b=provision(f,"a"),provision(f,"b")
    aa,bb,agent=grant(f,a),grant(f,b),grant(f,a,"observer","agent")
    call=lambda g,m,p,body={}: f.dispatch(m,p,body,g["token"])
    assert call(aa,"POST","/v1/vcomp/memory",{"text":"private-a"})[1]["ok"]
    assert call(bb,"GET","/v1/vcomp/memory")[1]["notes"]==[]
    assert call(agent,"GET","/v1/vcomp/memory")[1]["notes"][0]["text"]=="private-a"
    assert call(agent,"POST","/v1/screen/type",{"text":"deny"})[0]==403
    assert call(aa,"POST","/v1/vcomp/shell",{"command":"echo deny"})[0]==403
    assert call(aa,"POST","/v1/screen/type",{"text":"deny","submit":True})[0]==403
    assert call(aa,"GET","/v2/admin/seats")[0]==403
    assert call(aa,"GET","/v2/session")[1]["seat"]==a
    assert call(bb,"GET","/v2/session")[1]["seat"]==b
    f=Fleet(tmp_path,ADMIN)
    assert call(aa,"GET","/v1/vcomp/memory")[1]["notes"][0]["text"]=="private-a"
    assert f.dispatch("POST","/v2/admin/revoke",{"grant_id":agent["grant_id"]},ADMIN)[0]==200
    assert call(agent,"GET","/v2/session")[0]==401
    with sqlite3.connect(f.db_path) as db:
        assert db.execute("SELECT count(*) FROM grants WHERE digest=?",(aa["token"],)).fetchone()[0]==0
        db.execute("UPDATE grants SET expires=0 WHERE id=?",(aa["grant_id"],))
    assert call(aa,"GET","/v2/session")[0]==401

def test_concurrent_seats(tmp_path):
    f=Fleet(tmp_path,ADMIN)
    grants=[grant(f,provision(f,"seat"+str(i))) for i in range(8)]
    def work(g):
        for _ in range(5):
            assert f.dispatch("POST","/v1/vcomp/memory",{"text":g["seat"]},g["token"])[1]["ok"]
        notes=f.dispatch("GET","/v1/vcomp/memory",{},g["token"])[1]["notes"]
        assert len(notes)==5 and all(n["text"]==g["seat"] for n in notes)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(work,grants))
