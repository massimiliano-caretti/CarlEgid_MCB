"""
agent.test_evidence on its development fixtures (tests/fixtures/test_evidence_dev, docs/research/2026-12-22-test-writing.md,
"Version 2 (general inputs)"): eight small modules written for this purpose - objects of the project's own classes,
dates and durations, parsed texts, stateful objects, Python and JavaScript (ES modules and CommonJS) - each with
twelve mutants of its own. For each fixture the note built for its prompt must tell apart at least as many mutants as
version 2 did when it was frozen (a shown line differs when the same calls run on the mutant): a change that loses
one is a regression. Not the held-out set: that one is never run here.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from engine.coding.assist.probes.runner.execution import local_executor
from engine.coding.assist.test_evidence import named_sources
from engine.coding.assist.test_evidence.card import all_rows, shown_rows, table_note
from engine.coding.assist.test_evidence.observe import observe

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "test_evidence_dev"
NOTE_MAX_CHARS = 5500

# mutants told apart by a SHOWN line when version 2 was frozen (of 12 each)
FLOORS = {"js_hex_colors": 8, "js_kanban_board": 8, "js_ship_dates": 9, "league_results": 7, "library_lending": 4,
          "parcel_pricing": 8, "parking_fees": 6, "seat_holds": 5}


async def _observe(root: Path, files: list[str], work: Path, same_calls=None):
    work.mkdir(parents=True, exist_ok=True)
    return await observe(root, files, local_executor, work, python=sys.executable, same_calls=same_calls)


async def _witnessed(task: Path, tmp_path: Path) -> tuple[int, int, object]:
    prompt = (yaml.safe_load((task / "task.yaml").read_text(encoding="utf-8")) or {}).get("prompt") or ""
    repo = task / "repo"
    files = named_sources(repo, prompt)
    base = await _observe(repo, files, tmp_path / "base")
    shown = shown_rows(base)
    told = 0
    mutants = yaml.safe_load((task / "mutants.yaml").read_text(encoding="utf-8")) or []
    for index, mutant in enumerate(mutants):
        copy = tmp_path / f"m{index}"
        shutil.copytree(repo, copy / "repo")
        target = copy / "repo" / mutant["file"]
        text = target.read_text(encoding="utf-8")
        assert mutant["find"] in text, mutant["id"]
        target.write_text(text.replace(mutant["find"], mutant["replace"], 1), encoding="utf-8")
        mutated = all_rows(await _observe(copy / "repo", files, copy / "work", same_calls=base))
        told += any(mutated.get(key) != value for key, value in shown.items())
    return told, len(mutants), base


@pytest.mark.parametrize("name", sorted(FLOORS))
def test_fixture_mutants_told_apart(name, tmp_path):
    if name.startswith("js_") and shutil.which("node") is None:
        pytest.skip("node not installed")
    told, total, base = asyncio.run(_witnessed(FIXTURES / name, tmp_path))
    assert total == 12
    assert told >= FLOORS[name], f"{name}: {told}/{total} mutants told apart, version 2 had {FLOORS[name]}"
    note = table_note(base)
    assert 0 < len(note) <= NOTE_MAX_CHARS
    assert base.seconds < 8.0


def test_every_fixture_has_a_floor():
    assert sorted(p.parent.name for p in FIXTURES.glob("*/mutants.yaml")) == sorted(FLOORS)


CACHES = ("__pycache__", ".pytest_cache", "node_modules")


@pytest.mark.parametrize("name", ["league_results", "js_kanban_board"])
def test_a_replay_leaves_no_cache_in_the_code_it_reads(name, tmp_path):
    """scripts/bench/test_evidence_replay.py (witness and --general) and the harness it drives never write bytecode
    or caches into the source tree they read (a frozen bench set must stay byte-identical)."""
    if name.startswith("js_") and shutil.which("node") is None:
        pytest.skip("node not installed")
    from scripts.bench import test_evidence_replay as replay
    task = tmp_path / name
    shutil.copytree(FIXTURES / name, task, ignore=shutil.ignore_patterns(*CACHES))
    result = asyncio.run(replay.witness_task(task, "mutants.yaml"))
    assert result["calls"] > 0
    for rel in result["files"]:
        asyncio.run(replay.general_module(task / "repo", rel))
    left = [str(p.relative_to(task)) for cache in CACHES for p in task.rglob(cache)]
    assert left == []
