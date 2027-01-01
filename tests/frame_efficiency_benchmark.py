"""Local exact-output benchmark against parent JPEG source; no network/devices."""
import argparse, hashlib, importlib.util, json, random, statistics, time
from pathlib import Path
from vlaptop.board import Board
from vlaptop.jpeg import FrameJpegEncoder, encode_jpeg

BASELINE_SHA256 = "500638413c5194cfbe09b3a41d82c508f86f2c3d23d316338d7a7ab6070b769a"
BASELINE_BOARD_SHA256 = "8e33c36d1ca9dc39bafbe7953029c239115e2cb226813e48f33a2327ebdd69cf"

def load_baseline(path,expected,name):
    if hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
        raise ValueError("baseline must be exact 26e35b74 source")
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

def sample(fn,frames):
    timings=[]; outputs=[]
    for frame in frames:
        start=time.process_time_ns();outputs.append(fn(frame));timings.append((time.process_time_ns()-start)/1e6)
    return timings,outputs

def summary(timing):
    return {"frames":len(timing),"median_ms":round(statistics.median(timing),3),
            "total_cpu_ms":round(sum(timing),3),"worst_ms":round(max(timing),3)}

def benchmark(baseline,baseline_board,count):
    baseline_board.encode_jpeg=baseline.encode_jpeg
    width,height=320,184
    b=Board(width,height);box=b.bounds()
    rng=random.Random(924631)
    results={}
    # Actual virtual Board transitions; sparse pointer motion and high-change
    # editor/console text, focus and cursor. Same state sequence per encoder.
    def board_state(i,mode,board):
        if mode=="sparse-pointer":board.pointer=(10+i*19%300, 20+i*13%160)
        elif mode=="workspace-content":
            local=random.Random(i+710)
            board.field="".join(local.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ") for _ in range(180))
            board.console="".join(local.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ") for _ in range(800))
            board.focus="Field" if i%2 else "Console"
            board.pointer=(20+i*21%285,15+i*11%166)
        # Same actual paint/crop/fit path as Board.capture for reference.
    for mode in ("identical-board","sparse-pointer","workspace-content"):
        old=baseline_board.Board(width,height);new=Board(width,height)
        def reference(i):
            board_state(i,mode,old);return old.capture(box,max_w=320)
        def candidate(i):
            board_state(i,mode,new);return new.capture(box,max_w=320)
        bt,be=sample(reference,range(count));ct,ce=sample(candidate,range(count))
        assert be==ce,mode
        results[mode]={"baseline":summary(bt),"candidate":summary(ct),
            "speedup_total":round(sum(bt)/sum(ct),2),"all_jpeg_bytes_exact":True,
            "jpeg_bytes_total":sum(map(len,be))}
    # Full high-change stress: independent high-entropy framebuffer every frame.
    # This isolates encoder throughput, not UI or network latency.
    frames=[rng.randbytes(width*height*3) for _ in range(max(4,count//2))]
    encoder=FrameJpegEncoder()
    bt,be=sample(lambda frame:baseline.encode_jpeg(frame,width,height),frames)
    ct,ce=sample(lambda frame:encoder.encode(frame,width,height),frames)
    st,se=sample(lambda frame:encode_jpeg(frame,width,height),frames)
    assert be==ce==se
    results["high-entropy-rgb"]={"baseline":summary(bt),"candidate":summary(ct),
      "candidate_stateless":summary(st),"speedup_total":round(sum(bt)/sum(ct),2),
      "stateless_speedup_total":round(sum(bt)/sum(st),2),"all_jpeg_bytes_exact":True,
      "jpeg_bytes_total":sum(map(len,be))}
    # Cache correctness across mutable input, edge padding, quality changes and
    # all frame-order transitions, comparing the actual parent encoder too.
    checked=0
    encoder=FrameJpegEncoder()
    for w,h in [(1,1),(7,9),(8,8),(9,13),(29,17),(64,64)]:
        frame=rng.randbytes(w*h*3)
        for q in [1,25,50,75,100]:
            expected=baseline.encode_jpeg(frame,w,h,quality=q)
            assert encoder.encode(frame,w,h,quality=q)==encode_jpeg(frame,w,h,quality=q)==expected
            checked+=1
    return {"baseline_commit":"26e35b74a3018ad5c2b5341b2cd7d0ea314f26dd","baseline_jpeg_sha256":BASELINE_SHA256,"baseline_board_sha256":BASELINE_BOARD_SHA256,
      "resolution":[width,height],"additional_edge_quality_exact":checked,"cases":results,
      "boundary":"local CPU timing only; not network, device, native desktop or trading performance"}

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--baseline-file",required=True,type=Path);p.add_argument("--baseline-board-file",required=True,type=Path);p.add_argument("--frames",type=int,default=10)
    args=p.parse_args()
    if not 4<=args.frames<=30:p.error("frames must be 4–30")
    print(json.dumps(benchmark(load_baseline(args.baseline_file,BASELINE_SHA256,"baseline_jpeg"),load_baseline(args.baseline_board_file,BASELINE_BOARD_SHA256,"baseline_board"),args.frames),indent=2))
