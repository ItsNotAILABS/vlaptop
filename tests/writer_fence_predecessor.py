"""Actual rollback review against independently verified older vLaptop trees.

Set VLAPTOP_PREDECESSOR_ROOT (53ffaa8) and VLAPTOP_ARCHIVE_PREDECESSOR_ROOT
(d1e358d source tree 133a8a4...). No remote host or physical effects.
"""
import os,subprocess,sys,sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from vlaptop.governed import GovernedKernel
import vlaptop.governed as governed

OP,OBS="o"*40,"r"*40
PATH="/v1/vcomp/memory"

def mutate(k,ident,text):return k.dispatch("POST",PATH,{"operation_id":ident,"text":text},OP)

with TemporaryDirectory() as directory:
    governed.MAX_OPERATIONS=2
    path=Path(directory)/"seat.sqlite3";current=GovernedKernel(path,"seat",OP,OBS)
    original=mutate(current,"first","one")[1];assert mutate(current,"second","two")[0]==200;assert mutate(current,"third","three")[0]==200
    main=Path(os.environ["VLAPTOP_PREDECESSOR_ROOT"]).resolve()
    archive=Path(os.environ["VLAPTOP_ARCHIVE_PREDECESSOR_ROOT"]).resolve()
    assert subprocess.check_output(["git","-C",str(main),"rev-parse","HEAD"],text=True).strip()=="53ffaa8380313ea44cf31ee61c00ae294f41908f"
    assert subprocess.check_output(["git","-C",str(archive),"write-tree"],text=True).strip()=="133a8a4c86b098464e20d14b231d738196acd751"
    assert subprocess.run(["git","-C",str(archive),"diff","--quiet"],check=False).returncode==0
    old_code="""import sys,sqlite3
from vlaptop.governed import GovernedKernel
k=GovernedKernel(sys.argv[1],'seat','o'*40,'r'*40)
for ident,text in [('first','one'),('old-fresh','must not write')]:
 status,result=k.dispatch('POST','/v1/vcomp/memory',{'operation_id':ident,'text':text},'o'*40)
 if ident=='first' and status==200:
  assert result['receipt']['id']==sys.argv[2] and result['operation']['id']=='first' and result['operation']['state']=='committed'
 else:assert status==503,(status,result)
# Legacy unkeyed note must also be refused by the SQL write guard.
try:
 status,_=k.dispatch('POST','/v1/vcomp/memory',{'text':'old unkeyed'},'o'*40)
 assert status>=400,status
except sqlite3.IntegrityError:pass
with sqlite3.connect(sys.argv[1]) as db:
 assert db.execute('SELECT count(*) FROM notes').fetchone()==(3,)
 assert db.execute('SELECT count(*) FROM operations WHERE id=?',('old-fresh',)).fetchone()==(0,)
 assert db.execute('SELECT count(*) FROM seat_write_permit').fetchone()==(0,)
print('older executable never repeats archived operation, refuses new durable reservation and unkeyed note; no state mutation')
"""
    for previous in (main,archive):
        env={**os.environ,"PYTHONPATH":str(previous)}
        subprocess.run([sys.executable,"-c",old_code,str(path),original["receipt"]["id"]],cwd=previous,env=env,check=True)
    reopened=GovernedKernel(path,"seat",OP,OBS)
    assert mutate(reopened,"first","one")[1]==original
    assert mutate(reopened,"fourth","four")[0]==200
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM notes").fetchone()==(4,)
        assert db.execute("SELECT count(*) FROM seat_write_permit").fetchone()==(0,)
    print("current host reopened both predecessor rollbacks, recovered exact archived receipt and continued")
