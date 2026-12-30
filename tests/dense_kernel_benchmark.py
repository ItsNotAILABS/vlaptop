"""Exact local parent comparison, no devices or external calls."""
import argparse, hashlib, importlib.util, json, random, statistics, time, tracemalloc, sys
from pathlib import Path
from vlaptop import jpeg
from vlaptop.board import Board

PARENT_SHA="b0fd7b652c640e041df852dae727533c58c975863d3f7ba1f632db4eee2f3f9f"
PARENT_COMMIT="c257e33843929562fec4d05dca1b6f1bc0732da0"

def load(path):
    assert hashlib.sha256(path.read_bytes()).hexdigest()==PARENT_SHA
    spec=importlib.util.spec_from_file_location("previous_jpeg",path)
    m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

def sample(module,mode,frames,quality):
    w,h=320,184
    b=Board(w,h);b._frame_encoder=module.FrameJpegEncoder()
    times=[];out=[]
    for i,data in enumerate(frames):
        if mode=="pointer":b.pointer=(10+i*19%300,20+i*13%160)
        if mode=="workspace":
            rng=random.Random(198+i)
            b.field="".join(rng.choice("ABCDEF0123456789 ") for _ in range(180))
            b.console="".join(rng.choice("ABCDEF0123456789 ") for _ in range(800))
            b.focus="Field" if i%2 else "Console"
        start=time.process_time_ns()
        out.append(b._frame_encoder.encode(data,w,h,quality=quality) if mode=="dense" else b.capture(b.bounds(),max_w=w))
        times.append((time.process_time_ns()-start)/1e6)
    return times,out

def summary(t):
    return {"total_cpu_ms":round(sum(t),3),"median_ms":round(statistics.median(t),3),"worst_ms":round(max(t),3)}

def run(parent):
    r=random.Random(9138)
    dense=[r.randbytes(320*184*3) for _ in range(5)]
    cases={}
    for label,mode,frames,q in [
        ("dense-q75","dense",dense,75),("dense-q100","dense",dense,100),
        ("sparse-pointer","pointer",[None]*12,75),
        ("workspace-content","workspace",[None]*12,75),
        ("unchanged","unchanged",[None]*12,75)]:
        before=[];after=[]
        for i in range(3):
            if i%2:
                at,ao=sample(jpeg,mode,frames,q);bt,bo=sample(parent,mode,frames,q)
            else:
                bt,bo=sample(parent,mode,frames,q);at,ao=sample(jpeg,mode,frames,q)
            assert bo==ao,label
            before+=bt;after+=at
        cases[label]={"frames":len(before),"parent":summary(before),"candidate":summary(after),"ratio":round(sum(before)/sum(after),3),"exact_bytes":True}
    e=jpeg.FrameJpegEncoder();ref=parent.FrameJpegEncoder()
    checks=0
    for w,h in [(1,1),(7,9),(8,8),(9,13),(31,17),(65,63)]:
        f=r.randbytes(w*h*3)
        for q in (1,25,50,75,100):
            assert e.encode(f,w,h,quality=q)==ref.encode(f,w,h,quality=q)==parent.encode_jpeg(f,w,h,quality=q)
            checks+=1
    memory={}
    for q in (75,100):
        data=dense[0]
        for label,m in (("parent",parent),("candidate",jpeg)):
            tracemalloc.start();enc=m.FrameJpegEncoder();out=enc.encode(data,320,184,quality=q)
            retained,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
            memory[f"{label}-q{q}"]={"retained_python_bytes":retained,"peak_python_bytes":peak,
                "cache_payload_bytes":sum(map(len,enc._tiles.values())),"tiles":len(enc._tiles),"jpeg_bytes":len(out)}
    prefix_bytes=sys.getsizeof(jpeg._AC_PREFIX)+sum(sys.getsizeof(d)+sum(sys.getsizeof(x)+sys.getsizeof(k)+sum(sys.getsizeof(i) for i in x) for k,x in d.items()) for d in jpeg._AC_PREFIX)
    return {"new_static_codebook_upper_bytes":prefix_bytes,"parent_commit":PARENT_COMMIT,"parent_sha256":PARENT_SHA,"resolution":[320,184],"cases":cases,"edge_quality_cases":checks,"memory":memory}

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--parent-file",required=True,type=Path)
    print(json.dumps(run(load(p.parse_args().parent_file)),indent=2))
