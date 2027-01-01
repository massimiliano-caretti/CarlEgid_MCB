import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT_S = 2.0

SCRIPT = r"""
import json, random, time
from dedup.matching import find_duplicates, unique_records
rng = random.Random(7)
domains = ["gmail.com", "example.com", "mail.it", "googlemail.com"]
records = []
for i in range(20000):
    person = rng.randrange(15000)
    email = f"user.{person}+x{rng.randrange(3)}@{rng.choice(domains)}" if rng.random() < 0.9 else ""
    phone = f"+39 3{person % 7000:09d}" if rng.random() < 0.5 else ""
    records.append({"email": email, "phone": phone})
started = time.perf_counter()
pairs = find_duplicates(records)
unique = unique_records(records)
elapsed = time.perf_counter() - started
print(json.dumps({"elapsed": elapsed, "pairs": len(pairs), "first": pairs[:3], "last": pairs[-3:],
                  "sorted": pairs == sorted(pairs), "unique": len(unique)}))
"""


def test_twenty_thousand_records_fast():
    try:
        result = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        raise AssertionError("20k records took more than 10 s")
    assert result.returncode == 0, result.stderr[-2000:]
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["sorted"]
    assert data["pairs"] > 1000 and data["unique"] < 20000
    assert data["elapsed"] < LIMIT_S, f"took {data['elapsed']:.2f} s"
