"""Opt-in virtual input tickets are exact, single-use and backward compatible."""
import base64,hashlib
from vlaptop.fleet import Fleet
from vlaptop.governed import GovernedKernel,FRAME_GUARD_SCHEMA,MAX_FRAME_GUARDS
from test_fleet import ADMIN,provision,grant

def test_guard_refusal_and_exact_receipt(tmp_path):
    f=Fleet(tmp_path,ADMIN);seat=provision(f,"same-seat")
    a,b=grant(f,seat,"operator","alice"),grant(f,seat,"operator","bob")
    observer=grant(f,seat,"observer","watch");other=grant(f,provision(f,"other"))
    def call(g,path,body):return f.dispatch("POST",path,body,g["token"])
    def see(g=a):return call(g,"/v1/screen/see",{"which":"machine","guarded_input":True})[1]
    assert f.dispatch("GET","/v2/session",{},a["token"])[1]["frame_guard"]==FRAME_GUARD_SCHEMA
    assert "frame_guard" not in f.dispatch("GET","/v2/session",{},observer["token"])[1]
    assert call(observer,"/v1/screen/see",{"guarded_input":True})[0] in (400,403)
    x=see();guard=x["frame_guard"];assert guard["seat"]==seat and x["workspace"]["focus"]=="Field"
    assert guard["image_sha256"]==hashlib.sha256(base64.b64decode(x["jpeg_b64"])).hexdigest()
    # Legacy operator remains unchanged and creates a stale frame for A.
    assert call(b,"/v2/seat/control",{"action":"focus","target":"Console","operation_id":"legacy-focus"})[0]==200
    attempted={"text":"WRONG TARGET","click_first":False,"submit":False,"operation_id":"stale","frame_guard":guard["id"]}
    status,refusal=call(a,"/v1/screen/type",attempted)
    assert status==409 and refusal["code"]=="frame_guard_stale" and refusal["not_started"] is True
    assert refusal["operation"]["state"]=="committed" and refusal["receipt"]["status"]==409
    state=call(a,"/v1/vcomp/sense",{})[1]
    assert "WRONG TARGET" not in state["console"] and "WRONG TARGET" not in state["field"]
    assert call(a,"/v1/screen/type",attempted)==(status,refusal)
    recovered=f.dispatch("GET","/v1/vcomp/operation?id=stale",{},a["token"])[1]
    assert recovered["operation"]["state"]=="committed" and recovered["response"]["code"]=="frame_guard_stale"
    fresh=see()["frame_guard"]["id"]
    assert call(a,"/v1/screen/type",{**attempted,"frame_guard":fresh})[0]==409  # id bound to original payload
    assert call(a,"/v2/seat/control",{"action":"focus","target":"Field","operation_id":"fresh-focus","frame_guard":fresh})[0]==200
    fresh=see()["frame_guard"]["id"]
    text={"text":"SAFE","click_first":False,"submit":False,"operation_id":"safe","frame_guard":fresh}
    done=call(a,"/v1/screen/type",text);assert done[0]==200 and call(a,"/v1/screen/type",text)==done
    assert call(a,"/v1/vcomp/sense",{})[1]["field"]=="SAFE"
    assert call(a,"/v1/screen/type",{**text,"operation_id":"reused"})[0]==409
    # Exact same principal but different grant cannot spend a frame ticket.
    same=grant(f,seat,"operator","alice");guard=see()["frame_guard"]["id"]
    assert call(same,"/v2/seat/control",{"action":"focus","target":"Console","operation_id":"wrong-grant","frame_guard":guard})[0]==409
    assert call(other,"/v1/screen/touch",{"nx":.5,"ny":.5,"operation_id":"other-seat","frame_guard":guard})[0]==409
    assert call(observer,"/v1/screen/touch",{"nx":.5,"ny":.5,"operation_id":"observer","frame_guard":guard})[0]==403
    # Wrong grant/seat attempts did not consume owner's ticket.
    assert call(a,"/v2/seat/control",{"action":"focus","target":"Field","operation_id":"owner","frame_guard":guard})[0]==200
    # ABA and expiry; receipt lookup/replay is still safe after restart.
    guard=see()["frame_guard"]["id"]
    call(b,"/v2/seat/control",{"action":"focus","target":"Console","operation_id":"aba1"})
    call(b,"/v2/seat/control",{"action":"focus","target":"Field","operation_id":"aba2"})
    assert call(a,"/v2/seat/control",{"action":"key","key":"Backspace","operation_id":"aba-stale","frame_guard":guard})[0]==409
    clock=[1000];f.seats[seat]._frame_clock=lambda:clock[0]
    guard=see()["frame_guard"]["id"];clock[0]+=30
    assert call(a,"/v1/screen/touch",{"nx":.5,"ny":.5,"operation_id":"expired","frame_guard":guard})[0]==409
    guard=see()["frame_guard"]["id"]
    f=Fleet(tmp_path,ADMIN)
    assert call(a,"/v1/screen/type",text)==done
    assert call(a,"/v2/seat/control",{"action":"key","key":"Backspace","operation_id":"restart-stale","frame_guard":guard})[0]==409
    assert call(a,"/v1/vcomp/sense",{})[1]["field"]=="SAFE"

def test_guard_bounds_and_original_routes(tmp_path):
    h=GovernedKernel(tmp_path/"seat.sqlite","fixture","o"*40,"r"*40)
    def call(path,body):return h.dispatch("POST",path,body,"o"*40)
    assert call("/v1/screen/see",{"guarded_input":True,"region":{"nx":0,"ny":0,"nw":.5,"nh":.5}})[0]==400
    assert call("/v1/screen/see",{"guarded_input":True,"which":"desktop"})[0]==400
    assert call("/v1/screen/touch",{"nx":.3,"ny":.3,"frame_guard":"fake"})[0]==400
    assert call("/v1/screen/type",{"text":"x","submit":True,"operation_id":"bad","frame_guard":"fake"})[0]==400
    assert call("/v1/vcomp/memory",{"text":"x","operation_id":"bad","frame_guard":"fake"})[0]==400
    # Existing unguarded full-screen and direct touch remain intact.
    raw=call("/v1/screen/see",{"which":"machine"})[1];assert "frame_guard" not in raw
    assert call("/v1/screen/touch",{"nx":.3,"ny":.3})[0]==200
    with h.lock:
        guards=[h._issue_frame_guard("role:operator",raw)["id"] for _ in range(MAX_FRAME_GUARDS+2)]
        assert len(h._frame_guards)==MAX_FRAME_GUARDS and guards[0] not in h._frame_guards

def test_competing_current_frames_only_one_state_change(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    f=Fleet(tmp_path,ADMIN);seat=provision(f,"race-seat")
    a,b=grant(f,seat,"operator","a"),grant(f,seat,"operator","b")
    def see(g):
        return f.dispatch("POST","/v1/screen/see",{"guarded_input":True},g["token"])[1]["frame_guard"]["id"]
    ga,gb=see(a),see(b);gate=Barrier(2)
    def attempt(item):
        g,guard,i=item;gate.wait(5)
        return f.dispatch("POST","/v1/screen/type",{"text":i,"click_first":False,"operation_id":"race-"+i,"frame_guard":guard},g["token"])
    with ThreadPoolExecutor(2) as pool:r=list(pool.map(attempt,[(a,ga,"A"),(b,gb,"B")]))
    assert sorted(x[0] for x in r)==[200,409]
    refused=next(x[1] for x in r if x[0]==409)
    assert refused["code"]=="frame_guard_stale" and refused["not_started"]
    assert f.dispatch("POST","/v1/vcomp/sense",{},a["token"])[1]["field"] in ("A","B")
