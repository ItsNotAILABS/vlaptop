# Exact local virtual framebuffer acceleration

The original Board capture repainted, copied every RGB pixel in a Python
loop, and recalculated every JPEG block on every read. The JPEG entropy
writer also retained every emitted bit in an increasingly large Python
integer. These are computational costs even when nothing on the screen
moves.

The new virtual capture path:

- Copies contiguous cropped RGB rows in bulk, preserving the original
  clamped origin and right/bottom edge replication.
- Retains the last **exact** full JPEG for an identical immutable RGB frame,
  geometry and quality.
- Reuses quantized coefficients of exactly equal 8×8 RGB tiles. The cache
  can share a repeated tile within the current frame or from the preceding
  capture of the same geometry/quality. It never relies on approximate
  similarity, a client-provided digest or a lossy hash.
- Re-encodes changed frames as full independent JPEGs, including DC
  predictors in the original scan order. No reference frame is required
  by clients. Quantization is calculated once per encode.
- Bounds the entropy accumulator to the un-emitted bits, instead of
  retaining already written bytes in a growing integer.

The cache is per Board instance, guarded by its own lock, with no global,
disk, native desktop, device, remote or cross-seat state. It retains at
most 1 MiB each of raw and compressed current capture and 1,024 current
tiles (192 RGB bytes and at most 384 packed coefficient or entropy-span bytes per cached tile,
plus Python container overhead). During changed-frame encoding the prior
and next tile dictionaries may coexist; the prior is discarded thereafter.
This is an in-memory performance optimization, not secure zeroization.
When dimensions or quality change the old tile map is not reused. A larger
capture takes the compatible stateless full encoder and clears retained
frame data. The virtual framebuffer's existing RGB, JPEG, frame geometry,
guard digest, operation receipt and authorization contract is unchanged.

## Measured result (local CPU)

One deterministic 320×184 run on the same Python host against the exact
parent 26e35b74a3018ad5c2b5341b2cd7d0ea314f26dd Board and JPEG source.
Each Board case invokes the actual old/new Board.capture(), including the
first cold frame; high entropy exercises the encoders directly.

| Workload | Frames | Parent total CPU ms | New total CPU ms | Speedup |
|---|---:|---:|---:|---:|
| Identical virtual Board | 10 | 4,891.292 | 33.905 | 144.27× |
| Sparse pointer motion | 10 | 4,194.331 | 182.598 | 22.97× |
| Changing editor/console/focus | 10 | 4,734.801 | 541.947 | 8.74× |
| Independent high-entropy RGB | 5 | 19,748.631 | 2,384.326 | 8.28× |

All 35 measured complete JPEGs matched the parent's bytes, not merely
dimensions or visible appearance. Thirty additional edge/quality cases
also matched. The optimized stateless high-entropy path took 2,348.948 ms
(8.41× parent); the cache has little advantage when every tile changes.
It is not a claim of universal FPS or throughput, hosted latency, native
device, network, chart-provider or trading performance, and timings vary
with hardware, Python, contention and image content.

Reproduce from an exact checkout with the parent commit locally available:

~~~sh
git show 26e35b74a3018ad5c2b5341b2cd7d0ea314f26dd:vlaptop/jpeg.py > /tmp/vlaptop-parent-jpeg.py
git show 26e35b74a3018ad5c2b5341b2cd7d0ea314f26dd:vlaptop/board.py > /tmp/vlaptop-parent-board.py
PYTHONPATH=. python tests/frame_efficiency_benchmark.py --baseline-file /tmp/vlaptop-parent-jpeg.py --baseline-board-file /tmp/vlaptop-parent-board.py --frames 10
python -m pytest -q
~~~

The benchmark checks both parent source hashes before import. The full
suite covers cache equality, edges, quality changes, full fallback, exact
tile movement/DC state, mutable input, instance isolation, concurrent
encoding, bit accumulator bounds and original Board crop behavior. Actual
loopback browser tests separately check the existing virtual UI, frame
guards and receipt history on desktop and phone. No physical computer,
financial action or deployment is involved.
