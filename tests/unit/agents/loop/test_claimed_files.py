"""
engine/agents/loop/claimed_files.py: the correction for a file named as made that exists nowhere is logged as a
"final_rewrite" trace event, so the rewrites of real use count it (scripts/bench/profile_runs.py --rewrites); a loop
without a trace still gets its correction.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import claimed_files


def test_the_correction_is_logged_with_the_other_rewrites():
    events = []
    loop = SimpleNamespace(_ctx=SimpleNamespace(language="en"),
                           _trace=SimpleNamespace(event=lambda *a, **k: events.append((a, k))))
    text = claimed_files.correction(loop, ["report.pdf"])
    assert "report.pdf" in text
    assert events == [(("final_rewrite", claimed_files.REASON), {"problem": True})]
    assert "report.pdf" in claimed_files.correction(SimpleNamespace(_ctx=None), ["report.pdf"])
