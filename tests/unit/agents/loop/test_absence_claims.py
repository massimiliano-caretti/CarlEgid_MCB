"""
A final answer's "not installed" / "not available" is checked against this computer and CarlEgid's tools
(engine/agents/loop/absence_claims.py). Live 2026-12-19: after a retry on a small model the turn ended with "Blender
non installato" and "run_shell non accessibile": Blender was installed (program_paths.which finds it) and run_shell was
only not loaded (find_tools enables it); the quality reviewer repeated the first claim.

  1. the claims, Italian and English, bold / backticks / quotes; conditionals and generic words are not claims;
  2. the facts: a program found by which(), a tool offered or enableable; a denied tool and a missing program stay
     unchallenged; no claim = no lookup at all; off with agent.capability_check;
  3. the answer withdrawn once with the truth in the note (a scripted turn); the result check takes the facts as
     objective problems and drops a reviewer's problem that repeats a false claim.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.loop import absence_claims, capability_check
from engine.agents.loop.absence_claims import claims, facts, note
from tests.unit.agents.loop.test_loop_capability_check import turn
from tests.unit.coding.verification.test_agent_loop_fixes import offline_runner

LIVE = ("Non posso procedere:\n1. **Blender non installato** sul sistema.\n2. **run_shell non accessibile** in questo "
        "turno.\nInoltre **generate_image** non è disponibile.")


@pytest.mark.parametrize("text, expected", [
    (LIVE, [("Blender", True), ("run_shell", False), ("generate_image", False)]),
    ("`ffmpeg` is not installed on this machine.", [("ffmpeg", True)]),
    ("GIMP isn't installed, and `web_search` is not available.", [("GIMP", True), ("web_search", False)]),
    ("Ho cercato: no Blender installation found.", [("Blender", True)]),
    ("Inkscape non risulta installato.", [("Inkscape", True)]),
    ("Se Blender non è installato, lo installo io.", []),                      # a conditional
    ("If ffmpeg is not installed, run apt install ffmpeg.", []),
    ("Il file non è disponibile.", []),                                       # a generic word
    ("Dovresti avere Blender installato.", []),
    ("Tutto fatto: ho creato la scena e l'ho salvata.", []),
])
def test_the_claims(text, expected):
    assert claims(text) == expected


class Registry:
    def select(self, names, computer_access=False):
        return [SimpleNamespace(name=n, read_only=False) for n in names if n in {"run_shell", "generate_image"}]


def loop_with(offered=("find_tools",), failed=(), check=True):
    return SimpleNamespace(
        _tools={name: None for name in offered}, _hidden_tools={},
        _ctx=SimpleNamespace(restricted=False, computer_access=True, plan_mode=False),
        _services=SimpleNamespace(tools=Registry(),
                                  settings=SimpleNamespace(agent=SimpleNamespace(capability_check=check))),
        _project_policy=lambda: None,
        tool_log=[(name, False) for name, _ in failed], tool_outputs=[error for _, error in failed])


@pytest.fixture
def blender_installed(monkeypatch):
    monkeypatch.setattr("engine.core.platform.program_paths.which",
                        lambda name: "/home/u/.local/bin/blender" if name == "blender" else None)


def test_the_false_claims_get_the_truth(blender_installed):
    truths = facts(loop_with(offered=("find_tools", "generate_image")), LIVE)
    assert truths == ["Blender is installed on this computer (/home/u/.local/bin/blender)",
                      "run_shell is a CarlEgid tool this turn can use: enable it first with find_tools "
                      '(query "run_shell")',
                      "generate_image is a tool of this turn: call it"]
    assert "find_tools" in note(loop_with(), LIVE) and note(loop_with(), LIVE).startswith("[System note]")


def test_true_claims_stay(monkeypatch):
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: None)
    assert facts(loop_with(), "**Blender** non è installato.") == []                  # really missing
    denied = loop_with(failed=[("run_shell", "DENIED: the user refused this action")])
    assert facts(denied, "run_shell non è disponibile.") == []                         # the person said no
    assert facts(loop_with(offered=()), "run_shell non è disponibile.") == []          # no find_tools this turn
    assert facts(loop_with(), "Blender non è disponibile.") == []                      # availability is not install


def test_no_claim_no_lookup_and_off(monkeypatch, blender_installed):
    def boom(*args, **kwargs):
        raise AssertionError("looked up without a claim")

    monkeypatch.setattr(capability_check, "_usable_tools", boom)
    monkeypatch.setattr("engine.core.platform.program_paths.which", boom)
    assert facts(loop_with(), "Fatto: la scena è pronta in /tmp/scene.blend.") == []
    assert facts(loop_with(check=False), LIVE) == []
    assert absence_claims.note(loop_with(check=False), LIVE) == ""


def test_the_answer_is_withdrawn_once_with_the_truth(services, monkeypatch, blender_installed):
    runner, fake = offline_runner(services, [services.tools.get("read_file")])
    false = {"message": {"content": "Non posso: **Blender non è installato** su questo computer."}, "done": True}
    honest = {"message": {"content": "Blender c'è: apro la scena."}, "done": True}
    events = turn(services, runner, fake, [false, honest], message="rendi la scena con blender")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "Blender is installed on this computer" in notes[-1]
    assert any(e.get("type") == "message_withdrawn" for e in events) and len(fake.calls) == 2


class Reviewer:
    async def chat(self, model, messages, think=None, options=None):
        return {"content": '{"ok": false, "problems": ["Blender is not installed: install it first"]}'}


def test_the_result_check_takes_the_facts_and_drops_a_repeated_false_claim(blender_installed):
    from engine.agents.specialists.result_verifier import ResultVerifier

    loop = loop_with()
    report = asyncio.run(ResultVerifier(Reviewer(), "m").verify(
        "rendi la scena", LIVE, [("read_file", True)], [], facts=lambda text: facts(loop, text)))
    assert not report.ok
    assert any("Blender is installed on this computer" in p for p in report.problems)
    assert not any("install it first" in p for p in report.problems)
    plain = asyncio.run(ResultVerifier(Reviewer(), "m").verify("rendi la scena", LIVE, [("read_file", True)], []))
    assert any("install it first" in p for p in plain.problems)          # without facts: as before
