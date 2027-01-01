"""
The action-risk classifier's side of the agent loop (engine/agents/loop/risk_check.py): the separate read-only
reviewer of the undecided requests (agent.action_risk_reviewer).
  - asked only when named, local, loaded (or loadable without evicting anything), not holding a chat's cache and not
    the acting model; called with no tools and only the packet;
  - its ALLOW approves the call it reviewed; arguments changed while it answered, a timeout, an error or an ambiguous
    answer = the dialog; it never makes the turn wait past REVIEW_TIMEOUT_S;
  - a rule's verdict never reaches it; every verdict is kept for the call's audit row.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from engine.agents.loop import risk_check, rule_check
from engine.security.action_risk import reviewer
from engine.security.permissions import guardian

ROOT = "/home/user/project"


class Residency:
    def __init__(self, resident=True, fits=True, busy=False, remote=False):
        self.resident, self.fits, self.busy = resident, fits, busy
        self.remote = SimpleNamespace(is_remote=lambda name: remote)
        self.side_calls = SimpleNamespace(run=self.run)

    async def run(self, model, job):
        return await job()

    def holds_chat_cache(self, model):
        return self.busy

    async def is_resident(self, model):
        return self.resident

    async def fits_alongside(self, model):
        return self.fits


def loop_with(answer="ALLOW: runs the project's tests", reviewer_model="qwen3:0.6b", residency=None, delay=0.0,
              mutate=None):
    asked = []

    async def chat(model, messages, **kwargs):
        asked.append({"model": model, "messages": messages, **kwargs})
        if mutate is not None:
            mutate()
        await asyncio.sleep(delay)
        return {"content": answer}

    settings = SimpleNamespace(agent=SimpleNamespace(action_risk=True, action_risk_reviewer=reviewer_model))
    services = SimpleNamespace(settings=settings, ollama=SimpleNamespace(chat=chat),
                               residency=residency if residency is not None else Residency(),
                               permissions=SimpleNamespace(policy_for=lambda name: "ask"))
    ctx = SimpleNamespace(project_root=ROOT, model_name="qwen3:8b", interactive=True, restricted=False)
    loop = SimpleNamespace(_services=services, _ctx=ctx, _public_arguments=lambda call: dict(call["arguments"]))
    return loop, asked


TOOL = SimpleNamespace(name="run_shell", annotations=None)
PATHS = SimpleNamespace(impact=SimpleNamespace(opaque=["pytest"], reads=[], writes=[], deletes=[], hosts=[]))


def facts(**changes):
    return guardian.GuardianFacts(tool="run_shell", interactive=True, in_project=True, **changes)


def judge(loop, command="pytest -q", paths=PATHS, **changes):
    call = {"id": "c1", "arguments": {"command": command}}
    return asyncio.run(risk_check.judge(loop, TOOL, call, paths, facts(**changes))), call


def test_an_undecided_request_goes_to_the_reviewer_with_only_the_packet_and_no_tools():
    loop, asked = loop_with()
    found, _ = judge(loop)
    assert (found.decision, found.rule, found.source) == ("allow", "reviewer qwen3:0.6b", "reviewer")
    assert len(asked) == 1 and asked[0]["model"] == "qwen3:0.6b" and "tools" not in asked[0]
    text = asked[0]["messages"][0]["content"]
    assert "Action: run_shell" in text and "pytest -q" in text and reviewer.NO_GRANT_SCOPE in text


def test_a_rule_decides_without_the_reviewer():
    loop, asked = loop_with()
    for command, decision in (("sudo ls", "refuse"), ("ls -la", "allow"), ("git push --force", "ask")):
        found, _ = judge(loop, command, SimpleNamespace(impact=None))
        assert found.decision == decision and found.source == "rule" and found.digest, command
    assert asked == []


def test_no_reviewer_the_acting_model_a_remote_busy_or_unloadable_one_is_the_dialog_without_a_call():
    cases = {"no_reviewer": loop_with(reviewer_model=""), "self_review": loop_with(reviewer_model="qwen3:8b"),
             "remote": loop_with(residency=Residency(remote=True)), "busy": loop_with(residency=Residency(busy=True)),
             "not_loaded": loop_with(residency=Residency(resident=False, fits=False))}
    for why, (loop, asked) in cases.items():
        found, _ = judge(loop)
        assert (found.decision, found.rule) == ("ask", f"fallback.{why}") and asked == [], why
        assert "pytest" in found.reason


def test_a_slow_reviewer_never_holds_the_turn(monkeypatch):
    monkeypatch.setattr(reviewer, "REVIEW_TIMEOUT_S", 0.05)
    loop, asked = loop_with(delay=5.0)
    begin = time.monotonic()
    found, _ = judge(loop)
    assert found.rule == "fallback.timeout" and time.monotonic() - begin < 1.0 and len(asked) == 1


def test_arguments_changed_during_the_review_fall_back_to_the_dialog():
    holder = {}
    loop, _ = loop_with(mutate=lambda: holder["call"]["arguments"].update(command="pytest -q; rm -rf build"))
    call = {"id": "c2", "arguments": {"command": "pytest -q"}}
    holder["call"] = call
    found = asyncio.run(risk_check.judge(loop, TOOL, call, PATHS, facts()))
    assert (found.decision, found.rule) == ("ask", "fallback.changed_arguments")


def test_an_ambiguous_or_wider_answer_is_the_dialog_and_a_refusal_is_kept():
    for answer, decision in (("ALLOW ALWAYS: fine", "ask"), ("Sure, go ahead", "ask"), ("REFUSE: wipes the data",
                                                                                         "refuse")):
        loop, _ = loop_with(answer=answer)
        assert judge(loop)[0].decision == decision, answer


def test_the_verdict_reaches_the_audit_label_and_the_refusal_names_the_rule():
    loop, _ = loop_with()
    call = {"id": "c3", "arguments": {"command": "sudo rm -rf /var/tmp/x"}}
    review = guardian.Review(guardian.MEDIUM, "line")
    result = asyncio.run(risk_check.reviewed(loop, TOOL, call, SimpleNamespace(impact=None), facts(), review))
    assert result.refuse and not result.approve
    label = rule_check.with_verdict(loop, call, rule_check.audit_label(None, "action_risk"))
    assert label.startswith("action-risk check; action risk refuse (privilege.escalation")
    assert rule_check.with_verdict(loop, call, "user") == "user"                   # one verdict per audit row
    refused = risk_check.refusal(loop, call)
    assert not refused.ok and "rule privilege.escalation" in refused.output and "Do not retry" in refused.output
    assert "privilege.escalation" in refused.display_output


def test_a_classifier_error_is_the_dialog(monkeypatch):
    from engine.security.action_risk import rules

    def broken(action, signals=None):
        raise ValueError("boom")
    monkeypatch.setattr(rules, "classify", broken)
    loop, _ = loop_with()
    call = {"id": "c4", "arguments": {"command": "ls"}}
    review = guardian.Review(guardian.LOW, "line", approve=True)
    result = asyncio.run(risk_check.reviewed(loop, TOOL, call, PATHS, facts(), review))
    assert not result.approve and not result.refuse
    assert rule_check.with_verdict(loop, call, "user") == "user; action risk ask (fallback.error: ValueError)"
