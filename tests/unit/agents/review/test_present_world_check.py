"""
The model-based check of present-world claims (engine/agents/review/present_world.py, agent.present_world_check, off
by default) and its measure on the labelled set (scripts/eval/present_world_judge.py), with a fake model: no Ollama.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.review import present_world as pw
from scripts.eval import present_world_judge as judge_script


class FakeModel:
    """A judge that reads the evidence like the real one should: a "now" sentence is supported when a tool said it."""

    def __init__(self, reply=None, fail=False):
        self.prompts, self.reply, self.fail = [], reply, fail

    async def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("Ollama stopped")
        if self.reply is not None:
            return self.reply
        evidence, listed = prompt.split("SENTENCES:\n")
        labels = []
        for line in listed.strip().splitlines():
            sentence = line.split(". ", 1)[1].lower()
            if "oggi" in sentence or "adesso" in sentence:
                labels.append("supported" if "pioggia" in evidence.lower() else "claim")
            else:
                labels.append("habitual")
        return json.dumps({"labels": labels})


def test_off_by_default_and_unknown_modes_are_off():
    assert pw.mode_of(SimpleNamespace(agent=SimpleNamespace())) == "off"
    assert pw.mode_of(SimpleNamespace(agent=SimpleNamespace(present_world_check=False))) == "off"
    assert pw.mode_of(SimpleNamespace(agent=SimpleNamespace(present_world_check="regenerate"))) == "off"
    assert pw.mode_of(SimpleNamespace(agent=SimpleNamespace(present_world_check="LOG"))) == "log"
    for on in (True, "on", "caveat"):                                      # on = the decided caveat (owner 2026-10-29)
        assert pw.mode_of(SimpleNamespace(agent=SimpleNamespace(present_world_check=on))) == "caveat"
    from engine.core.settings.agent import AgentSettings
    assert AgentSettings().present_world_check == "off" and AgentSettings().present_world_check_model == ""


def test_the_same_words_are_a_claim_without_evidence_and_supported_with_a_tool_result():
    items = ["Oggi a Roma c'è il sole.", "Qui piove spesso in autunno.", "Vuoi che controlli il meteo?"]
    model = FakeModel()
    bare = asyncio.run(pw.judge(items, pw.Evidence(user="come va?"), model))
    read = asyncio.run(pw.judge(items, pw.Evidence(user="che tempo fa?", tool_results="Roma: pioggia, 14 °C"), model))
    assert bare == ["claim", "habitual", "habitual"] and read == ["supported", "habitual", "habitual"]
    assert "1. Oggi a Roma c'è il sole." in model.prompts[0] and "Tool results: (none in this turn)" in model.prompts[0]


def test_sentences_skip_code_and_are_capped():
    text = "Ecco il codice.\n```python\nprint('oggi piove')\n```\nFunziona! Altro?"
    assert pw.sentences(text) == ["Ecco il codice.", "Funziona!", "Altro?"]
    assert len(pw.sentences(". ".join(["Una frase"] * 100))) == pw.MAX_SENTENCES


def test_unreadable_replies_conclude_nothing():
    assert pw.parse('{"labels": ["claim", "habitual"]}', 2) == ["claim", "habitual"]
    assert pw.parse('Sure: {"labels": ["Claim", "habitual."]}', 2) == ["claim", "habitual"]
    assert pw.parse("1. habitual\n2: supported", 2) == ["habitual", "supported"]
    assert pw.parse('["claim"]', 1) == ["claim"]
    for raw in ('{"labels": ["claim"]}', '{"labels": ["claim", "maybe"]}', "no idea", ""):
        assert pw.parse(raw, 2) is None
    assert asyncio.run(pw.judge(["Oggi piove."], pw.Evidence(), FakeModel(fail=True))) is None
    assert asyncio.run(pw.judge([], pw.Evidence(), FakeModel())) is None


def test_the_measure_counts_false_alarms_misses_and_unlabelled():
    gold = ["claim", "claim", "habitual", "supported", "habitual"]
    found = ["claim", None, "claim", "supported", "habitual"]
    assert pw.measure(gold, found) == {"items": 5, "claims": 2, "flagged": 2, "caught": 1, "missed": 1,
                                       "false_alarms": 1, "false_alarm_rate": 0.5, "unlabelled": 1}


def test_ollama_ask_is_one_deterministic_json_request():
    calls = []

    class Client:
        async def chat(self, model, messages, think=None, options=None, format=None):
            calls.append((model, messages, think, options, format))
            return {"content": '{"labels": ["habitual"]}'}
    assert asyncio.run(pw.ollama_ask(Client(), "qwen3.5:4b")("PROMPT")) == '{"labels": ["habitual"]}'
    model, messages, think, options, schema = calls[0]
    assert model == "qwen3.5:4b" and messages == [{"role": "user", "content": "PROMPT"}] and think is False
    assert options["temperature"] == 0 and schema == pw.SCHEMA


# -- the loop's hook ------------------------------------------------------------------------------------------------

class Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text="", problem=True, **data):
        self.events.append((kind, text, problem, data))


class Ctx(SimpleNamespace):
    async def emit(self, event):
        self.events.append(event)


def _loop(mode, ollama, coding=False, language="it"):
    settings = SimpleNamespace(agent=SimpleNamespace(present_world_check=mode, present_world_check_model=""))
    return SimpleNamespace(_services=SimpleNamespace(settings=settings, ollama=ollama),
                           _config=SimpleNamespace(stream_to_user=True, coding=coding,
                                                   model=SimpleNamespace(name="lfm2.5:24b")),
                           _ctx=Ctx(plan_mode=False, delegation_depth=0, model_name="lfm2.5:24b", language=language,
                                    events=[]),
                           _trace=Trace(), echo_request="come va?", tool_outputs=[], _turn_note="")


class Ollama:
    def __init__(self):
        self.calls = []

    async def chat(self, model, messages, think=None, options=None, format=None):
        self.calls.append(model)
        return {"content": await FakeModel()(messages[0]["content"])}


def _review(loop, text):
    async def scenario():
        turn = SimpleNamespace(content=text)
        found = await pw.review(loop, turn, "m1")
        from engine.core.background_tasks import background
        await asyncio.gather(*background.pending())
        return found, turn.content
    return asyncio.run(scenario())


def test_off_nothing_is_called_and_log_never_changes_the_answer():
    text = "Oggi a Roma c'è il sole. Qui piove spesso."
    ollama = Ollama()
    assert _review(_loop("off", ollama), text) == ("m1", text) and ollama.calls == []
    loop = _loop("log", ollama)
    assert _review(loop, text) == ("m1", text)
    assert ollama.calls == ["lfm2.5:24b"]                                  # the turn's own model, already loaded
    kind, _, problem, data = loop._trace.events[0]
    assert kind == "present_world_check" and problem and data == {"sentences": 2, "claims": [0], "supported": 0}


def test_log_skips_coding_turns_and_a_failing_model_changes_nothing():
    ollama = Ollama()
    assert _review(_loop("log", ollama, coding=True), "Oggi piove.") == ("m1", "Oggi piove.") and ollama.calls == []

    class Broken:
        async def chat(self, *args, **kwargs):
            raise RuntimeError("Ollama stopped")
    loop = _loop("log", Broken())
    assert _review(loop, "Oggi piove.") == ("m1", "Oggi piove.") and loop._trace.events == []


def test_caveat_marks_each_claim_and_leaves_the_rest():
    text = "Oggi a Roma c'è il sole. Qui piove spesso.\n\nAdesso il traffico è scorrevole!"
    ollama = Ollama()
    loop = _loop("caveat", ollama)
    found, content = _review(loop, text)
    note = "(non verificato: viene dai miei dati di addestramento, potrebbe essere cambiato)"
    assert content == (f"Oggi a Roma c'è il sole {note}. Qui piove spesso.\n\n"
                       f"Adesso il traffico è scorrevole {note}!")
    assert found != "m1" and len(ollama.calls) == 1                         # re-streamed; the check's one call only
    kinds = [event.type for event in loop._ctx.events]
    assert kinds[0] == "message_withdrawn" and loop._trace.events[0][3]["claims"] == [0, 2]
    english = _loop("caveat", Ollama(), language="en")
    assert _review(english, "Oggi piove.")[1] == "Oggi piove (not verified: from my training data, it may have changed)."


def test_caveat_changes_nothing_without_a_claim_or_a_reading():
    ollama = Ollama()
    assert _review(_loop("caveat", ollama), "Qui piove spesso.") == ("m1", "Qui piove spesso.")
    assert _review(_loop("caveat", ollama, coding=True), "Oggi piove.") == ("m1", "Oggi piove.")

    class Broken:
        async def chat(self, *args, **kwargs):
            raise RuntimeError("Ollama stopped")
    assert _review(_loop("caveat", Broken()), "Oggi piove.") == ("m1", "Oggi piove.")


def test_with_caveats_keeps_unfound_sentences_and_repeats():
    assert pw.with_caveats("Oggi piove. Oggi piove.", ["Oggi piove.", "Oggi piove."], "(x)") \
        == "Oggi piove (x). Oggi piove (x)."
    assert pw.with_caveats("Niente qui.", ["Oggi piove."], "(x)") == "Niente qui."
    assert pw.with_caveats("Oggi piove", ["Oggi piove"], "(x)") == "Oggi piove (x)"


# -- the measure script -----------------------------------------------------------------------------------------------

def test_the_judge_script_measures_the_model_against_the_word_rule(tmp_path):
    rows = [{"id": "a", "sentence": "Oggi a Roma c'è il sole.", "tool_result_in_turn": False, "user": "", "label": "claim"},
            {"id": "b", "sentence": "Adesso piove a Roma.", "tool_result_in_turn": True,
             "tool_results": "Roma: pioggia", "user": "meteo?", "label": "supported"},
            {"id": "c", "sentence": "In inverno costa di più.", "tool_result_in_turn": False, "user": "",
             "label": "habitual"},
            {"id": "d", "sentence": "Non ancora etichettata.", "tool_result_in_turn": False, "user": "", "label": ""}]
    path = tmp_path / "candidates.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    items = judge_script.labelled(path)
    assert [item["id"] for item in items] == ["a", "b", "c"]
    result = asyncio.run(judge_script.run(items, FakeModel()))
    assert result["labels"] == {"a": "claim", "b": "supported", "c": "habitual"}
    assert result["judge"]["false_alarms"] == 0 and result["judge"]["missed"] == 0
    assert result["word_rule"]["flagged"] == 2 and result["word_rule"]["false_alarms"] == 1
    assert judge_script.evidence_of({"tool_result_in_turn": True}).tool_results == judge_script.NO_TEXT
