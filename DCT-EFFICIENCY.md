# Exact transform acceleration

The prior bounded frame cache is especially effective for repeated screen
content. Profiling a local high-entropy 320×184 frame in the predecessor
identified the separable 8×8 DCT as the largest remaining compute cost
(0.875 of 1.335 seconds in one instrumented call). Every cache miss ran 128
eight-product generator reductions per component.

This pass replaces generator dispatch with a fixed eight-product tuple
reduction, reuses the transposed column slice, and fast-paths interior RGB
tile extraction. The exact multiplication sequence, built-in Python
`sum` implementation (including Python 3.12 compensated summation), scaling,
quantization, padding and entropy order remain unchanged. It does **not**
substitute an approximate DCT, change quantization, or require an extension
or numerical library. Interior tiles retain the same bytes; partial
tiles still replicate right/bottom edge samples. No cache budget or
transport contract changes.

## Local measurement

Three paired runs (alternate implementation order) with exact parent
`3593a11c8262f898428d1bdc92fd3559b63633df`, Python 3.12.16, x86-64.
All 75 emitted complete JPEGs are byte-identical to the parent:

| Workload | Frames | Parent total CPU ms | Candidate total CPU ms | Speedup |
|---|---:|---:|---:|---:|
| High entropy, every frame independent | 15 | 8739.742 | 5855.909 | 1.492× |
| Actual virtual Board, pointer changes | 30 | 591.515 | 542.010 | 1.091× |
| Actual virtual Board, workspace text changes | 30 | 1398.422 | 1183.841 | 1.181× |

The worst measured high-entropy sample was 949.315 → 571.427 CPU ms.
Single-frame Python allocation measurement with tracemalloc was 866,368 →
866,152 peak bytes; retained bytes 704,796 → 704,580 including output.
These are workload-specific measurements on one shared host, not
a guarantee of throughput, FPS, latency, native or remote performance.
The extra 25 edge/quality byte comparisons and 1,006 independent full
transform comparisons supplement existing exact-frame tests.

Run from a checkout with the parent available:

```sh
git show 3593a11c8262f898428d1bdc92fd3559b63633df:vlaptop/jpeg.py > /tmp/vlaptop-exact-parent.py
PYTHONPATH=. python tests/dct_efficiency_benchmark.py --parent-file /tmp/vlaptop-exact-parent.py
python -m pytest -q
```

No new remote operation, permission, credential, dependency, service,
network connection or deployment is required by this change.
