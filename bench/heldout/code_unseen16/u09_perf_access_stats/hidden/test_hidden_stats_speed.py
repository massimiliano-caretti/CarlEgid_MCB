import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT_S = 2.0

SCRIPT = r"""
import json, math, random, time
from collections import Counter, defaultdict
from weblogs.parse import Record
from weblogs.stats import p95_latency_by_path, top_paths, visitors_per_day
rng = random.Random(11)
paths = [f"/shop/item/{i}" for i in range(4000)] + ["/", "/cart", "/login"]
records = []
for i in range(200_000):
    day = 1 + (i * 7) // 200_000
    path = rng.choice(paths[:50]) if rng.random() < 0.6 else rng.choice(paths)
    records.append(Record(f"2026-05-{day:02d}T10:00:00Z", f"10.{rng.randrange(40)}.{rng.randrange(250)}.1", "GET",
                          path, 200, rng.randrange(5, 900)))
started = time.perf_counter()
top = top_paths(records, 15)
lat = p95_latency_by_path(records, min_requests=3)
vis = visitors_per_day(records)
elapsed = time.perf_counter() - started
# reference results
counts = Counter(r.path for r in records)
ref_top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
by_path = defaultdict(list)
for r in records:
    by_path[r.path].append(r.ms)
ref_lat = {}
for r in records:
    if r.path not in ref_lat and len(by_path[r.path]) >= 3:
        v = sorted(by_path[r.path]); ref_lat[r.path] = v[max(0, math.ceil(0.95 * len(v)) - 1)]
ips = defaultdict(set)
for r in records:
    ips[r.day].add(r.ip)
ref_vis = sorted((d, len(s)) for d, s in ips.items())
print(json.dumps({"elapsed": elapsed, "top": [list(x) for x in top] == [list(x) for x in ref_top],
                  "lat": lat == ref_lat and list(lat) == [p for p in dict.fromkeys(r.path for r in records) if p in ref_lat],
                  "vis": [list(x) for x in vis] == [list(x) for x in ref_vis]}))
"""


def test_two_hundred_thousand_records_fast():
    try:
        result = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        raise AssertionError("200k records took more than 10 s")
    assert result.returncode == 0, result.stderr[-2000:]
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["top"] and data["lat"] and data["vis"], data
    assert data["elapsed"] < LIMIT_S, f"took {data['elapsed']:.2f} s"
