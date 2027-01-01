"""
Proofs: one executable test per scenario of each need, failing until someone writes the real check.

    tests/blueprints/test_bp_<slug>.py
        def test_n03_c2_<words of its then>():
            (docstring) need: N-03 (case 2) -- given ...; when ...; then ...
            pytest.fail("...")

A skeleton is added only for a scenario that has no proof anywhere in the project (trace.py finds them by name), and
never over an existing function: the file grows, it is never rewritten. `run` executes the chosen proofs with pytest
(one process, a JUnit report read back), and `settle` records, for each need whose proofs ALL passed, its digest and
the digests of the files that serve it (trace.snapshot): that record is what drift is measured against. A need whose
proofs did not all pass loses its settlement. Nothing else marks a need done.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.blueprint import store, trace as tracing
from engine.coding.blueprint.model import Blueprint, Need, Scenario
from engine.core.atomic_write import atomic_write

TESTS_DIR = ".carlegid/proofs"          # a hidden folder: the project's own test runs never collect a skeleton
RUN_TIMEOUT_S = 600
HEADER = ('"""Proofs of the blueprint {slug}: one test per scenario of each need. Generated as failing skeletons;\n'
          'replace each pytest.fail with the real check (the name ties the test to its need: keep it)."""\n\n'
          'import pytest\n')


def file_of(slug: str, tests_dir: str = TESTS_DIR) -> str:
    return f"{tests_dir.rstrip('/')}/test_bp_{slug.replace('-', '_')}.py"


def test_name(need: Need, case: int, scenario: Scenario) -> str:
    words = re.sub(r"[^a-z0-9]+", "_", (scenario.then or need.text).lower()).strip("_")
    number = need.id.split("-", 1)[1]
    return f"test_n{number}_c{case}_{words[:40].rstrip('_')}".rstrip("_")


def _body(need: Need, case: int, scenario: Scenario, name: str) -> str:
    said = "; ".join(f"{label} {text}" for label, text in (("given", scenario.given), ("when", scenario.when),
                                                            ("then", scenario.then)) if text)
    said = said.replace('"""', "'''").replace("\\", "/")
    return (f"\n\ndef {name}():\n"
            f'    """need: {need.id} (case {case}) -- {said}"""\n'
            f'    pytest.fail("proof of {need.id} case {case} not written yet")\n')


@dataclass
class Skeletons:
    path: str
    added: list[str] = field(default_factory=list)
    present: list[str] = field(default_factory=list)       # scenarios already proved somewhere: left alone


def skeletons(project: Path | str, blueprint: Blueprint, trace: tracing.TraceIndex | None = None,
              tests_dir: str = TESTS_DIR) -> Skeletons:
    root = Path(project)
    view = (trace or tracing.index(root)).view(blueprint.slug)
    relative = file_of(blueprint.slug, tests_dir)
    target = root / relative
    existing = target.read_text(encoding="utf-8") if target.is_file() else ""
    defined = set(re.findall(r"^def (test_\w+)\s*\(", existing, re.MULTILINE))
    result = Skeletons(relative)
    pieces = []
    for need in blueprint.needs:
        proved_cases = {proof.case for proof in view.proofs.get(need.id, [])}
        for case, scenario in enumerate(need.scenarios, 1):
            name = test_name(need, case, scenario)
            if case in proved_cases or name in defined:
                result.present.append(name)
                continue
            pieces.append(_body(need, case, scenario, name))
            defined.add(name)
            result.added.append(name)
    if pieces:
        from engine.coding.blueprint import store
        store.ensure_ignored(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, (existing.rstrip("\n") + "\n" if existing else HEADER.format(slug=blueprint.slug))
                     + "".join(pieces))
    return result


@dataclass
class ProofRun:
    passed: dict[str, bool]                 # node -> passed (a parametrised test passes when every case passes)
    seconds: float
    returncode: int
    output: str = ""


def run(project: Path | str, nodes: list[str], python: str | None = None,
        timeout_s: float = RUN_TIMEOUT_S) -> ProofRun:
    if not nodes:
        return ProofRun({}, 0.0, 0)
    root = Path(project)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "proofs.xml"
        argv = [python or sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}",
                *sorted(dict.fromkeys(nodes))]
        try:
            done = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=timeout_s)   # noqa: S603
            output, code = (done.stdout + done.stderr)[-4000:], done.returncode
        except subprocess.TimeoutExpired:
            output, code = f"the proofs ran over {timeout_s:.0f} s", -1
        results = _junit(report) if report.is_file() else {}
    passed = {node: results.get(_junit_key(node), False) for node in nodes}
    return ProofRun(passed, round(time.perf_counter() - started, 3), code, output)


def _junit_key(node: str) -> tuple[str, str]:
    path, _, name = node.partition("::")
    return path[:-3].replace("/", ".") if path.endswith(".py") else path, name


def _junit(report: Path) -> dict[tuple[str, str], bool]:
    found: dict[tuple[str, str], bool] = {}
    try:
        tree = ElementTree.parse(report)
    except (ElementTree.ParseError, OSError):
        return found
    for case in tree.iter("testcase"):
        key = (case.get("classname") or "", (case.get("name") or "").split("[", 1)[0])
        ok = not any(child.tag in ("failure", "error", "skipped") for child in case)
        found[key] = found.get(key, True) and ok
    return found


def nodes_of(trace: tracing.TraceIndex, blueprint: Blueprint, needs: list[str] | None = None) -> dict[str, list[str]]:
    view = trace.view(blueprint.slug)
    wanted = needs or [need.id for need in blueprint.needs]
    return {need: sorted({proof.node for proof in view.proofs.get(need, [])}) for need in wanted}


def settle(project: Path | str, blueprint: Blueprint, trace: tracing.TraceIndex, proved: ProofRun,
           needs: list[str] | None = None) -> dict[str, str]:
    """Each need's new state from this run ("settled" / "open" / "unproved"), saved in the blueprint."""
    view = trace.view(blueprint.slug)
    states = {}
    for need_id, nodes in nodes_of(trace, blueprint, needs).items():
        need = blueprint.need(need_id)
        if need is None:
            continue
        if not nodes:
            states[need_id] = "unproved"
            blueprint.settled.pop(need_id, None)
        elif all(proved.passed.get(node) for node in nodes):
            states[need_id] = "settled"
            blueprint.settled[need_id] = {"digest": need.digest(), "files": tracing.snapshot(project, view, need_id),
                                          "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        else:
            states[need_id] = "open"
            blueprint.settled.pop(need_id, None)
    store.save(project, blueprint)
    return states


__all__ = ["ProofRun", "Skeletons", "TESTS_DIR", "file_of", "nodes_of", "run", "settle", "skeletons", "test_name"]
