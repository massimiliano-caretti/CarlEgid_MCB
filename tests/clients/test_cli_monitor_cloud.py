"""
`carlegid monitor`'s CLOUD line (integrations/cli/carlegid_cli/monitor_view.py, PC-2.1): nothing while the engine sends
no `cloud` part (the cloud step is off, or an older engine), else the model, today's spend of the daily budget, the
calls, and why it would not run now; never leaves this computer said first; an engine's text cannot drive the terminal.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli.monitor_view import ASCII, UNICODE, render  # noqa: E402
from tests.clients.test_cli_monitor import cells, full_snapshot, options, text  # noqa: E402

CLOUD = {"model": "claude-x@anthropic", "usable": True, "problem": "", "currency": "USD", "budget": 2.0,
         "never_leaves": False, "spent": 0.42, "calls": 3}


def test_nothing_while_the_engine_sends_no_cloud_part():
    assert "CLOUD" not in text(full_snapshot()) and "CLOUD" not in text(full_snapshot(cloud=None))


def test_the_line_says_the_model_the_spend_and_why_it_would_not_run():
    screen = text(full_snapshot(cloud=CLOUD))
    line = next(row for row in screen.splitlines() if row.startswith("CLOUD"))
    assert "claude-x@anthropic" in line and "today 0.42 of 2.00 USD" in line and "3 calls" in line
    assert "would not run" not in line and "nothing leaves" not in line
    used = text(full_snapshot(cloud={**CLOUD, "usable": False, "problem": "budget_used", "spent": 2.0}))
    assert "today 2.00 of 2.00 USD" in used and "would not run now: budget_used" in used
    local = text(full_snapshot(cloud={**CLOUD, "never_leaves": True, "problem": "never_leaves"}))
    assert "nothing leaves this computer" in local and "would not run now" not in local
    assert "no cloud model" in text(full_snapshot(cloud={**CLOUD, "model": ""}))


def test_the_line_fits_every_width_and_carries_no_escape():
    snapshot = full_snapshot(cloud={**CLOUD, "model": "evil\033[2Jmodel", "currency": "U\033]0;x\007SD"})
    for glyphs in (UNICODE, ASCII):
        for width in (1, 10, 40, 80, 140):
            lines = render(snapshot, width, None, options(glyphs=glyphs), error="")
            assert all(cells(line) <= max(1, width - 1) for line in lines)
            assert not any("\033[2J" in line or "\033]0" in line for line in lines)
