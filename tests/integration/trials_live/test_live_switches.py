"""
The measurements of three default-off switches whose effect needs no model (scripts/trials/trial_switch_checks.py),
each with the switch off and on, on real files, real commands and the real services (in-process, no engine started).
Each test writes its numbers into the trial's report (CARLEGID_TRIAL_STANDIN "report", one JSON per switch); the
verdict (adopt / keep_off) is the trial module's.

  interface.notify_interrupted_turns   turns and jobs cut by a stop, recovered at the next start: notifications sent
                                       (one per interrupted TURN, none for a job, none when nothing was cut)
  python.drop_elsewhere                the coding tools of projects in five shapes (Python, JavaScript, Rust, mixed,
                                       new): what is dropped and the schema bytes it saves; Python / mixed / new unchanged
  agent.verified_results_retry_exec    a flaky test (fails once, then passes) and a broken one, run for real with
                                       run_shell's arguments repeated identically, as a model does: recovered runs,
                                       extra runs, their seconds; a read-only tool and a coding turn unchanged
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace


def _report(standin: dict, switch: str, numbers: dict) -> None:
    path = Path(standin["report"]).with_name(f"switch_{switch}.json")
    path.write_text(json.dumps(numbers, indent=1), encoding="utf-8")


def test_notify_interrupted_turns(standin, services):
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.runs import turn_journal as tj

    runner = ChatRunner(services)
    sent: list[tuple] = []
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(notify=lambda *args: sent.append(args)))
    rows = {}
    for enabled in (False, True):
        services.settings.interface.notify_interrupted_turns = enabled
        before = len(sent)
        tj.recover_interrupted_work(services, runner.journal)             # nothing was cut
        quiet = len(sent) - before
        chats = [services.conversations.create_conversation() for _ in range(2)]
        for chat in chats:
            runner.journal.begin(chat["id"], None, {"model": "trial"})
        job_chat = services.conversations.create_conversation()
        runner.journal.record_job(f"job-{enabled}", job_chat["id"], None, "extend")
        runner.journal._live.clear()                                       # the process "dies"
        before = len(sent)
        tj.recover_interrupted_work(services, runner.journal)
        new = sent[before:]
        rows["on" if enabled else "off"] = {
            "interrupted_turns": len(chats), "interrupted_jobs": 1, "notifications": len(new),
            "notified_chats": sorted(str(args[3]) for args in new), "turn_chats": sorted(c["id"] for c in chats),
            "notifications_when_nothing_was_cut": quiet}
    _report(standin, "interface.notify_interrupted_turns", rows)
    assert rows["off"]["notifications"] == 0


def _project(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_python_drop_elsewhere(standin, services, tmp_path):
    from engine.coding import language_packs

    shapes = {
        "python": {"calc.py": "def add(a, b):\n    return a + b\n", "tests/test_calc.py": "def test_add():\n    pass\n"},
        "javascript": {"package.json": "{}", "index.js": "module.exports = 1;\n"},
        "rust": {"Cargo.toml": "[package]\nname = 'x'\nversion = '0.1.0'\n", "src/main.rs": "fn main() {}\n"},
        "mixed": {"package.json": "{}", "web.js": "1;\n", "tools/build.py": "print('build')\n",
                  "pyproject.toml": "[project]\nname = 'tools'\n"},
        "new": {"README.md": "# new\n"},
    }
    roots = {name: _project(tmp_path / name, files) for name, files in shapes.items()}
    sizes = {}
    for tool in ("lookup_api", "install_package"):
        found = services.tools.get(tool)
        sizes[tool] = len(json.dumps(found.schema(), ensure_ascii=False)) if found is not None else 0
    rows: dict[str, dict] = {}
    for enabled in (False, True):
        services.settings.python.drop_elsewhere = enabled
        language_packs._chats.clear()
        arm = {}
        for name, root in roots.items():
            chat = f"trial-{name}-{enabled}"
            asyncio.run(language_packs.for_chat(services, chat, root))
            dropped = list(language_packs.chat_pack(chat).dropped)
            arm[name] = {"dropped": dropped, "schema_bytes_saved": sum(sizes.get(tool, 0) for tool in dropped)}
        rows["on" if enabled else "off"] = arm
    language_packs._chats.clear()
    _report(standin, "python.drop_elsewhere", {"schema_bytes": sizes, **rows})
    assert all(not row["dropped"] for row in rows["off"].values())


FLAKY = ("import pathlib, sys\np = pathlib.Path(sys.argv[1])\nn = int(p.read_text() or 0) + 1 if p.exists() else 1\n"
         "p.write_text(str(n))\nsys.exit(0 if n % 2 == 0 else 1)\n")
BROKEN = "import sys\nsys.exit(1)\n"


def _loop(enabled: bool, coding: bool = False):
    trace = SimpleNamespace(event=lambda *a, **k: None)
    agent = SimpleNamespace(verified_results=True, verified_results_retry_exec=enabled)
    return SimpleNamespace(_config=SimpleNamespace(coding=coding, stream_to_user=True), _trace=trace, _tools={},
                           _hidden_tools={}, _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)))


def _attempts(loop, call: dict, command: list[str], tries: int = 3) -> dict:
    """A model that sends the same call again after a failure, at most `tries` times: what really ran."""
    from engine.agents.loop import result_checks as rc
    from engine.tools.framework.base import ToolResult

    ran, seconds, passed = 0, 0.0, False
    for _ in range(tries):
        refusal = rc.repeated(loop, call)
        if refusal is not None:
            continue
        started = time.perf_counter()
        done = subprocess.run(command, capture_output=True, text=True, timeout=60)
        seconds += time.perf_counter() - started
        ran += 1
        rc.after_call(loop, call, ToolResult(done.stdout + done.stderr or f"exit {done.returncode}",
                                             ok=done.returncode == 0), False)
        if done.returncode == 0:
            passed = True
            break
    return {"ran": ran, "passed": passed, "seconds": round(seconds, 3)}


def test_verified_results_retry_exec(standin, tmp_path):
    from engine.agents.loop import result_checks as rc
    from engine.tools.framework.base import ToolResult

    flaky, broken = tmp_path / "flaky.py", tmp_path / "broken.py"
    flaky.write_text(FLAKY, encoding="utf-8")
    broken.write_text(BROKEN, encoding="utf-8")
    rows: dict[str, dict] = {}
    for enabled in (False, True):
        arm = {"flaky": [], "broken": []}
        for number in range(5):
            counter = tmp_path / f"count-{enabled}-{number}"
            call = {"name": "run_shell", "arguments": {"command": f"python flaky.py {counter.name}"}}
            arm["flaky"].append(_attempts(_loop(enabled), call, [sys.executable, str(flaky), str(counter)]))
            call = {"name": "run_shell", "arguments": {"command": f"python broken.py {number}"}}
            arm["broken"].append(_attempts(_loop(enabled), call, [sys.executable, str(broken)]))
        read_loop = _loop(enabled)
        read = {"name": "read_file", "arguments": {"path": "/w/x.png"}}
        rc.after_call(read_loop, read, ToolResult("ERROR: binary file", ok=False), False)
        arm["read_only_refused"] = rc.repeated(read_loop, read) is not None
        coding = _loop(enabled, coding=True)
        rc.after_call(coding, {"name": "run_shell", "arguments": {"command": "x"}}, ToolResult("fail", ok=False), False)
        arm["coding_turn_unchanged"] = rc.repeated(coding, {"name": "run_shell", "arguments": {"command": "x"}}) is None
        rows["on" if enabled else "off"] = {
            "flaky_recovered": sum(1 for row in arm["flaky"] if row["passed"]), "flaky_cases": len(arm["flaky"]),
            "broken_runs": sum(row["ran"] for row in arm["broken"]), "broken_cases": len(arm["broken"]),
            "broken_seconds": round(sum(row["seconds"] for row in arm["broken"]), 3),
            "read_only_refused": arm["read_only_refused"], "coding_turn_unchanged": arm["coding_turn_unchanged"]}
    _report(standin, "agent.verified_results_retry_exec", rows)
    assert rows["off"]["flaky_recovered"] == 0
