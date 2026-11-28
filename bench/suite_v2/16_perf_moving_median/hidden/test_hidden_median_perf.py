import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT_S = 1.5

SCRIPT = r"""
import json, random, time
from sensors.stats import moving_median
rng = random.Random(11)
values = [rng.gauss(20, 5) for _ in range(300000)]
started = time.perf_counter()
medians = moving_median(values, 1001)
elapsed = time.perf_counter() - started
even = moving_median(values[:50000], 1000)
print(json.dumps({"elapsed": elapsed, "n": len(medians), "sample": [medians[0], medians[12345], medians[-1]],
                  "even_n": len(even), "even_sample": [even[0], even[-1]]}))
"""

REFERENCE = r"""
import json, random
from sensors.stats import moving_median
rng = random.Random(11)
values = [rng.gauss(20, 5) for _ in range(300000)]
check = [sorted(values[i:i + 1001])[500] for i in (0, 12345, 300000 - 1001)]
part = values[:50000]
even = [(sorted(part[i:i + 1000])[499] + sorted(part[i:i + 1000])[500]) / 2 for i in (0, 49000)]
print(json.dumps({"sample": check, "even_sample": even}))
"""


def _run(script, timeout):
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_long_series_fast_and_exact():
    try:
        data = _run(SCRIPT, 10)
    except subprocess.TimeoutExpired:
        raise AssertionError("moving_median took more than 10 s")
    expected = _run(REFERENCE, 60)
    assert data["n"] == 300000 - 1000 and data["even_n"] == 50000 - 999
    assert data["sample"] == expected["sample"]
    assert data["even_sample"] == expected["even_sample"]
    assert data["elapsed"] < LIMIT_S, f"took {data['elapsed']:.2f} s"
