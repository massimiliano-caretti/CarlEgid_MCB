"""
PERF1: no engine child is started on the event loop's thread outside engine/core/platform/spawn.py. Under uvloop
asyncio.create_subprocess_exec / _shell (and loop.subprocess_exec / _shell) fork the whole engine on the loop (17 ms
at 0.3 GB, 58 ms at 2 GB, 247-451 ms in the log under load); a subprocess.run / Popen / check_output, os.system /
popen or os.posix_spawn written directly in an async function holds the loop for the whole fork (and run() for the
whole program). spawn.start / spawn.start_shell start the child from a worker thread; synchronous helpers go through
asyncio.to_thread (engine/core/platform/probes.run_quick).

ALLOWED is the ratchet: it only shrinks. A file listed there with fewer starts than its number must be lowered (or
removed), and a start not listed fails.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
ENGINE = ROOT / "engine"
HELPER = "engine/core/platform/spawn.py"
LOOP_STARTS = {"create_subprocess_exec", "create_subprocess_shell", "subprocess_exec", "subprocess_shell"}
BLOCKING = {("subprocess", "Popen"), ("subprocess", "run"), ("subprocess", "call"), ("subprocess", "check_call"),
            ("subprocess", "check_output"), ("subprocess", "getoutput"), ("subprocess", "getstatusoutput"),
            ("os", "system"), ("os", "popen"), ("os", "posix_spawn"), ("os", "posix_spawnp"), ("os", "fork"),
            ("pty", "spawn"), ("pty", "fork")}
# file -> starts on the loop still allowed there (none left on 2026-12-10, WP-2: the last 29 moved to spawn.start)
ALLOWED: dict[str, int] = {}


def _aliases(tree: ast.AST) -> dict[str, str]:
    """The local names of the modules and functions that start children: `import subprocess as sp`,
    `from subprocess import run`, `from asyncio import create_subprocess_exec`."""
    names = {"subprocess": "subprocess", "os": "os", "pty": "pty", "asyncio": "asyncio"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in ("subprocess", "os", "pty", "asyncio"):
                    names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module in ("subprocess", "os", "pty", "asyncio"):
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _dotted(node: ast.expr, names: dict[str, str]) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ".".join(reversed(parts))          # a call on an expression: only its attribute chain
    return ".".join([names.get(node.id, node.id), *reversed(parts)])


class _Starts(ast.NodeVisitor):
    """The child starts of one module: every asyncio loop start, and the blocking starts written in an async def
    (a nested def or lambda is not the loop's: it is handed to a thread)."""

    def __init__(self, names: dict[str, str]):
        self.names, self.scopes, self.found = names, [False], []

    def _scope(self, node: ast.AST, is_async: bool) -> None:
        self.scopes.append(is_async)
        self.generic_visit(node)
        self.scopes.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._scope(node, True)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._scope(node, False)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._scope(node, False)

    def visit_Call(self, node: ast.Call) -> None:
        name = _dotted(node.func, self.names)
        if name.rpartition(".")[2] in LOOP_STARTS:
            self.found.append((node.lineno, name))
        elif self.scopes[-1] and tuple(name.split(".")[-2:]) in BLOCKING:
            self.found.append((node.lineno, name))
        self.generic_visit(node)


def starts(source: str) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    visitor = _Starts(_aliases(tree))
    visitor.visit(tree)
    return visitor.found


def loop_starts(root: Path = ENGINE) -> dict[str, list[str]]:
    found = {}
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root.parent).as_posix()
        if relative != HELPER and (hits := starts(path.read_text(encoding="utf-8"))):
            found[relative] = [f"{line}: {name}" for line, name in hits]
    return found


def test_no_child_is_started_on_the_event_loop_outside_spawn():
    found = loop_starts()
    new = {path: hits for path, hits in found.items() if len(hits) > ALLOWED.get(path, 0)}
    assert not new, f"start these children with engine/core/platform/spawn.start / start_shell (PERF1): {new}"
    fallen = {path: f"{allowed} -> {len(found.get(path, []))}" for path, allowed in ALLOWED.items()
              if len(found.get(path, [])) < allowed}
    assert not fallen, f"fewer starts on the loop now: lower ALLOWED ({fallen})"


def test_the_scan_sees_every_spelling_and_leaves_threads_alone():
    source = '''
import asyncio, subprocess as sp
from subprocess import run
from asyncio import create_subprocess_shell as shell

async def bad(loop):
    await asyncio.create_subprocess_exec("a")
    await shell("b")
    await loop.subprocess_exec(object, "c")
    sp.Popen(["d"])
    run(["e"])

async def fine():
    await asyncio.to_thread(run, ["f"])
    await asyncio.to_thread(lambda: sp.check_output(["g"]))

    def helper():
        return sp.run(["h"])
    return helper

def sync_only():
    return subprocess.run(["i"])
'''
    assert [name for _, name in starts(source)] == ["asyncio.create_subprocess_exec",
                                                     "asyncio.create_subprocess_shell", "loop.subprocess_exec",
                                                     "subprocess.Popen", "subprocess.run"]
    assert Counter(name.split(".")[0] for _, name in starts(source))["subprocess"] == 2
