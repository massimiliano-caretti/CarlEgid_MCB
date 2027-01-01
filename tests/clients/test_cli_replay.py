"""
SG-4 in the terminal: `carlegid replay run / pin / cases / suite` on a fake engine client (the routes and the replay
itself are tested in tests/unit/agents/replay). A script cannot answer dialogs: the policy defaults to the original
turn's outcomes; exit code 3 on a worse replay or a suite with a regression.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli import replay  # noqa: E402
from carlegid_cli.arguments import build_parser  # noqa: E402

RECORD = {"id": "rp1", "status": "done", "conversation_id": "new", "notes": ["earlier_messages"],
          "permissions": [{"tool": "deploy", "decision": "deny", "reason": "new_denied"}], "errors": [],
          "comparison": {"verdict": "worse", "cost": "same", "dimensions": [
              {"dimension": "answer", "verdict": "worse", "before": 12, "after": 3, "by": "model"},
              {"dimension": "visual", "verdict": "not_comparable", "before": None, "after": None, "by": "code"}]}}
SUITE = {"id": "s1", "status": "done", "report": {
    "cases": 2, "verified": 1, "failed": 1, "regressions": ["c2"], "seconds": 1800, "verified_per_hour": 2.0,
    "per_case": [{"case_id": "c1", "title": "Goldfish", "seconds": 900, "passed": True, "verified": True,
                  "regression": False, "verdict": "same"},
                 {"case_id": "c2", "title": "Horse", "seconds": 900, "passed": False, "verified": False,
                  "regression": True, "verdict": "worse"}]}}


class FakeEngine:
    def __init__(self):
        self.calls: list[tuple] = []

    def get(self, path):
        self.calls.append(("GET", path))
        if path.startswith("/api/conversations/"):
            return {"messages": [{"id": "m1"}, {"id": "m2"}]}
        return {"cases": [{"id": "c1", "expect": "not_worse", "title": "Goldfish"}], "last": {"c1": {"verified": True}}}

    def post(self, path, body=None):
        self.calls.append(("POST", path, body))
        return {"cases": [{"id": "c1"}], "last": {}}

    def request(self, method, path, body=None, timeout=30):
        self.calls.append((method, path, body, timeout))
        return SUITE if path == "/api/replay/suite" else RECORD


def run(engine, *argv):
    out, err = io.StringIO(), io.StringIO()
    args = build_parser().parse_args(["replay", *argv])
    return replay.cmd_replay(engine, args, out, err), out.getvalue(), err.getvalue()


def test_run_waits_for_the_comparison_and_exits_3_when_worse():
    engine = FakeEngine()
    code, out, _ = run(engine, "run", "--chat", "old chat")
    assert code == replay.EXIT_REGRESSION
    assert engine.calls[-1] == ("POST", "/api/chat/old%20chat/turns/m2/replay",
                                {"policy": "same_as_original", "allow_irreversible": False, "judge": True,
                                 "wait": True}, None)
    assert "quality: worse   cost: same" in out and "answer       worse (model)  12 -> 3" in out
    assert "permission deploy: deny (new_denied)" in out and "note: earlier_messages" in out


def test_pin_cases_and_the_suite_report():
    engine = FakeEngine()
    assert run(engine, "pin", "--chat", "c", "--message", "m1", "--expect", "same")[0] == replay.EXIT_OK
    assert ("POST", "/api/chat/c/turns/m1/pin", {"expect": "same", "note": ""}) in engine.calls
    code, out, _ = run(engine, "cases")
    assert code == 0 and "c1  not_worse  ok" in out
    code, out, _ = run(engine, "suite", "--no-judge")
    assert code == replay.EXIT_REGRESSION
    assert "verified correct solutions per hour: 2.0 (1800 s in all)" in out
    assert "REGRESSION" in out and "Horse" in out and "1 regressions" in out
    assert engine.calls[-1][2]["judge"] is False and engine.calls[-1][2]["policy"] == "same_as_original"
    code, _, err = run(engine, "unpin")
    assert code == replay.EXIT_ERROR and "case id" in err
