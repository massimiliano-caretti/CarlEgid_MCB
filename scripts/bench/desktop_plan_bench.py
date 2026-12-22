"""
DESK-11: the streaming planner's overlap, measured. A fake streaming model writes a ```desk plan line by line (a
fixed pause per line, as a local model writes about 10 tokens per step), and the REAL desktop path runs it
(plan_turn.Relay -> plan_run.Runner -> plan_desktop.DesktopDriver -> the chat's desktop session, the gate, the
journal) on demo.py's in-memory fixture app, whose every element action costs `--app-ms` (a slow program). Two arms,
alternated, the same plan:

  overlap      each step runs as soon as its line is complete (what CarlEgid does)
  sequential   the whole reply is written first, then the steps run (a planner that waits for the reply)

Measured from the first token to the plan's verified end; plus how long before the reply's end the first input
began. Nothing real is touched: no display, no reader program, no model, the journal in a temporary folder.

    python scripts/bench/desktop_plan_bench.py [--repeats 10] [--line-ms 150,400] [--app-ms 40] [--out FILE]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

PLAN = ["Ecco il piano:", "```desk", 'type "fattura marzo" into "Search"', 'click "Send" -> "Sent: 1"',
        'expect "Sent: 1"', "done", "```"]


def _fixture(app_ms: float):
    from engine.tools.desktop import demo

    class MailApp(demo.FixtureApp):
        def record(self, node: dict) -> dict:
            record = super().record(node)
            if node["name"] == "Ready" and self.sent:
                record["name"] = f"Sent: {self.sent}"
            return record

    class SlowReader(demo.FixtureReader):
        def call(self, request: dict) -> dict:
            if request.get("op") == "act":
                time.sleep(app_ms / 1000)                  # the program takes its time (in the reader's thread)
            return super().call(request)

    app = MailApp()
    reader = SlowReader(app)
    return app, reader, demo._resolver(reader)


def _context(folder: Path, chat: str):
    async def allow(*_args, **_kwargs):
        return True

    async def confirm(chat_id, tool, arguments, summary, preview, emit):
        from engine.tools.desktop import confirm as desktop_confirm

        card = next(card for card in desktop_confirm.BROKER.cards.values() if card.state == desktop_confirm.PENDING)
        card.approver = desktop_confirm.Approver(desktop_confirm.LOCAL_OWNER, local=True, via="interface")
        return "confirmed"

    async def emit(_event):
        return None
    section = SimpleNamespace(enabled=True, streaming_planner=True, session_minutes=5, claim_wait_s=0,
                              confirm_seconds=30, watchdog_s=0, double_escape=False, direct_control=False,
                              ask_per_app=False, plan_attempts=3, plan_seconds=180)
    settings = SimpleNamespace(desktop_agent=section, paths=SimpleNamespace(data_dir=folder))
    permissions = SimpleNamespace(request=allow, confirm_destructive=confirm)
    services = SimpleNamespace(settings=settings, permissions=permissions)
    return SimpleNamespace(conversation_id=chat, services=services, emit=emit, interactive=True, restricted=False,
                           computer_access=True, delegation_depth=0, agent_label=None, user_updates=None)


async def _one(overlap: bool, line_ms: float, app_ms: float, folder: Path, number: int) -> dict:
    from engine.tools.desktop import chat_desktop, chat_mode, plan_run, plan_turn, targets
    from engine.tools.desktop import session as desk

    app, reader, resolver = _fixture(app_ms)
    targets.shared = lambda: resolver
    chat_desktop.ENV = {"DISPLAY": ":carlegid-plan-bench"}
    from engine.tools.desktop.platforms import choose, fakes

    choose.install(fakes.PLATFORMS["linux-x11"].make())        # a simulated desktop: background offered (DESK-15)
    chat = f"bench-{number}-{overlap}"
    context = _context(folder, chat)
    desk.set_chat(chat, True)
    chat_mode.set_mode(chat, "background", context.services.settings.desktop_agent)
    relay = plan_turn.Relay(context, plan_run.TurnPlan(), overlap=overlap)
    began = time.monotonic()
    for line in PLAN:
        await asyncio.sleep(line_ms / 1000)
        relay.feed(line + "\n")
    written = time.monotonic()
    run = await relay.finish()
    ended = time.monotonic()
    desk.stop_all("bench")
    desk._LEASES.clear()
    return {"arm": "overlap" if overlap else "sequential", "line_ms": line_ms, "app_ms": app_ms, "end": run.end,
            "sent": app.sent, "total_ms": round((ended - began) * 1000, 1),
            "after_reply_ms": round((ended - written) * 1000, 1), "first_input_before_end_ms": plan_run.overlap_ms(run),
            "steps": [[result.step.words(), result.status, result.ms] for result in run.results]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DESK-11 streaming planner: overlap against sequential.")
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--line-ms", default="150,400")
    parser.add_argument("--app-ms", type=float, default=40.0)
    parser.add_argument("--out", default="")
    options = parser.parse_args(argv)
    folder = Path(tempfile.mkdtemp(prefix="carlegid_plan_bench_"))
    rows = []
    try:
        for line_ms in (float(value) for value in options.line_ms.split(",")):
            for number in range(options.repeats):
                for overlap in ((True, False) if number % 2 == 0 else (False, True)):   # alternated
                    rows.append(asyncio.run(_one(overlap, line_ms, options.app_ms, folder, number)))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if options.out:
        Path(options.out).parent.mkdir(parents=True, exist_ok=True)
        Path(options.out).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    for line_ms in sorted({row["line_ms"] for row in rows}):
        arm = {name: [row for row in rows if row["line_ms"] == line_ms and row["arm"] == name]
               for name in ("overlap", "sequential")}
        median = {name: statistics.median(row["total_ms"] for row in found) for name, found in arm.items()}
        after = {name: statistics.median(row["after_reply_ms"] for row in found) for name, found in arm.items()}
        ends = {row["end"] for found in arm.values() for row in found}
        print(f"line {line_ms:g} ms, app {options.app_ms:g} ms: total p50 overlap {median['overlap']:.1f} ms, "
              f"sequential {median['sequential']:.1f} ms (gain {median['sequential'] - median['overlap']:.1f} ms); "
              f"after the reply's end p50 {after['overlap']:.1f} / {after['sequential']:.1f} ms; ends {sorted(ends)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
