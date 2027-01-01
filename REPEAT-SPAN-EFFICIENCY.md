# Exact consecutive compact tile span reuse

Base: `379a4d9429a9ee6c55261c9dd2690c070f449b38`, tree `ec0cce94d3d5ccf44107d1fd5bb91b96fa7ce933`.

The encoder already retains bounded compact AC payloads for the current/previous virtual frame. When adjacent scan-order tiles share the exact cached compact entry, their three absolute DC values are equal, so their next DC differences are zero. This review compiles a single combined span for a repeated entry and passes it through the original stream writer, with byte stuffing only after placement into the stream. A differing entry resets the transient span; dense coefficient fallback remains unchanged. The previous guard, complete JPEG format, stateless path, quality transitions, cache lifetime and per-tile storage bound are unchanged. It does not alter transport, client input, host or network behavior.

## Local measured results

320×184 synthetic virtual RGB frames, Python 3.12.16, three paired CPU-time samples alternating engine order. All 108 paired full JPEG outputs were byte-identical. Table reports median batch CPU time (not wall time, hosted FPS, or physical device latency).

| Workload | Frames across paired runs | Prior CPU ms | Candidate CPU ms | Ratio |
|---|---:|---:|---:|---:|
| Flat background, moving patch | 30 | 53.563 | 28.803 | 1.860× |
| Workspace blocks, moving patch | 30 | 64.506 | 48.831 | 1.321× |
| Independent dense frames, quality 75 | 9 | 873.576 | 796.760 | 1.096× |
| Independent dense frames, quality 100 | 9 | 987.360 | 914.829 | 1.079× |
| Repeated unchanged frame | 30 | 5.714 | 4.118 | 1.387× |

The repeated compact-entry path is expected to help flat and patterned workspace captures. Independent dense frames rarely reuse consecutive entries; their measured difference should not be attributed to this optimization and may reflect shared environment noise. Unchanged frames already use an exact whole-frame fast path, so the measured total difference also includes initial frame work rather than a change to that fast path. No memory-saving claim: one bounded local entropy span is added during an encode, not retained in the cache.

Validation: three standard-library unittest suites cover frame geometries, quality changes, exact edges, bit alignment/byte escaping against the original writer, dense fallback and existing payload bounds. No existing host/input or browser code changed. Full pytest was unavailable in the current executor; no production, device or live transport certification claimed.

Reproduction:

```sh
git show 379a4d9429a9ee6c55261c9dd2690c070f449b38:vlaptop/jpeg.py > /tmp/vlaptop-repeat-parent.py
PYTHONPATH=. python tests/test_repeat_span.py
PYTHONPATH=. python tests/repeat_span_benchmark.py --parent-file /tmp/vlaptop-repeat-parent.py
```
