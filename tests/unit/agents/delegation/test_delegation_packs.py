"""
Instruction packs in a built-in specialist's brief (engine/agents/delegation/packs.py, audit 2026-10-14 item 13):

  - the pack the main turn matched on the request, a pack the main agent loaded (when the task or the request matches
    it) and the task's own best pack reach the brief, in that order, at most MAX_PACKS, within the budget;
  - no relevant pack, no DelegationTurn, a domain agent or the switch off: the brief is byte-identical;
  - load_instructions in the main turn records the pack on the DelegationTurn (never inside a sub-agent);
  - a real specialist run sends the section in its first message.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.agents.delegation import packs
from engine.agents.delegation.turn import DelegationTurn
from engine.agents.prompts.instruction_packs import InstructionPackLibrary

BUILTIN = Path(__file__).resolve().parents[4] / "config" / "instruction_packs"


def _library(tmp_path):
    return InstructionPackLibrary(BUILTIN, tmp_path / "user_packs")


def _services(tmp_path, **agent):
    return SimpleNamespace(instruction_packs=_library(tmp_path), settings=SimpleNamespace(agent=SimpleNamespace(**agent)))


def test_relevant_packs_order_and_rules(tmp_path):
    library = _library(tmp_path)
    turn = DelegationTurn(request_text="Prepara una presentazione pptx sui risultati")
    names = [p.name for p in packs.relevant_packs(library, "find the latest news on solar panels", turn)]
    assert names == ["presentations", "web-research"]            # the request's pack, then the task's own
    turn.note_pack("spreadsheets")                                # loaded by the main agent, matches nothing here
    assert "spreadsheets" not in [p.name for p in packs.relevant_packs(library, "find the latest news", turn)]
    names = [p.name for p in packs.relevant_packs(library, "build the budget in an xlsx file", turn)]
    assert names[:2] == ["presentations", "spreadsheets"]
    turn.note_pack("spreadsheets")
    assert turn.packs == ["spreadsheets"]                         # recorded once


def test_section_is_bounded(tmp_path):
    services = _services(tmp_path)
    turn = DelegationTurn(request_text="Prepara una presentazione pptx")
    full = packs.packs_section("find the latest news and prices", turn, services, 131072)
    assert full.startswith(packs.TITLE) and "presentations" in full and "web-research" in full
    assert len(full) <= packs.MAX_CHARS + 200
    small = packs.packs_section("find the latest news and prices", turn, services, 4096)
    assert len(small) <= 4096 // packs.CONTEXT_SHARE * 4 + 200 and "[…]" in small
    assert "not included (context budget): web-research" in small


def test_nothing_applies_is_byte_identical(tmp_path):
    services = _services(tmp_path)
    context = SimpleNamespace(delegation=DelegationTurn(request_text="ciao, come stai?"))
    brief = "say hello"
    assert packs.with_packs(brief, "researcher", "say hello", context, services, 32768) == brief
    context.delegation.request_text = "Prepara una presentazione pptx"
    assert packs.with_packs(brief, "chemistry", "compute the pH", context, services, 32768) == brief    # domain agent
    assert packs.with_packs(brief, "researcher", "x", SimpleNamespace(delegation=None), services, 32768) == brief
    assert packs.with_packs(brief, "researcher", "x", context, _services(tmp_path, delegation_packs=False), 32768) == brief
    assert packs.with_packs(brief, "researcher", "x", context, _services(tmp_path, delegation_brief=False), 32768) == brief
    with_section = packs.with_packs(brief, "researcher", "x", context, services, 32768)
    assert with_section.startswith(brief + "\n\n" + packs.TITLE)


def test_load_instructions_records_the_pack_only_in_the_main_turn(tmp_path):
    from engine.tools.orchestration.turn_control import LoadInstructionsTool

    turn = DelegationTurn()
    services = SimpleNamespace(instruction_packs=_library(tmp_path))
    context = SimpleNamespace(services=services, delegation=turn, delegation_depth=0)
    result = asyncio.run(LoadInstructionsTool().run({"name": "spreadsheets"}, context))
    assert result.ok and turn.packs == ["spreadsheets"]
    context.delegation_depth = 1
    asyncio.run(LoadInstructionsTool().run({"name": "email"}, context))
    assert turn.packs == ["spreadsheets"]


def test_specialist_run_sends_the_packs(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from tests.unit.agents.delegation.test_delegation import _context, setup

    project, _runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.instruction_packs = _library(tmp_path)
    turn = DelegationTurn(request_text="Prepara una presentazione pptx sui prezzi")
    fake.scripts = [{"message": {"content": "Prices: 20 EUR."}, "done": True}]
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("researcher", "find ticket prices", _context(services, project, turn)))
    assert outcome.status == "finished"
    first = [m for m in seen[start]["messages"] if m["role"] == "user"][0]["content"]
    assert first.startswith("find ticket prices") and packs.TITLE in first and "presentations" in first
