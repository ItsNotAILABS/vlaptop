# Exact virtual JPEG entropy-span reuse

The optimized tile cache still scanned every quantized coefficient to emit
every changed frame. Profiling the exact predecessor identified block
entropy coding as 0.301/0.816 seconds for one instrumented independent
high-entropy frame, and 0.180/0.287 seconds for ten warmed pointer captures.

The encoder now compiles each tile's block-local AC Huffman suffix once.
These are the original unstuffed entropy bits, not an image delta:
- Cache entry stores each plane's absolute DC and exact AC bit sequence
  and bit length. DC differences still depend on the current scan order.
- Emit each span into the pending stream suffix, complete bytes, then
  escape every literal 0xff. No per-tile byte stuffing or padding is
  performed before placement. Final JPEG flush remains unchanged.
- The compact entry is a fixed 12-byte header plus variable bytes. If
  the packed entropy representation is not smaller than the original
  384-byte coefficient entry, use the original representation and path.
  Both representations retain the previous per-tile payload bound.
- Cache scope, maximum tile count, image size, current/previous lifecycle,
  standalone stateless encoder, and all screen/receipt/guard contracts
  remain unchanged. Per-plane compilation is mathematically bounded by
  baseline JPEG symbols; the code additionally checks a 2,048-bit cap.

## Measured local CPU and allocation results

Actual 320×184 virtual Board and independent synthetic RGB frames,
three paired runs alternating implementation order, Python 3.12.16.
Parent: `625236a419b03f313297d050ddde0373dee4e456`.

| Workload | Frames | Parent CPU ms | Candidate CPU ms | Ratio |
|---|---:|---:|---:|---:|
| High entropy quality 75 | 15 | 4970.886 | 4451.505 | 1.117× |
| High entropy quality 100 | 15 | 6911.377 | 7030.668 | 0.983× |
| Sparse pointer | 36 | 617.730 | 260.436 | 2.372× |
| Changing workspace text | 36 | 1442.817 | 1035.329 | 1.394× |
| Unchanged Board | 36 | 100.416 | 73.265 | 1.371× |

All 138 full JPEG outputs were byte-identical, plus 30 edge/quality
cases. The unchanged-frame fast path remains the same; its median
was 0.375→0.378 ms and total difference is mostly first-frame cost.
The maximum-quality dense case was slightly slower overall in this
shared-host run despite a lower median (423.376→386.760 ms); this is not
a universal speedup.

For one dense quality-75 sample with 920 exact tiles, cache payload
was 353,280→84,007 bytes (76.22% less), measured Python peak allocations
866,378→602,116 bytes. Quality 100 cache payload was 353,280→248,761
bytes and peak allocations 1,393,157→1,300,456 bytes. These are local
tracemalloc samples, not total process memory or universal guarantees.

Reproduction with the exact parent accessible:

```sh
git show 625236a419b03f313297d050ddde0373dee4e456:vlaptop/jpeg.py > /tmp/vlaptop-entropy-parent.py
PYTHONPATH=. python tests/entropy_efficiency_benchmark.py --parent-file /tmp/vlaptop-entropy-parent.py
python -m pytest -q
```

Independent tests compare 700 mixed-width entropy spans with the original
bit writer, exact block-local AC/DC, dense fallback, buffer bounds and
quality transitions. No new network, device, access or deployment
mechanism is introduced.
