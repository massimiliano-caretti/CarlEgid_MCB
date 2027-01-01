"""
The engine modules a first chat turn imports after the start-up, for engine/app/turn_warm_up.py (TODO_LIST L2.2): the
engine of bench/latency/engine_overhead.py (isolated settings as shipped, a scripted model, the routes' modules
imported as in the running engine), the background start-up run WITHOUT the turn-path warm-up, then a light chat turn
(CHAT_TURN_MODULES) and a coding turn on a project (CODING_TURN_MODULES: what it adds). Prints both tuples as Python
source in import order, to paste into engine/app/turn_warm_up.py when the turn path changes.

    python bench/latency/turn_modules.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bench.latency import engine_overhead as harness  # noqa: E402

WIDTH = 116


def engine_modules(names: list[str]) -> list[str]:
    """The engine's own modules among `names`, in order: no route module (create_app imports those at start-up)."""
    return [name for name in names if name.startswith("engine.") and not name.startswith("engine.api.")]


def as_tuple(name: str, modules: list[str], comment: str) -> str:
    """`NAME = (...)` with the names packed on lines of at most WIDTH characters."""
    lines, line = [f"# {comment}", f"{name} = ("], "   "
    for module in modules:
        item = f' "{module}",'
        if len(line) + len(item) > WIDTH:
            lines.append(line)
            line = "   "
        line += item
    if line.strip():
        lines.append(line)
    lines.append(")")
    return "\n".join(lines)


async def collect(services, workspace: Path) -> tuple[list[str], list[str]]:
    from engine.agents.chat.runner import ChatRunner
    from engine.app.warm_up import background_startup

    model = harness.offline_model(services)
    runner = ChatRunner(services)
    services.settings.performance.warm_turn_path = False      # what the turns import by themselves
    await background_startup(services)
    heartbeat = harness.Heartbeat()
    heartbeat.start()
    lists = []
    for name in ("light", "tools"):
        chat_id = harness.make_chat(name, services, 0, workspace)
        before = list(sys.modules)
        message, scripts = harness.turn_script(name, 0)
        await harness.one_turn(runner, model, heartbeat, chat_id, message, scripts, None)
        known = set(before)
        lists.append(engine_modules([module for module in sys.modules if module not in known]))
    await heartbeat.stop()
    return lists[0], lists[1]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="carlegid_turn_modules_") as folder:
        services = harness.isolated_services(Path(folder) / "engine")
        workspace = Path(folder) / "project"
        workspace.mkdir()
        (workspace / "notes.txt").write_text("hello\n", encoding="utf-8")
        chat, coding = asyncio.run(collect(services, workspace))
        services.database.close()
    print(as_tuple("CHAT_TURN_MODULES", chat, f"{len(chat)} modules: a light chat turn"))
    print()
    print(as_tuple("CODING_TURN_MODULES", coding, f"{len(coding)} modules: what a coding turn on a project adds"))
    sys.stdout.flush()
    os._exit(0)                # the engine's daemon threads are not waited for


if __name__ == "__main__":
    sys.exit(main())
