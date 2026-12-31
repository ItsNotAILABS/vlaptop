"""Paired local CPU benchmark against an exact previous jpeg.py file."""
import argparse, importlib.util, random, statistics, time
from vlaptop import jpeg
from test_repeat_span import stripe_frame

def module_from(path):
    spec=importlib.util.spec_from_file_location("prior_jpeg",path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

def measure(mod, frames, w,h,q):
    encoder=mod.FrameJpegEncoder(); start=time.process_time_ns()
    values=[encoder.encode(frame,w,h,quality=q) for frame in frames]
    return (time.process_time_ns()-start)/1e6, values

def main():
    p=argparse.ArgumentParser();p.add_argument("--parent-file",required=True);args=p.parse_args()
    prior=module_from(args.parent_file); w,h=320,184;rng=random.Random(812)
    pattern=stripe_frame(w,h)
    repeated=[stripe_frame(w,h,3+i*4) for i in range(10)]
    flat=[]
    for tick in range(10):
        buf=bytearray(bytes((22,35,49))*(w*h))
        for y in range(80,83):
            for x in range(73+tick,76+tick):
                p=(y*w+x)*3;buf[p:p+3]=bytes((255,255,255))
        flat.append(bytes(buf))
    dense=[rng.randbytes(w*h*3) for _ in range(3)]
    for label,frames,q in [("flat background changing",flat,75),("workspace blocks changing",repeated,75),("dense 75",dense,75),("dense 100",dense,100),("unchanged", [pattern]*10,75)]:
        samples=[]
        for i in range(3):
            first,second=(prior,jpeg) if i%2==0 else (jpeg,prior)
            a,aa=measure(first,frames,w,h,q);b,bb=measure(second,frames,w,h,q)
            assert aa==bb
            samples.append((a,b) if i%2==0 else (b,a))
        old=statistics.median(x[0] for x in samples);new=statistics.median(x[1] for x in samples)
        print(f"{label}: {len(frames)*3} pairs; median parent {old:.3f}ms candidate {new:.3f}ms ratio {old/new:.3f}x")
if __name__=="__main__":main()
