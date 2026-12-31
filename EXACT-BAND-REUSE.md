# Exact unchanged row-band reuse
Parent: 538d32c5a4bed84600956d3d9507cb8d38b6ae8e. Exact original vlaptop/jpeg.py 496592c3b082d22184f5123f29f11e51d787be0f. For local synthetic virtual frame geometry and quality unchanged, compare each contiguous 8-row band against the already retained immutable RGB bytes. Reuse canonical tile/entry references only for byte-identical bands; changed/edge rows retain original tile extraction and compute. Existing entropy scan order/predictors and complete JPEG output unchanged. Each frame retains at most 1,024 tile-position references and one canonical pair for each distinct tile, no duplicate pixel key objects or additional historical frame. This adds bounded Python object/reference overhead; it is not a memory-saving optimization. Shallow measured tuple/pair overhead (excluding already-existing tile bytes/entry objects): 8,560 bytes for 920 flat positions sharing one pair, 60,024 bytes for 920 distinct dense pairs. Geometry/quality changes and oversized fallback clear/rebuild references. No host, remote execution, network, camera, permissions, API or browser changes.
 
## Paired actual local measurement
320×184 synthetic RGB input; existing parent benchmark uses three paired alternating process CPU samples and asserts full JPEG byte equality for every pair. All 108 pairs identical. Median batch times:
 
| Workload | Parent ms | Candidate ms | Ratio |
|---|---:|---:|---:|
| Flat moving patch | 29.801 | 18.097 | 1.647× |
| Patterned workspace moving patch | 46.379 | 31.504 | 1.472× |
| Independent dense quality75 | 811.169 | 773.845 | 1.048× |
| Independent dense quality100 | 1013.582 | 888.458 | 1.141× |
| Unchanged frames including first cold encode | 5.821 | 6.502 | 0.895× |
 
Sparse edits benefit most. Dense differences may be environment noise; they do not establish acceleration from band reuse. Cold/unchanged workload was slower in this run, due in part to additional bounded references and initial work; no changes to exact whole-frame fast path. No live FPS or latency claim.
 
Tests: original three repeat-span unittest groups and three new tests passed; one changed band only extracts that band's tile count, partial-bottom edge and mutable caller match original stateless exact output, duplicate flat tiles share one pair, quality change and fallback reset. Reproduce from exact parent:
 
git show 538d32c5a4bed84600956d3d9507cb8d38b6ae8e:vlaptop/jpeg.py > /tmp/vlaptop-band-parent.py
PYTHONPATH=. python tests/test_band_reuse.py
PYTHONPATH=. python tests/test_repeat_span.py
PYTHONPATH=. python tests/repeat_span_benchmark.py --parent-file /tmp/vlaptop-band-parent.py
