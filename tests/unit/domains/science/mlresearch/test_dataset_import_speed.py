"""
The dataset import's time and memory on synthetic files of 10k and 100k rows (UNS-3): each import runs in a fresh
Python so that its peak RSS is its own; the cache answers a repeated import at once. Bounds are loose (a slow
machine passes); the measured numbers are in the import's report timings.
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[5]
CHILD = """
import json, resource, sys, time
sys.path.insert(0, sys.argv[1])
from engine.domains.science.mlresearch.dataset_import import ImportOptions, import_dataset
started = time.perf_counter()
result = import_dataset(sys.argv[2], ImportOptions(near_max_rows=int(sys.argv[4])), root=sys.argv[3])
try:                                   # VmHWM: this process image's own peak (ru_maxrss keeps the parent's)
    peak = next(int(line.split()[1]) for line in open("/proc/self/status") if line.startswith("VmHWM"))
except (OSError, StopIteration):
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
print(json.dumps({"s": time.perf_counter() - started, "kept": result.report["rows"]["kept"], "cached": result.cached,
                  "peak_mb": peak / 1024}))
"""


def _rows(path: Path, count: int) -> Path:
    rng = random.Random(count)
    words = [f"w{i}" for i in range(4000)]
    with path.open("w", encoding="utf-8") as handle:
        for i in range(count):
            handle.write(json.dumps({"instruction": f"{i} " + " ".join(rng.choices(words, k=12)),
                                     "output": " ".join(rng.choices(words, k=20))}) + "\n")
    return path


def _run(source: Path, root: Path, near_max_rows: int) -> dict:
    done = subprocess.run([sys.executable, "-c", CHILD, str(PROJECT), str(source), str(root), str(near_max_rows)],
                          capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_10k_and_100k_rows_stream_with_bounded_memory_and_hit_the_cache(tmp_path):
    (tmp_path / "src").mkdir()
    small = _rows(tmp_path / "src" / "rows_10k.jsonl", 10_000)
    large = _rows(tmp_path / "src" / "rows_100k.jsonl", 100_000)
    root = tmp_path / "datasets"
    ten = _run(small, root, 200_000)                              # near check on
    hundred = _run(large, root, 0)                                # exact only: the streaming bound
    hundred_near = _run(large, tmp_path / "near", 200_000)
    again = _run(large, root, 0)
    assert ten["kept"] == 10_000 and hundred["kept"] == hundred_near["kept"] == 100_000
    assert ten["s"] < 15 and hundred["s"] < 60 and hundred_near["s"] < 90
    assert hundred["peak_mb"] < ten["peak_mb"] + 60              # 10x the rows, nearly the same memory
    assert hundred_near["peak_mb"] < 600
    assert again["cached"] and again["s"] < 2
    print(json.dumps({"10k": ten, "100k": hundred, "100k_near": hundred_near, "100k_cached": again}))
