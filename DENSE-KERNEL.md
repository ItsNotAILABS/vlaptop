# Exact dense-frame kernel pass

A profile of the prior quality-100 cache-miss workload attributed 0.348
of 0.830 instrumented CPU seconds to DCT and 0.238 seconds to AC
compilation. This pass performs the same ordered arithmetic but removes
redundant repeated work:

- Unpack each eight-sample row or column once. The eight output frequencies
  still multiply and sum the same terms in the same order, using the
  runtime's built-in float summation. Precompute only the unchanged scale.
- Quantize in existing zigzag order; Python's one-argument float `round`
  already produces an integer. RGB channel slicing retains exactly the
  original color conversion operations and input order.
- Compile each fixed baseline AC Huffman code with its amplitude slot
  shifted into place. Signed magnitude math uses exact integer
  `bit_length` semantics, avoiding repeated absolute values and tuple
  dispatch. This is a fixed codebook, not content-derived data.
- No changes to quality, quantization tables, entropy-span format,
  fallback, DC prediction, existing cache bounds, screen transport,
  frame guards, or access control.

## Measured local CPU

Exact predecessor `c257e33843929562fec4d05dca1b6f1bc0732da0`;
three paired runs alternating implementation order, same 320×184
fixture sequence as the previous pass, Python 3.12.16.

| Workload | Frames | Parent CPU ms | Candidate CPU ms | Ratio |
|---|---:|---:|---:|---:|
| Independent dense RGB, quality 100 | 15 | 5267.373 | 4379.144 | 1.203× |
| Independent dense RGB, quality 75 | 15 | 4414.247 | 3685.050 | 1.198× |
| Sparse pointer | 36 | 294.799 | 261.076 | 1.129× |
| Changing workspace | 36 | 1045.509 | 875.120 | 1.195× |
| Unchanged Board | 36 | 63.494 | 68.161 | 0.932× |

All 138 complete JPEGs and 30 additional edge/quality comparisons
matched exactly. The unchanged-frame fast path itself is not modified;
its small measured total regression is disclosed. Pointer median changed
6.431→6.515 ms, and total improved. Dense quality-100 worst measured
frame CPU time fell 425.158→327.580 ms.

The same dense fixtures retain exactly the same tile payload bytes as
the predecessor: 84,007 at quality 75 and 248,761 at quality 100.
Tracemalloc single-frame peak was 602,244→602,172 and
1,300,512→1,300,456 bytes respectively, excluding module import.
The additional process-shared static codebook has a conservative
54,792-byte Python-object-size sum (shared integers counted repeatedly),
not per-seat cache memory. Cache admission and hard limits are unchanged.

Independent arithmetic, signed amplitude, fixed Huffman prefix and dense
edge/reorder tests supplement the full frame suite. Reproduce:

```sh
git show c257e33843929562fec4d05dca1b6f1bc0732da0:vlaptop/jpeg.py > /tmp/vlaptop-dense-parent.py
PYTHONPATH=. python tests/dense_kernel_benchmark.py --parent-file /tmp/vlaptop-dense-parent.py
python -m pytest -q
```

These are shared-host local CPU/allocation measurements, not latency,
remote network, device, security certification or universal guarantees.
