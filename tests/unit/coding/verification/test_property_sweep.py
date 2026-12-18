"""
LAB-3 sweep: requirement kinds x code samples, each requirement written by a user (English or Italian, the language
picked by a seeded shuffle), each function in a correct and a subtly wrong version. The whole path runs for real (no
model): extract.requirements -> targets.plan -> run.execute -> the probe in a subprocess of this Python (the sandbox
runner is replaced by a plain subprocess; the probe is the same file the sandbox runs).

Asserted: every wrong version is CAUGHT (status failed, with a counterexample), every correct version PASSES, and when
the correct version replaces the wrong one (the original of the file) the property is PROVEN red -> green.
"""

from __future__ import annotations

import asyncio
import random
import sys
import textwrap
from pathlib import Path

import pytest

from engine.coding.verification.properties import extract, run, targets
from engine.coding.verification.properties.results import FAILED, PASSED

SEED = 1218

HEADER = textwrap.dedent('''
    import base64, json, math, random, re
    from dataclasses import dataclass
    from datetime import date, datetime, timezone


    @dataclass
    class Event:
        day: date
        title: str
''')

# (kind, English sentence, Italian sentence, correct code, subtly wrong code)
SCENARIOS = [
    ("utc", "`to_utc` must return every date in UTC.", "`to_utc` deve restituire ogni data in UTC.",
     "def to_utc(moments: list[datetime]) -> list[datetime]:\n"
     "    return [m.astimezone(timezone.utc) if m.tzinfo else m.replace(tzinfo=timezone.utc) for m in moments]",
     "def to_utc(moments: list[datetime]) -> list[datetime]:\n"
     "    return [m if m.tzinfo else m.replace(tzinfo=timezone.utc) for m in moments]"),
    ("utc", "`stamp` must always return times in UTC.", "La funzione `stamp` deve restituire sempre orari in UTC.",
     "def stamp(when: datetime) -> str:\n"
     "    return (when.astimezone(timezone.utc) if when.tzinfo else when.replace(tzinfo=timezone.utc)).isoformat()",
     "def stamp(when: datetime) -> str:\n    return when.isoformat()"),
    ("aware", "`with_zone` must always return timezone-aware datetimes.",
     "`with_zone` deve restituire sempre date con fuso orario esplicito.",
     "def with_zone(ts: datetime) -> datetime:\n    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)",
     "def with_zone(ts: datetime) -> datetime:\n    return ts.replace(tzinfo=None) if ts.year < 2000 else ts"),
    ("iso_date", "`format_day` returns dates in ISO 8601 format.", "`format_day` restituisce date in formato ISO 8601.",
     "def format_day(day: date) -> str:\n    return day.isoformat()",
     "def format_day(day: date) -> str:\n    return day.strftime('%d/%m/%Y')"),
    ("json", "`to_payload` must return valid JSON with keys `id` and `name`.",
     "`to_payload` deve restituire un JSON valido con chiavi `id` e `name`.",
     "def to_payload(user_id: int, name: str) -> str:\n    return json.dumps({'id': user_id, 'name': name})",
     "def to_payload(user_id: int, name: str) -> str:\n    return str({'id': user_id, 'name': name})"),
    ("json", "`export_tags` must return valid JSON.", "`export_tags` deve restituire un JSON valido.",
     "def export_tags(tags: list[str]) -> str:\n    return json.dumps(tags)",
     "def export_tags(tags: list[str]) -> str:\n    return '[' + ', '.join(tags) + ']'"),
    ("range", "`percent_of` must always return a value between 0 and 100.",
     "`percent_of` deve restituire sempre un valore tra 0 e 100.",
     "def percent_of(part: float, total: float) -> float:\n"
     "    return 0.0 if total == 0 else min(100.0, max(0.0, part / total * 100))",
     "def percent_of(part: float, total: float) -> float:\n    return 0.0 if total == 0 else part / total * 100"),
    ("range", "`top_items` must return at most 3 items.", "`top_items` deve restituire al massimo 3 elementi.",
     "def top_items(values: list[int]) -> list[int]:\n    return sorted(values, reverse=True)[:3]",
     "def top_items(values: list[int]) -> list[int]:\n    return sorted(values, reverse=True)[:3] if len(values) > 5 else values"),
    ("range", "`distance` must return a non-negative value.", "`distance` deve restituire un valore non negativo.",
     "def distance(a: int, b: int) -> int:\n    return abs(a - b)",
     "def distance(a: int, b: int) -> int:\n    return a - b"),
    ("non_empty", "`initials` must never return an empty string.", "`initials` non deve mai restituire una stringa vuota.",
     "def initials(name: str) -> str:\n    return ''.join(p[0].upper() for p in name.split()) or '?'",
     "def initials(name: str) -> str:\n    return ''.join(p[0].upper() for p in name.split())"),
    ("idempotent", "`escape_markup` must be idempotent.", "`escape_markup` deve essere idempotente.",
     "def escape_markup(s: str) -> str:\n"
     "    s = re.sub(r'&(?!(?:amp|lt|gt);)', '&amp;', s)\n    return s.replace('<', '&lt;').replace('>', '&gt;')",
     "def escape_markup(s: str) -> str:\n    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')"),
    ("sorted", "`latest_first` must return the events sorted by day, newest first.",
     "`latest_first` deve restituire gli eventi ordinati per day, dal più recente.",
     "def latest_first(events: list[Event]) -> list[Event]:\n    return sorted(events, key=lambda e: e.day, reverse=True)",
     "def latest_first(events: list[Event]) -> list[Event]:\n    return sorted(events, key=lambda e: e.day)"),
    ("sorted", "`sort_prices` must return the prices in ascending order.",
     "`sort_prices` deve restituire i prezzi in ordine crescente.",
     "def sort_prices(prices: list[float]) -> list[float]:\n    return sorted(prices)",
     "def sort_prices(prices: list[float]) -> list[float]:\n    return prices[:1] + sorted(prices[1:])"),
    ("unique", "`merge_tags` must return the tags without duplicates.", "`merge_tags` deve restituire i tag senza duplicati.",
     "def merge_tags(a: list[str], b: list[str]) -> list[str]:\n    return list(dict.fromkeys(a + b))",
     "def merge_tags(a: list[str], b: list[str]) -> list[str]:\n    return a + [t for t in b if t not in a]"),
    ("no_exception", "`mean` must not raise on an empty list.", "`mean` non deve sollevare eccezioni con una lista vuota.",
     "def mean(values: list[float]) -> float:\n    return sum(values) / len(values) if values else 0.0",
     "def mean(values: list[float]) -> float:\n    return sum(values) / len(values)"),
    ("no_exception", "`safe_ratio` must never raise.", "`safe_ratio` non deve mai sollevare eccezioni.",
     "def safe_ratio(a: float, b: float) -> float:\n    return a / b if b else 0.0",
     "def safe_ratio(a: float, b: float) -> float:\n    return a / b if b > 0 else -a / b"),
    ("raises", "`check_age` must raise ValueError for negative numbers.",
     "`check_age` deve sollevare ValueError per numeri negativi.",
     "def check_age(value: int) -> int:\n    if value < 0:\n        raise ValueError('negative')\n    return value",
     "def check_age(value: int) -> int:\n    return max(value, 0)"),
    ("raises", "`read_day` must raise ValueError for invalid dates.", "`read_day` deve sollevare ValueError per date non valide.",
     "def read_day(text: str) -> date:\n    return date.fromisoformat(text)",
     "def read_day(text: str) -> date:\n    try:\n        return date.fromisoformat(text)\n    except ValueError:\n"
     "        return None"),
    ("roundtrip", "`decode_token(encode_token(x)) == x` for every string.",
     "`decode_token(encode_token(x)) == x` per ogni stringa.",
     "def encode_token(s: str) -> str:\n    return base64.urlsafe_b64encode(s.encode()).decode()\n\n\n"
     "def decode_token(t: str) -> str:\n    return base64.urlsafe_b64decode(t.encode()).decode()",
     "def encode_token(s: str) -> str:\n    return base64.urlsafe_b64encode(s.strip().encode()).decode()\n\n\n"
     "def decode_token(t: str) -> str:\n    return base64.urlsafe_b64decode(t.encode()).decode()"),
    ("performance", "`find_duplicates` must run in under 300 ms for 20,000 items.",
     "`find_duplicates` deve girare in meno di 300 ms con 20.000 elementi.",
     "def find_duplicates(values: list[int]) -> list[int]:\n    seen, dup = set(), set()\n    for v in values:\n"
     "        (dup if v in seen else seen).add(v)\n    return sorted(dup)",
     "def find_duplicates(values: list[int]) -> list[int]:\n"
     "    return sorted({v for i, v in enumerate(values) if v in values[:i]})"),
    ("deterministic", "`shuffled` must be deterministic.", "`shuffled` deve essere deterministica.",
     "def shuffled(items: list[int]) -> list[int]:\n    copy = list(items)\n    random.Random(42).shuffle(copy)\n"
     "    return copy",
     "def shuffled(items: list[int]) -> list[int]:\n    copy = list(items)\n    random.shuffle(copy)\n    return copy"),
    ("pure", "`sorted_copy` must not modify the input list.", "`sorted_copy` non deve modificare la lista in ingresso.",
     "def sorted_copy(items: list[int]) -> list[int]:\n    return sorted(items)",
     "def sorted_copy(items: list[int]) -> list[int]:\n    items.sort()\n    return items"),
    ("not_none", "`find_user` must never return None.", "`find_user` non deve mai restituire None.",
     "def find_user(users: dict[str, int], name: str) -> int:\n    return users.get(name, -1)",
     "def find_user(users: dict[str, int], name: str) -> int:\n    return users.get(name)"),
    ("returns_type", "`word_count` always returns an integer.", "`word_count` restituisce sempre un intero.",
     "def word_count(text: str) -> int:\n    return len(text.split())",
     "def word_count(text: str) -> int:\n    return len(text.split()) / 1"),
    ("format", "`clean_label` must always return lowercase text.", "`clean_label` deve restituire sempre testo minuscolo.",
     "def clean_label(s: str) -> str:\n    return s.strip().lower()",
     "def clean_label(s: str) -> str:\n    return s[:1].lower() + s[1:]"),
    ("format", "`make_slug` must return a URL-safe slug.", "`make_slug` deve restituire uno slug url-safe.",
     "def make_slug(s: str) -> str:\n    return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')",
     "def make_slug(s: str) -> str:\n    return re.sub(r'\\s+', '-', s.lower())"),
]


async def local_runner(command: str, cwd: Path, timeout: float):
    process = await asyncio.create_subprocess_shell(command, cwd=cwd, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout)
    except asyncio.TimeoutError:
        process.kill()
        return -1, "", "timeout"
    return process.returncode, output.decode("utf-8", "replace"), ""


def project(tmp_path: Path, name: str, bodies: list[str]) -> Path:
    root = tmp_path / name
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "funcs.py").write_text(HEADER + "\n\n" + "\n\n\n".join(bodies) + "\n")
    return root


def plan_all(root: Path, sentences: list[str], original: str | None) -> list[targets.Planned]:
    functions = targets.changed_functions(root, [("app/funcs.py", original)])
    planned = []
    for sentence in sentences:
        found = extract.requirements([("request", sentence)])
        assert found, f"no requirement read from {sentence!r}"
        planned += targets.plan(found, functions)
    return planned


def sweep(tmp_path: Path, name: str, bodies: list[str], sentences: list[str], original: str | None):
    root = project(tmp_path, name, bodies)
    planned = plan_all(root, sentences, original)
    assert all(not row.reason for row in planned), [(row.requirement.sentence, row.reason) for row in planned
                                                     if row.reason]
    return asyncio.run(run.execute(planned, root=root, work=tmp_path / f"work-{name}", python=sys.executable,
                                   runner=local_runner, max_s=180.0))


@pytest.fixture(scope="module")
def chosen():
    rng = random.Random(SEED)
    rows = list(SCENARIOS)
    rng.shuffle(rows)
    return [(kind, english if rng.random() < 0.5 else italian, right, wrong)
            for kind, english, italian, right, wrong in rows]


def test_every_kind_is_swept():
    kinds = {row[0] for row in SCENARIOS}
    assert kinds >= {"utc", "aware", "iso_date", "json", "range", "non_empty", "idempotent", "sorted", "unique",
                     "no_exception", "raises", "roundtrip", "performance", "deterministic", "pure", "not_none",
                     "returns_type", "format"}
    for kind, english, italian, _right, _wrong in SCENARIOS:      # both languages read as the same kind
        for sentence in (english, italian):
            assert kind in {r.kind for r in extract.requirements([("request", sentence)])}, (kind, sentence)


def test_wrong_versions_are_caught(tmp_path, chosen):
    checks = sweep(tmp_path, "wrong", [row[3] for row in chosen], [row[1] for row in chosen], None)
    by_sentence: dict[str, list] = {}
    for check in checks:
        by_sentence.setdefault(check.requirement, []).append(check)
    missed = [(sentence, [(c.kind, c.status, str(c.reason)) for c in found]) for sentence, found in by_sentence.items()
              if not any(c.status == FAILED for c in found)]
    assert not missed, missed
    for check in checks:
        if check.status == FAILED:
            assert check.counterexample and check.detail and check.blocking        # named: blocking
            assert check.function in check.fix_line() and "This was run" in check.fix_line()


def test_correct_versions_pass_and_are_proven_red_to_green(tmp_path, chosen):
    wrong_module = HEADER + "\n\n" + "\n\n\n".join(row[3] for row in chosen) + "\n"
    checks = sweep(tmp_path, "right", [row[2] for row in chosen], [row[1] for row in chosen], wrong_module)
    failing = [(c.requirement, c.kind, c.status, str(c.reason)) for c in checks if c.status != PASSED]
    assert not failing, failing
    not_proven = [(c.requirement, c.kind, c.before) for c in checks if not c.proven]
    assert not not_proven, not_proven                          # the wrong original failed, the correct code holds
