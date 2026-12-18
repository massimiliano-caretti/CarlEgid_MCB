"""
Look before describing (the owner 2026-11-25, "controlla sempre prima"): the visual check's verdict is the ground truth
of the reply (engine/agents/loop/visual_check.py), and a reply telling what no look saw is withdrawn once
(engine/agents/loop/visual_claims.py, visual_words.py). The live cases of 25 November afternoon:
  - 16:54, a 27B model without vision and no vision model with room: the picture was skipped, and the reply told
    "luna con alone, stelle, nevicata in corso, abeti... due catene montuose", read from the code;
  - 15:56, a flat grey picture (the check: 2/5, "sfondo bianco vuoto") told as several mountains with shading and fog.
Rules, then both reproduced through the real ChatRunner (a scripted model, a fake run_python, a fake judge), a
generate_image picture looked at too, and an ordinary turn unchanged.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from PIL import Image

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.loop import visual_claims
from engine.agents.loop.visual_check import VisualState
from engine.agents.loop.visual_look import Look
from engine.agents.loop.visual_words import concepts, prose
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool, ToolResult
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline

LIVE = "voglio un immagine di una montagna innevata  costruiscila scrivendola in python"
INVENTED = ("Ecco il programma. L'immagine mostra una montagna principale innevata con cielo serale azzurro, luna con "
            "alone, stelle, nevicata in corso, abeti sulla neve e due catene montuose di sfondo.")
GREY = "Un triangolo grigio piatto su sfondo bianco."


def _loop(looks=(), unseen=(), min_score=4):
    agent = SimpleNamespace(visual_claims_check=True, visual_check_min_score=min_score)
    loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), _trace=None)
    loop._visual_check = VisualState(looks=list(looks), unseen=list(unseen))
    return loop


# --------------------------------------------------------------------------- #
# Rules
# --------------------------------------------------------------------------- #

def test_the_concepts_of_an_answer_in_any_language_and_never_its_code():
    assert concepts(INVENTED) >= {"mountain", "snow", "sky", "moon", "star", "snowfall", "tree", "night"}
    assert concepts("diverse montagne con ombreggiature e nebbia") == {"mountain", "shading", "fog"}
    assert concepts("A flat grey triangle on a white background.") == set()
    assert concepts("一座雪山，天空中有月亮") >= {"mountain", "snow", "moon"}
    assert concepts(prose("Fatto:\n```python\n# la luna e le stelle\ndraw.ellipse(moon)\n```")) == set()


def test_a_picture_never_seen_cannot_be_described():
    loop = _loop(unseen=["montagna_innevata.png"])
    assert "it was NOT looked at" in visual_claims.note(loop, INVENTED)
    honest = "Non l'ho guardata: lo script doveva disegnare una montagna innevata con la luna."
    assert visual_claims.note(loop, honest) == ""
    assert visual_claims.note(loop, "Fatto, il file è in outputs/.") == ""


def test_claims_beyond_what_was_seen():
    grey = _loop([Look("a.png", 2, False, ["sfondo bianco vuoto"], "", GREY)])
    note = visual_claims.note(grey, "Ecco: diverse montagne con ombreggiature e nebbia.")
    assert "fog, mountain, shading" in note and GREY.rstrip(".") in note
    good = _loop([Look("a.png", 5, True, [], "", "Una montagna innevata sotto un cielo azzurro con abeti.")])
    assert visual_claims.note(good, "Ecco la montagna innevata con il cielo e gli abeti.") == ""
    assert visual_claims.note(good, "Ecco la montagna innevata con la luna.") == ""       # one extra, a good score
    assert "moon" in visual_claims.note(good, "Ecco la montagna con la luna, le stelle e la nebbia.")
    assert visual_claims.note(_loop(), INVENTED) == ""                  # no picture in the turn: nothing to check
    off = _loop(unseen=["a.png"])
    off._services.settings.agent.visual_claims_check = False
    assert visual_claims.note(off, INVENTED) == ""


def test_a_closing_answer_loses_the_sentences_no_look_saw():
    loop = _loop(unseen=["montagna_innevata.png"])
    text = f"Scusami, ci ho messo troppo.\n\n{INVENTED}\n\n```python\n# luna\nprint(1)\n```"
    cleaned = visual_claims.cleaned(loop, text)
    assert "luna con alone" not in cleaned and "Scusami, ci ho messo troppo." in cleaned and "# luna" in cleaned
    assert visual_claims.cleaned(_loop(), text) == text


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

class PictureTool(Tool):
    """A tool that makes one picture: run_python (a script) or generate_image."""
    description = "Makes a picture"
    input_schema = {"type": "object", "properties": {"code": {"type": "string"}}, "required": []}
    read_only = True

    def __init__(self, name):
        self.name = name
        self.visual_output, self.visual_repair = ("any" if name == "run_python" else "image"), True

    async def run(self, arguments, context):
        path = context.workspace / "outputs" / "montagna_innevata.png"
        Image.new("RGB", (64, 48), (200, 200, 200)).save(path)
        return ToolResult(f"Exit code: 0\n--- produced files ---\n{path}", files=[path])


def _chat(services, scripts, verdicts, vision=True, tool="run_python"):
    services.permissions.set_policy(tool, "auto")
    scripted = offline(services, scripts, [PictureTool(tool)])
    model = ModelInfo(name=MODEL, capabilities=["tools", "thinking"] + (["vision"] if vision else []),
                      context_length=8192)

    async def get_model(name):
        return model if name == MODEL else None
    services.models.get = get_model
    looks = []

    async def chat(model_name, messages, tools=None, think=None, options=None, format=None, **kwargs):
        if str(messages[-1].get("content") or "").startswith("[Visual check by the system"):
            looks.append(messages[-1]["content"])
            return {"content": verdicts.pop(0)}
        return {"content": ""}
    services.ollama.chat = chat

    async def name():
        return "qwen3-vl:8b"

    async def never(*args, **kwargs):
        return False
    services.vision.model_name = name
    services.residency.is_resident = never
    services.residency.fits_alongside = never                 # a 27B model loaded: the vision model has no room
    runner = ChatRunner(services)
    row = services.conversations.create_conversation(model=MODEL)

    def turn(message):
        events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=row["id"], message=message, model=MODEL, language="it", verification="light"))))
        assert events[-1]["type"] == "done"
        return [m["content"] for m in services.conversations.list_messages(row["id"])
                if m["role"] == "assistant" and (m["content"] or "").strip()]
    return turn, scripted, looks


def _verdict(score, description):
    return json.dumps({"description": description, "score": score, "shows_request": score >= 3,
                       "defects": ["sfondo bianco vuoto"] if score < 3 else [], "fix": "dipingi un cielo"})


def test_the_1654_case_a_picture_nobody_could_look_at_is_never_described(services):
    honest = "Non l'ho guardata, perché qui non posso vederla: lo script doveva disegnare una montagna innevata."
    turn, scripted, looks = _chat(services, [[call_chunk("run_python", {"code": "x"})], [final_chunk(INVENTED)],
                                             [final_chunk(honest)]], [], vision=False)
    replies = turn(LIVE)
    assert looks == [] and replies == [honest]                                  # the invented reply never saved
    sent = [json.dumps(call, ensure_ascii=False) for call in scripted.calls]
    assert "montagna_innevata.png could NOT be looked at (no vision model with room" in sent[1]
    assert "it was NOT looked at in this turn" in sent[2]


def test_the_1556_case_a_grey_picture_is_told_as_it_was_seen(services):
    honest = "L'ho guardata: è solo un triangolo grigio su bianco, non quello che hai chiesto. La rifaccio meglio."
    turn, scripted, looks = _chat(services, [[call_chunk("run_python", {"code": "x"})],
                                             [final_chunk("Ecco: diverse montagne con ombreggiature e nebbia.")],
                                             [final_chunk(honest)]], [_verdict(2, GREY)])
    replies = turn(LIVE)
    assert len(looks) == 1 and replies == [honest]
    sent = [json.dumps(call, ensure_ascii=False) for call in scripted.calls]
    assert f"montagna_innevata.png, looked at: {GREY}" in sent[1] and "repair round" in sent[1]
    assert "did not see that" in sent[2] and "fog, mountain, shading" in sent[2]


def test_a_generated_image_is_looked_at_too_and_an_ordinary_turn_is_unchanged(services):
    seen = "Un gatto rosso su un divano blu."
    turn, scripted, looks = _chat(services, [[call_chunk("generate_image", {"code": ""})],
                                             [final_chunk("Ecco il gatto rosso sul divano.")],
                                             [final_chunk("La luna stasera è bellissima, vero?")]],
                                  [_verdict(5, seen)], tool="generate_image")
    assert turn("fammi una foto di un gatto rosso") == ["Ecco il gatto rosso sul divano."]
    assert len(looks) == 1 and "made by the image generator" in looks[0]
    before = len(scripted.calls)
    replies = turn("che bella serata")
    assert replies[-1] == "La luna stasera è bellissima, vero?" and len(scripted.calls) == before + 1
    assert "[Visual check]" not in json.dumps(scripted.calls[-1][-2:], ensure_ascii=False)
