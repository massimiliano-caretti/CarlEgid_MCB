"""
GRK-02 in the terminal: `carlegid delivery tour` prints the tour of the change as a compact text tree (every step with
its hunks and the tests covering it), `--group N` adds exactly that step's diff, a superseded tour says so, and
`delivery show` points to the tour when the turn has one. Fake engine client: nothing runs.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli import delivery  # noqa: E402
from carlegid_cli.arguments import build_parser  # noqa: E402
from tests.clients.test_cli_delivery import DELIVERY  # noqa: E402
from tests.interface.test_delivery_tour_interface import TOUR  # noqa: E402


class Engine:
    def __init__(self, cards):
        self.cards = cards

    def get(self, path):
        if path == "/api/runs/chat-1":
            return [{"id": "run-2"}]
        return {"run": {"id": "run-2", "request": "add the tax"}, "delivery": DELIVERY, "cards": self.cards,
                "report": {"tour": TOUR}}


def run(engine, *argv):
    out, err = io.StringIO(), io.StringIO()
    code = delivery.cmd_delivery(engine, build_parser().parse_args(["delivery", *argv, "--chat", "chat-1"]), out, err)
    return code, out.getvalue(), err.getvalue()


def test_tour_prints_a_tree_and_a_group_opens_its_own_diff():
    code, out, _ = run(Engine([]), "tour")
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "Tour of the change: 2 steps · base 1111111a -> head 2222222b"
    assert lines[1].startswith("1 g1  pkg/core.py and 1 linked file") and "1 failing" in lines[1]
    assert "  ├ pkg/core.py:1-2  compute_total  +1 -1" in lines and "  └ tests: ✗ tests/test_core.py" in lines
    assert "  └ tests: none covers these files" in lines and "+++ b/pkg/core.py" not in out
    code, out, _ = run(Engine([]), "tour", "--group", "2")
    assert code == 0 and "README.md:1-3" in out and "+Tax" in out and "pkg/core.py" not in out
    assert "no step g9" in run(Engine([]), "tour", "--group", "g9")[1]


def test_the_card_copy_wins_and_says_superseded():
    card = {"kind": "delivery_report", "tour": {**TOUR, "superseded_by": {"id": "tour-2", "head": "3333333cccc"}}}
    out = run(Engine([card]), "tour")[1]
    assert "! A newer delivery replaced this tour (head 3333333c)" in out
    assert "carlegid delivery tour --chat chat-1" in run(Engine([]), "show")[1]


def test_no_tour_is_an_error_that_names_the_setting():
    class Plain(Engine):
        def get(self, path):
            view = super().get(path)
            return {**view, "report": {}} if isinstance(view, dict) else view

    code, _, err = run(Plain([]), "tour")
    assert code == 1 and "agent.delivery_tour" in err
