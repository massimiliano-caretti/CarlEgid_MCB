"""
Requirements extraction after the coding review of 2026-10-12 (engine/agents/modes/requirements.py, item 7 and owner
decision 5):
  - a wrapped line continues the sentence above (no more "deve dare" / "iva 2,26 €" fragments); a list item is one
    requirement, never split into sentences;
  - new deterministic kinds: keep_type ("the amounts must stay Decimal", the type as detail), only_when (a conditional
    behaviour, the judgement prompt says to check both sides), every bullet of the request is a requirement also when
    the model's list merged it away;
  - agent.requirements_model_extraction: a short multi-line or bulleted request is listed by the model (fake side
    question); a one-line short request is still split without the model; the deterministic split is the fallback when
    the side question fails; off = the model only over 60 words, as before;
  - the keep_type check against a diff (removed uses, float() added, silent diff -> the model judges);
  - ChatRunner, multi-turn: a 3-line short request asks the side question once per turn (the checklist in the note is
    the model's list plus the dropped bullet), off asks nothing.
"""

from __future__ import annotations

import asyncio

from engine.agents.modes import requirements as R

WRAPPED = ("1. Le fatture a volte hanno un centesimo in meno.\n"
           "2. Esempio: imponibile 10,25 € con IVA al 22% deve dare\n"
           "iva 2,26 €, gli importi devono restare Decimal.\n"
           "3. Arrotonda solo quando il totale supera 100 €.")
BULLETS = ("Fix the invoice totals in invoice.py:\n"
           "- round half up, never bankers' rounding. Use quantize for it.\n"
           "- line_net and line_vat must stay Decimal\n"
           "- apply the discount only when the customer has a coupon\n"
           "- don't touch models.py")


def run(coro):
    return asyncio.run(coro)


def test_wrapped_lines_join_and_bullets_stay_whole():
    found = R.deterministic_requirements(WRAPPED)
    assert [item.text for item in found.items] == [
        "Le fatture a volte hanno un centesimo in meno.",
        "Esempio: imponibile 10,25 € con IVA al 22% deve dare iva 2,26 €, gli importi devono restare Decimal.",
        "Arrotonda solo quando il totale supera 100 €."]
    assert [item.kind for item in found.items] == [R.GENERIC, R.KEEP_TYPE, R.ONLY_WHEN]
    assert found.items[1].detail == "Decimal" and found.items[2].detail.startswith("solo quando il totale")
    bullets = R.deterministic_requirements(BULLETS)
    assert [item.text for item in bullets.items] == [
        "Fix the invoice totals in invoice.py:", "round half up, never bankers' rounding. Use quantize for it.",
        "line_net and line_vat must stay Decimal", "apply the discount only when the customer has a coupon",
        "don't touch models.py"]
    assert [item.kind for item in bullets.items] == [R.GENERIC, R.GENERIC, R.KEEP_TYPE, R.ONLY_WHEN, R.PROTECTED]
    assert R.bullets_of(BULLETS) == [item.text for item in bullets.items[1:]]
    # An uppercase next line is a new sentence; a line that ends a sentence is never joined
    plain = R.deterministic_requirements("Fix the parser.\nAdd a test for empty input.\nKeep the API unchanged.")
    assert len(plain.items) == 3
    assert R.is_structured(BULLETS) and R.is_structured("Fix the parser.\nAdd a test.") and not R.is_structured("Fix it now please")
    assert not R.is_structured("fix the parser\nand add a test")       # one wrapped sentence


def test_keep_type_and_only_when_detection():
    for text, expected in (("the amounts must stay Decimal", "Decimal"), ("keep using datetime objects", "datetime"),
                           ("the ids must remain UUID values", "UUID"), ("gli importi devono restare Decimal", "Decimal"),
                           ("results should still be OrderedDict instances", "OrderedDict"),
                           ("keep the result a float otherwise", "float")):
        assert R.type_to_keep(text) == expected and R.classify(text) == R.KEEP_TYPE
    for text in ("Keep Python 3.8 support", "keep the tests green", "keep the API stable", "keep the rest unchanged"):
        assert R.type_to_keep(text) == "" and R.classify(text) != R.KEEP_TYPE
    assert R.classify("only change the files I named") == R.SCOPE                 # "only" + edit verb: scope, not only_when
    assert R.classify("Charge the fee only when the book is late") == R.ONLY_WHEN
    assert R.classify("Non inviare la mail a meno che l'utente sia loggato") == R.ONLY_WHEN
    assert R.classify("Add logging unless the quiet flag is set") == R.ONLY_WHEN


def test_structured_short_requests_go_to_the_model_with_the_fallback():
    prompts = []

    async def ask(prompt, max_tokens):
        prompts.append(prompt)
        return ("1. Round half up with quantize in invoice.py\n2. line_net and line_vat stay Decimal\n"
                "3. Discount only with a coupon")

    assert R.is_short(BULLETS) and R.wants_model_extraction(BULLETS, model_lines=True)
    assert not R.wants_model_extraction(BULLETS, model_lines=False)
    assert not R.wants_model_extraction("Fix the division by zero in calc.py and add a test.", model_lines=True)
    found = run(R.extract_requirements(BULLETS, ask, model_lines=True))
    assert found.source == "model" and len(prompts) == 1 and "[Requirements]" in prompts[0]
    texts = [item.text for item in found.items]
    assert texts[:3] == ["Round half up with quantize in invoice.py", "line_net and line_vat stay Decimal",
                         "Discount only with a coupon"]
    assert "don't touch models.py" in texts                                   # the dropped constraint, added back
    assert not any("Fix the invoice totals" in text for text in texts)          # the heading line is no bullet
    kinds = {item.text: item.kind for item in found.items}
    assert kinds["line_net and line_vat stay Decimal"] == R.KEEP_TYPE and kinds["don't touch models.py"] == R.PROTECTED
    # Off: the same request is split deterministically without a model call
    plain = run(R.extract_requirements(BULLETS, ask, model_lines=False))
    assert plain.source == "split" and len(prompts) == 1
    # The side question fails or lists nothing: the deterministic split

    async def broken(prompt, max_tokens):
        raise RuntimeError("model unavailable")

    async def empty(prompt, max_tokens):
        return "I will start now."
    assert run(R.extract_requirements(WRAPPED, broken, model_lines=True)).source == "split"
    fallback = run(R.extract_requirements(WRAPPED, empty, model_lines=True))
    assert fallback.source == "split" and [i.kind for i in fallback.items] == [R.GENERIC, R.KEEP_TYPE, R.ONLY_WHEN]


def test_merged_bullets_are_added_back_only_when_not_covered():
    model_items = ["Round half up with quantize", "line_net and line_vat stay Decimal values"]
    merged = R.merge_constraints(model_items, BULLETS)
    assert "line_net and line_vat must stay Decimal" not in merged               # covered by the model's wording
    assert "apply the discount only when the customer has a coupon" in merged    # dropped: added back
    assert "don't touch models.py" in merged
    assert merged[:2] == model_items


DIFF_KEEPS = ("--- a/invoice.py\n+++ b/invoice.py\n@@ -1,3 +1,4 @@\n-    return round(net, 2)\n"
              "+    return Decimal(net).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)\n")
DIFF_DROPS = ("--- a/invoice.py\n+++ b/invoice.py\n@@ -1,3 +1,3 @@\n-    net = Decimal(qty) * Decimal(price)\n"
              "+    net = float(qty) * float(price)\n")
DIFF_SILENT = "--- a/invoice.py\n+++ b/invoice.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"


def test_keep_type_check_against_the_diff():
    from engine.agents.modes.requirements import TurnFacts, check_requirements

    def check(diff):
        requirements = R.deterministic_requirements("line_net must stay a Decimal. Round only when the total exceeds 100.")
        asked = []

        async def ask(prompt, max_tokens):
            asked.append(prompt)
            return "1: UNSURE - the diff does not show the type\n2: MET - the rounding is conditional"
        unmet = run(check_requirements(requirements, TurnFacts(changed_files=["invoice.py"], diff=diff), ask))
        return requirements, unmet, asked

    requirements, unmet, asked = check(DIFF_KEEPS)
    assert unmet == [] and requirements.items[0].status == R.MET and requirements.items[0].method == "diff"
    assert len(asked) == 1 and "(conditional: check that the behaviour applies only under the condition" in asked[0]
    assert requirements.items[1].status == R.MET and requirements.items[1].method == "model"
    requirements, unmet, _ = check(DIFF_DROPS)
    assert [item.id for item in unmet] == [1] and "float conversion" in str(requirements.items[0].evidence)
    requirements, unmet, asked = check(DIFF_SILENT)
    assert requirements.items[0].method == "model" and "1. line_net must stay a Decimal." in asked[0]   # the model judges
    assert requirements.to_state()["items"][0]["detail"] == "Decimal"
    assert R.RequirementSet.from_state(requirements.to_state()).items[0].detail == "Decimal"


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

SHORT_LINES = "Fix safe_div in calc.py:\n- return None when the divisor is zero\n- keep the result a float otherwise"


class ListingModel:
    """Fake Ollama: the requirements question is answered with a list, the steps follow a per-turn script."""

    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []
        self.side_questions: list[str] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: change calc.py only."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done: safe_div fixed."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        last = str(messages[-1]["content"]) if messages else ""
        self.side_questions.append(last)
        if last.startswith("[Requirements]"):
            return {"content": "1. safe_div returns None when the divisor is zero"}
        if last.startswith("[Requirements check]"):
            return {"content": "\n".join(f"{n}: MET - done" for n in range(1, 4))}
        return {"content": ""}


def test_chat_short_multi_line_request_is_listed_by_the_model_once_per_turn(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, offline_runner, write_call

    runner, _ = offline_runner(services)
    fake = ListingModel()
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    content = "def safe_div(a, b):\n    return None if b == 0 else float(a) / b\n"

    def turn(conversation_id, message):
        fake.scripts = [write_call("calc.py", content), {"message": {"content": "Done: safe_div fixed."}, "done": True}]
        before = len(fake.side_questions)
        events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=message,
                                                                      model=MODEL, language="en", verification="light"))))
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
        return events, [q for q in fake.side_questions[before:] if q.startswith("[Requirements]")]

    events, asked = turn(None, SHORT_LINES)
    cid = events[0]["conversation"]["id"]
    assert len(asked) == 1 and SHORT_LINES.splitlines()[1].lstrip("- ") in asked[0]
    panel = [e["file"] for e in events if e["type"] == "attachment" and e["file"].get("kind") == "requirements"][0]
    texts = [item["text"] for item in panel["items"]]
    assert texts[0] == "safe_div returns None when the divisor is zero"             # the model's list first
    assert "keep the result a float otherwise" in texts                              # the dropped bullet, added back
    assert any(item["kind"] == R.KEEP_TYPE and item.get("detail") == "float" for item in panel["items"])
    note = [m["content"] for messages in fake.calls for m in messages if str(m.get("content", "")).startswith(R.NOTE_TITLE)]
    assert note and "keep the result a float otherwise" in note[0]
    # Second turn of the same chat: one more question for the new request; off: no question at all
    _, asked2 = turn(cid, "Now also in calc.py:\n- add a docstring to safe_div\n- keep everything else as it is")
    assert len(asked2) == 1
    services.settings.agent.requirements_model_extraction = False
    _, asked3 = turn(cid, "And finally in calc.py:\n- add a type hint to safe_div\n- keep everything else as it is")
    assert asked3 == []
