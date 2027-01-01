"""The chat archive index bench (bench/latency/archive_index.py, PERF-8): fixed corpora, and it runs end to end."""

from __future__ import annotations

import json

from bench.latency import archive_index


def test_the_corpora_are_the_same_every_time_and_hold_code_prose_and_unicode():
    for kind in ("code", "prose", "mixed"):
        first, again = archive_index.corpus(kind, 12), archive_index.corpus(kind, 12)
        assert first == again and len(first) == 12
    prose = "".join(archive_index.corpus("prose", 40))
    assert any(ord(character) > 0x3000 for character in prose) and "perché" in prose.lower()
    assert all(chunk.startswith("read_file engine/") for chunk in archive_index.corpus("code", 5))


def test_a_small_run_reports_every_timing(tmp_path):
    out = tmp_path / "bench.json"
    report = archive_index.main(["--repeat", "1", "--chunks", "8", "--corpus", "mixed", "--json", str(out)])
    timings = report["corpora"]["mixed"]
    assert set(timings) >= {"tokenize", "build", "first_search", "warm_search", "chunks", "chars"}
    assert timings["chunks"] == 8 and timings["build"]["median_ms"] > 0
    assert json.loads(out.read_text(encoding="utf-8"))["tokenizer"] == report["tokenizer"]
