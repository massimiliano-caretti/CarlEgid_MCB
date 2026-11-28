"""A chat handed to a bigger model starts its next coding turns on it (live 2026-11-20, FACE_TAG)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.coding.assist import carry_over, escalation, loop_hooks


def test_carried_model_rules():
    escalation.remember_escalation("chat", "qwen3.5:9b", "qwen3-coder:30b", now=1000)
    assert escalation.carried_model("chat", "qwen3.5:9b", now=2000) == "qwen3-coder:30b"
    assert escalation.carried_model("chat", "other:7b", now=2000) == ""            # the user chose another model
    assert escalation.carried_model("other-chat", "qwen3.5:9b", now=2000) == ""
    assert escalation.carried_model("chat", "qwen3.5:9b", now=1000 + escalation.CARRY_OVER_S + 1) == ""
    assert escalation.carried_model("chat", "qwen3.5:9b", now=2000) == ""          # dropped once too old


def _loop(model="qwen3.5:9b", installed=("qwen3-coder:30b",)):
    switched = []
    state = SimpleNamespace(enabled=True, escalated=False, reason="", mark_escalated=lambda name: switched.append(("mark", name)))
    session = SimpleNamespace(escalation=state, settings=SimpleNamespace(escalation_carry_over=True,
                                                                         escalation_allow_offload=True),
                              use_model=lambda m: None)
    models = SimpleNamespace(list_models=lambda: asyncio.sleep(0, result=[SimpleNamespace(name=n) for n in installed]))

    async def switch_model(target, reason):
        switched.append((target.name, reason))

    loop = SimpleNamespace(assist=session, _config=SimpleNamespace(model=SimpleNamespace(name=model)),
                           _ctx=SimpleNamespace(conversation_id="c-carry"), _services=SimpleNamespace(models=models),
                           switch_model=switch_model)
    return loop, switched


def test_resume_switches_before_the_first_step(monkeypatch):
    async def can_run(services, model, allow_offload):
        return True
    monkeypatch.setattr(loop_hooks, "_can_run", can_run)
    escalation.remember_escalation("c-carry", "qwen3.5:9b", "qwen3-coder:30b")
    loop, switched = _loop()
    asyncio.run(carry_over.resume_escalation(loop))
    assert switched[0][0] == "qwen3-coder:30b" and "earlier turn" in switched[0][1]
    asyncio.run(carry_over.resume_escalation(loop))                     # once per turn
    assert len([s for s in switched if s[0] != "mark"]) == 1


def test_resume_does_nothing_when_the_model_cannot_run(monkeypatch):
    async def cannot(services, model, allow_offload):
        return False
    monkeypatch.setattr(loop_hooks, "_can_run", cannot)
    escalation.remember_escalation("c-carry", "qwen3.5:9b", "qwen3-coder:30b")
    loop, switched = _loop()
    asyncio.run(carry_over.resume_escalation(loop))
    assert switched == [] and escalation.carried_model("c-carry", "qwen3.5:9b") == ""
