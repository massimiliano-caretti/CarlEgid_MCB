"""
scripts/dev/strip_planning_codes.py on the dashed plan codes (AR-3, TM-5, CN-1): they leave comments and docstrings
like the other families (also in the science code), the code stays byte for byte (the safety check still passes), and
look-alike notation (GPL-3, SHA-256, ICD-10, PCL-5, DSM-5, CAR-3) is never touched.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT / "scripts" / "dev" / "strip_planning_codes.py"


def _strip():
    spec = importlib.util.spec_from_file_location("script_strip_planning_codes_dashed", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_dashed_codes_leave_comments():
    strip = _strip()
    cases = {
        "# the dict validated is the dict run (AR-3)": "# the dict validated is the dict run",
        "# run() reads any other value as \"all\" (TM-5: no enum that would refuse it)":
            "# run() reads any other value as \"all\" (no enum that would refuse it)",
        "# the schema refuses nothing (TM-5); each one is described":
            "# the schema refuses nothing; each one is described",
        "# the ONE normalised dict (AR-3) and expand_arguments (AR-5), so":
            "# the ONE normalised dict and expand_arguments, so",
        "# connectors come later (CN-1, CN-12)": "# connectors come later",
        "# Coverage of the inventories (TODO TM-6): the census": "# Coverage of the inventories: the census",
        "# The live tier belongs to the GPU campaign: TODO.md AR-33.": "# The live tier belongs to the GPU campaign.",
        "# AR-33 tier a: offline": "# tier a: offline",
    }
    for before, after in cases.items():
        assert strip.strip_codes(before) == after, before
        assert strip.strip_codes(before, strip.SCIENCE_RULES) == after, before


def test_look_alike_notation_is_kept():
    strip = _strip()
    for text in ("# GPL-3.0 or BSD-3-Clause, UTF-8, SHA-256", "# ICD-10 code, PCL-5 and DSM-5 scores, FAO-56",
                 "# CAR-3 and XTM-5 are part numbers", "# MCN-12 stays"):
        assert strip.strip_codes(text) == text
        assert strip.strip_codes(text, strip.SCIENCE_RULES) == text


def test_python_code_untouched_and_check_passes():
    strip = _strip()
    source = ('"""One invocation path (AR-5): the scheduler."""\n'
              'CODE = "AR-5 stays in a string"  # the dict (AR-3)\n'
              'def f():\n'
              '    """Docstring (TM-5)."""\n'
              '    return "CN-1"\n')
    new = strip.strip_python(source)
    assert new == ('"""One invocation path: the scheduler."""\n'
                   'CODE = "AR-5 stays in a string"  # the dict\n'
                   'def f():\n'
                   '    """Docstring."""\n'
                   '    return "CN-1"\n')
    assert strip.check(source, new, ".py")


def test_markdown_keeps_code_spans():
    strip = _strip()
    text = "Prose (AR-3) with `AR-3` kept and \"TM-5\" quoted.\n\n```\nCN-1: fenced\n```\n"
    new = strip.strip_markdown(text)
    assert new == "Prose with `AR-3` kept and \"TM-5\" quoted.\n\n```\nCN-1: fenced\n```\n"
    assert strip.check(text, new, ".md")


def test_plan_sub_items_leave_comments():
    """The sub-items of the improvement plans (I219-5, I218 P1-4, I217 M1) go like the other codes; I0 / I2 of physics stay."""
    strip = _strip()
    cases = {
        "# seconds of each awaited step of prepare (I219-5)": "# seconds of each awaited step of prepare",
        "Speed (I217 M1): difflib's ratio is quadratic-ish": "Speed: difflib's ratio is quadratic-ish",
        "# I218 P1-3: two DIFFERENT long answers": "# two DIFFERENT long answers",
        "# None: the media feature is off (I217 M2)": "# None: the media feature is off",
        "# on_demand (engine/integrations/mcp_on_demand.py, I217 M4 c)": "# on_demand (engine/integrations/mcp_on_demand.py)",
        "measured; I217 M1 h). Error": "measured). Error",
        "agent.trace_sample_every N (I219-17, the external report)": "agent.trace_sample_every N (the external report)",
        "# compared with the last request (\"prefix_break\", I218 P1-8 a): same chat":
            "# compared with the last request (\"prefix_break\"): same chat",
    }
    for text, expected in cases.items():
        assert strip.strip_codes(text) == expected, text
    for kept in ("# I0 = I2 * R / 2 (the current)", "# the intensity I2-I1 between the two"):
        assert strip.strip_codes(kept, strip.SCIENCE_RULES) == kept


def test_plan_and_todo_items_leave_comments():
    """P2-10, P1-9 22d, TODO item 83, TODO.md 3a and the launch plan's rules go; a P1-2 in science code stays."""
    strip = _strip()
    cases = {
        "# work_question_first (2026-10-25, P2-10 3b): in a coding chat":
            "# work_question_first (2026-10-25): in a coding chat",
        'own frame is "blind" (P1-9 22d: 43% of the logged stalls': 'own frame is "blind" (43% of the logged stalls',
        'Timed locks (P2-4, TODO item 83: "instrument first"): how': 'Timed locks ("instrument first"): how',
        "The CPU lane (TODO.md 3a / LAUNCH PLAN L2.2; server.light_lane, off by default): a":
            "The CPU lane (server.light_lane, off by default): a",
        "The results ledger (TODO.md LAUNCH PLAN rules L0.2): every result": "The results ledger: every result",
        "# the round would not fit the time left (P2-10)": "# the round would not fit the time left",
        "# timed by the worker (P1-7), in ns like Ollama": "# timed by the worker, in ns like Ollama",
    }
    for text, expected in cases.items():
        assert strip.strip_codes(text) == expected, text
    kept = "# I0 = P1-2 * x (the pressure difference)"
    assert strip.strip_codes(kept, strip.SCIENCE_RULES) == kept


def test_a_path_holding_a_code_stays_whole():
    strip = _strip()
    line = "# see docs/plans/R28.5-notes.md for the sheet"
    assert strip.strip_codes(line) == line                   # never "docs/plans.5-notes.md"
    assert strip.strip_codes("# done, PD25.") == "# done."
