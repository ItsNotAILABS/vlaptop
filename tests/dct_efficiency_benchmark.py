"""Compare exact parent source; local virtual framebuffer only, no network."""
import argparse,hashlib,importlib.util,json,random,statistics,time,tracemalloc
from pathlib import Path
from vlaptop import jpeg
from vlaptop.board import Board

PARENT_SHA="b910dd951625b2c9e338b8d220af61ea1fda7f1ede78ea5e38791aa2d646f05e"
def load_parent(path):
    assert hashlib.sha256(path.read_bytes()).hexdigest()==PARENT_SHA
    spec=importlib.util.spec_from_file_location("parent_jpeg",path)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def run(module,frames,w,h,quality=75):
    encoder=module.FrameJpegEncoder()
    times=[]; outputs=[]
    for frame in frames:
        start=time.process_time_ns()
        outputs.append(encoder.encode(frame,w,h,quality=quality))
        times.append((time.process_time_ns()-start)/1e6)
    return times,outputs

def measure_peak(module,frame,w,h):
    tracemalloc.start()
    encoder=module.FrameJpegEncoder()
    output=encoder.encode(frame,w,h)
    current,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
    return {"retained_python_bytes":current,"peak_python_bytes":peak,"output_bytes":len(output)}

def benchmark(parent):
    w,h=320,184
    rng=random.Random(19301)
    # Use actual Board.paint output through existing raw canvas.
    cases={"high-entropy":[rng.randbytes(w*h*3) for _ in range(5)]}
    # Use exact cached Board captures, swapping only encoder implementation.
    def board_capture(b,encoder,mode):
        b._frame_encoder=encoder
        samples=[];durations=[]
        for i in range(10):
            if mode=="pointer":
                b.pointer=(20+i*21,20+i*11)
            else:
                r=random.Random(67+i)
                b.field="".join(r.choice("ABCDEF0123456789 ") for _ in range(180))
                b.console="".join(r.choice("ABCDEF0123456789 ") for _ in range(700))
            t=time.process_time_ns();samples.append(b.capture(b.bounds(),max_w=320));durations.append((time.process_time_ns()-t)/1e6)
        return durations,samples
    def summarize(t): return {"total_cpu_ms":round(sum(t),3),"median_ms":round(statistics.median(t),3),"worst_ms":round(max(t),3)}
    results={}
    def paired(name,count,runner):
        before=[];after=[]
        for r in range(3):
            if r%2:
                at,ao=runner(jpeg);bt,bo=runner(parent)
            else:
                bt,bo=runner(parent);at,ao=runner(jpeg)
            assert bo==ao
            before.extend(bt);after.extend(at)
        results[name]={"parent":summarize(before),"candidate":summarize(after),
            "ratio":round(sum(before)/sum(after),3),"frames":count*3,"byte_identical":True}
    for mode,frames in cases.items():
        paired(mode,len(frames),lambda m:run(m,frames,w,h))
    for mode in ["pointer","workspace"]:
        paired(mode,10,lambda m:board_capture(Board(w,h),m.FrameJpegEncoder(),mode))
    edges=0
    for w0,h0 in [(1,1),(8,8),(9,13),(31,17),(65,63)]:
        frame=rng.randbytes(w0*h0*3)
        for q in (1,25,50,75,100):
            assert parent.encode_jpeg(frame,w0,h0,quality=q)==jpeg.encode_jpeg(frame,w0,h0,quality=q)
            edges+=1
    mem={name:measure_peak(m,cases["high-entropy"][0],w,h) for name,m in [("parent",parent),("candidate",jpeg)]}
    return {"parent_sha256":PARENT_SHA,"cases":results,"edge_quality_cases":edges,"tracemalloc_single_high_entropy_frame":mem}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--parent-file",required=True,type=Path);a=p.parse_args();print(json.dumps(benchmark(load_parent(a.parent_file)),indent=2))
