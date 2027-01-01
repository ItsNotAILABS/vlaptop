"""Offline actual default-capacity and exact predecessor compatibility run.

Set VLAPTOP_PREDECESSOR_ROOT to an independently verified 53ffaa8 checkout.
No external host, native desktop, or credential is used.
"""
import os,subprocess,sys,sqlite3,time,json
from pathlib import Path
from tempfile import TemporaryDirectory
from vlaptop.governed import GovernedKernel,MAX_OPERATIONS
import vlaptop.governed as governed
OP,OBS="o"*40,"r"*40
PATH="/v1/vcomp/memory"

def action(k,i,text):return k.dispatch("POST",PATH,{"operation_id":i,"text":text},OP)

with TemporaryDirectory() as directory:
    root=Path(directory);k=GovernedKernel(root/"default.sqlite3","default",OP,OBS);started=time.monotonic()
    first=action(k,"first","first exact receipt")[1]
    count=MAX_OPERATIONS+4
    for i in range(1,count):assert action(k,f"op-{i}","fixture note")[0]==200
    with sqlite3.connect(k.board.path) as db:
        assert db.execute("SELECT count(*) FROM operations").fetchone()==(MAX_OPERATIONS,)
        assert db.execute("SELECT count(*) FROM operations_archive").fetchone()==(4,)
        assert db.execute("SELECT count(*) FROM notes").fetchone()==(count,)
    restarted=GovernedKernel(root/"default.sqlite3","default",OP,OBS)
    assert action(restarted,"first","first exact receipt")[1]==first
    print(f"default limit: {count} committed virtual operations ({MAX_OPERATIONS} active, 4 archived); original exact replay after reopen; {time.monotonic()-started:.2f}s")
    previous=Path(os.environ["VLAPTOP_PREDECESSOR_ROOT"]).resolve()
    assert subprocess.check_output(["git","-C",str(previous),"rev-parse","HEAD"],text=True).strip()=="53ffaa8380313ea44cf31ee61c00ae294f41908f"
    governed.MAX_OPERATIONS=2
    k=GovernedKernel(root/"rollback.sqlite3","rollback",OP,OBS)
    first=action(k,"first","one")[1];assert action(k,"second","two")[0]==200;assert action(k,"third","three")[0]==200
    old_code="""import sys,json
from vlaptop.governed import GovernedKernel
k=GovernedKernel(sys.argv[1], 'rollback', 'o'*40, 'r'*40)
status,result=k.dispatch('POST','/v1/vcomp/memory',{'operation_id':'first','text':'one'},'o'*40)
assert status==503, (status,result)
import sqlite3
with sqlite3.connect(sys.argv[1]) as db:assert db.execute('SELECT count(*) FROM notes').fetchone()==(3,)
print('exact predecessor denied archived operation reservation without repeating action')
"""
    env={**os.environ,"PYTHONPATH":str(previous)}
    subprocess.run([sys.executable,"-c",old_code,str(root/"rollback.sqlite3")],cwd=previous,env=env,check=True)
    new=GovernedKernel(root/"rollback.sqlite3","rollback",OP,OBS)
    assert action(new,"first","one")[1]==first
    assert len(new.dispatch("GET",PATH,{},OP)[1]["notes"])==3
    assert action(new,"fourth","four")[0]==200
    print("actual old -> new readback intact, new virtual operations continue")
