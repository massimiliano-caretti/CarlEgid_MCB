"""
The coding report in the person's language (engine/agents/loop/coding_language.py, T10), the claim check's block in the
interface language (engine/agents/review/claims.py, T9) and the coding prompt's rules (coding_method.py, T1/T7-T10):

  - code, `references` and URLs never reach the translation and come back verbatim; a translation that loses or
    repeats a marker is not used;
  - an English report to an Italian request is translated once, its code intact; an Italian one is left alone; a
    conversation, plan or delegated turn is never touched; off = nothing happens;
  - the correction block is in the interface language, English without one;
  - every coding turn gets the rules after the start it shares with conversation turns; CODING_MODE takes precedence.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.agents.loop import coding_language as cl

ENGLISH = ("I fixed the bug in `slug/core.py:12`: the regex now keeps the accented letters, and the tests pass "
           "after the change.\n\n```python\nWORD = re.compile(r\"[^\\w]+\")\n```\nSee https://example.org/x.")
ITALIAN = ("Ho corretto il bug in `slug/core.py:12`: la regex ora tiene le lettere accentate, e i test passano "
           "dopo la modifica.\n\n```python\nWORD = re.compile(r\"[^\\w]+\")\n```\nVedi https://example.org/x.")


def test_protect_and_restore_keep_code_verbatim():
    masked, parts = cl.protect(ENGLISH)
    assert "slug/core.py" not in masked and "re.compile" not in masked and "example.org" not in masked
    assert cl.restore(masked, parts) == ENGLISH
    assert cl.restore(masked.replace("⟦0⟧", ""), parts) == ""                  # a lost marker
    assert cl.restore(masked + "⟦1⟧", parts) == ""                              # a repeated one


class FakeLoop:
    def __init__(self, request, coding=True, plan=False, depth=0, enabled=True, reply=None):
        self.echo_request = request
        self._config = SimpleNamespace(coding=coding, stream_to_user=True, model=SimpleNamespace(name="m"))
        self._ctx = SimpleNamespace(language="it", plan_mode=plan, restricted=False, delegation_depth=depth)
        self.calls = []

        async def chat(model, messages, think=None, options=None):
            self.calls.append(messages[-1]["content"])
            masked = messages[-1]["content"]
            return {"content": reply(masked) if reply else masked}
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(coding_answer_language=enabled)),
                                         ollama=SimpleNamespace(chat=chat))
        self._trace = SimpleNamespace(event=lambda *a, **k: None)


def _review(loop, text, monkeypatch):
    replaced = []

    async def replace_streamed(loop, turn, message_id, new_text):
        replaced.append(new_text)
        return "new-id"
    import engine.agents.loop.answer_rewrite as rewrite
    monkeypatch.setattr(rewrite, "replace_streamed", replace_streamed)
    turn = SimpleNamespace(content=text)
    message_id = asyncio.run(cl.review(loop, turn, "id"))
    return message_id, turn.content, replaced


def to_italian(masked: str) -> str:
    return (masked.replace("I fixed the bug in", "Ho corretto il bug in")
            .replace(": the regex now keeps the accented letters, and the tests pass after the change.",
                     ": la regex ora tiene le lettere accentate, e i test passano dopo la modifica.")
            .replace("See", "Vedi"))


REQUEST = "Correggi il bug dello slug per le lettere accentate, per favore: non funziona con i nomi italiani"


def test_an_english_report_to_an_italian_request_is_translated_with_its_code(monkeypatch):
    loop = FakeLoop(REQUEST, reply=to_italian)
    message_id, text, replaced = _review(loop, ENGLISH, monkeypatch)
    assert message_id == "new-id" and text == ITALIAN and replaced == [ITALIAN]
    assert "re.compile" not in loop.calls[0]                                     # the code never reached the model
    assert _review(loop, ENGLISH, monkeypatch)[0] == "id"                        # once per turn


def test_left_alone_when_right_off_or_not_a_coding_turn(monkeypatch):
    assert _review(FakeLoop(REQUEST), ITALIAN, monkeypatch)[0] == "id"
    for loop in (FakeLoop(REQUEST, enabled=False), FakeLoop(REQUEST, coding=False), FakeLoop(REQUEST, plan=True),
                 FakeLoop(REQUEST, depth=1)):
        assert _review(loop, ENGLISH, monkeypatch) == ("id", ENGLISH, []) and loop.calls == []
    broken = FakeLoop(REQUEST, reply=lambda masked: "Ho corretto tutto.")         # the markers lost: not used
    assert _review(broken, ENGLISH, monkeypatch) == ("id", ENGLISH, [])


def test_the_correction_block_is_in_the_interface_language():
    from engine.agents.review.claims import Claim, ClaimReport, _note
    from engine.core.i18n import msg

    report = ClaimReport(claims=[Claim("tests_pass", "all tests pass", "unsupported",
                                       _note(msg("Not verified: no tests were run in this turn.")))])
    english = report.correction_block()
    assert english.startswith("> **Automatic check of the report**") and "no tests were run" in english
    italian = report.correction_block("it")
    assert italian.startswith("> **Controllo automatico del resoconto**") and "no tests were run" not in italian


def test_every_coding_turn_gets_the_rules_and_the_coding_identity():
    import engine.agents.prompts.prompts as P

    common = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=Path("/tmp"),
                  computer_access=True, reply_language="it")
    full = P.build_orchestrator_prompt(P.PromptContext(**common, coding_task=True)).stable
    lean = P.build_orchestrator_prompt(P.PromptContext(**common, coding_task=True, lean=True)).stable
    chat = P.build_orchestrator_prompt(P.PromptContext(**common)).stable
    for prompt in (full, lean):
        assert P.CODING_RULES in prompt
    assert "(this replaces the method above)" in full                       # CODING_MODE wins
    assert full.startswith(chat.split("## Tool guide by kind of request")[0].rsplit("\n\n", 1)[0][:2000])
    assert P.CODING_RULES not in chat and P.WORKING_METHOD in chat
    assert "`path/file.py:42`" in P.CODING_RULES and "Not done" in P.CODING_MODE and "Not done" in P.LEAN_CODING_MODE
