"""
Look before describing: the visual check's verdict is the ground truth
of the reply (engine/agents/loop/visual_check.py), and a reply telling what no look saw is withdrawn once
(engine/agents/loop/visual_claims.py, visual_words.py). The cases:
  - a model without vision and no vision model with room: the picture is skipped, and the reply tells
    its details, read from the code;
  - a flat picture (the check: 2/5, an empty background) told as a rich scene.
Rules, then both through the real ChatRunner (a scripted model, a fake run_python, a fake judge), a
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

ASKED = "mi serve il disegno di una bicicletta in un cortile fallo in python"
INVENTED = ("Ecco il programma. L'immagine mostra una bicicletta rossa accanto a una casa, un prato con due alberi, "
            "una strada lungo il fiume, i riflessi della luce e un gatto sul muretto.")
FLAT = "Due cerchi neri su sfondo giallo."


def _loop(looks=(), unseen=(), min_score=4):
    agent = SimpleNamespace(visual_claims_check=True, visual_check_min_score=min_score)
    loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), _trace=None)
    loop._visual_check = VisualState(looks=list(looks), unseen=list(unseen))
    return loop


# --------------------------------------------------------------------------- #
# Rules
# --------------------------------------------------------------------------- #

def test_the_concepts_of_an_answer_in_any_language_and_never_its_code():
    assert concepts(INVENTED) >= {"house", "grass", "tree", "road", "water", "reflection", "light", "living"}
    assert concepts("due alberi con i riflessi della luce") == {"tree", "reflection", "light"}
    assert concepts("Two black circles on a yellow background.") == set()
    assert concepts("河边有一座房子和一棵树") >= {"water", "house", "tree"}
    assert concepts(prose("Fatto:\n```python\n# la casa e il prato\ndraw.rectangle(house)\n```")) == set()


def test_a_picture_never_seen_cannot_be_described():
    loop = _loop(unseen=["bicicletta_rossa.png"])
    assert "it was NOT looked at" in visual_claims.note(loop, INVENTED)
    honest = "Non l'ho guardata: lo script doveva disegnare una bicicletta davanti a una casa."
    assert visual_claims.note(loop, honest) == ""
    assert visual_claims.note(loop, "Fatto, il file è in outputs/.") == ""


def test_claims_beyond_what_was_seen():
    flat = _loop([Look("a.png", 2, False, ["sfondo giallo vuoto"], "", FLAT)])
    note = visual_claims.note(flat, "Ecco: due alberi con i riflessi della luce.")
    assert "light, reflection, tree" in note and FLAT.rstrip(".") in note
    good = _loop([Look("a.png", 5, True, [], "", "Una bicicletta in un prato con alberi sotto un cielo sereno.")])
    assert visual_claims.note(good, "Ecco la bicicletta nel prato con il cielo e gli alberi.") == ""
    assert visual_claims.note(good, "Ecco la bicicletta nel prato con la casa.") == ""       # one extra, a good score
    assert "house" in visual_claims.note(good, "Ecco la strada con la casa, il fiume e la luce.")
    assert visual_claims.note(_loop(), INVENTED) == ""                  # no picture in the turn: nothing to check
    off = _loop(unseen=["a.png"])
    off._services.settings.agent.visual_claims_check = False
    assert visual_claims.note(off, INVENTED) == ""


def test_a_closing_answer_loses_the_sentences_no_look_saw():
    loop = _loop(unseen=["bicicletta_rossa.png"])
    text = f"Scusami, non ho finito in tempo.\n\n{INVENTED}\n\n```python\n# casa\nprint(1)\n```"
    cleaned = visual_claims.cleaned(loop, text)
    assert "i riflessi della luce" not in cleaned and "# casa" in cleaned
    assert "Scusami, non ho finito in tempo." in cleaned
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
        path = context.workspace / "outputs" / "bicicletta_rossa.png"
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
    services.residency.fits_alongside = never                 # a big model loaded: the vision model has no room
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
                       "defects": ["sfondo giallo vuoto"] if score < 3 else [], "fix": "disegna la bicicletta"})


def test_a_picture_nobody_could_look_at_is_never_described(services):
    honest = "Non l'ho guardata, perché qui non posso vederla: lo script doveva disegnare una bicicletta."
    turn, scripted, looks = _chat(services, [[call_chunk("run_python", {"code": "x"})], [final_chunk(INVENTED)],
                                             [final_chunk(honest)]], [], vision=False)
    replies = turn(ASKED)
    assert looks == [] and replies == [honest]                                  # the invented reply never saved
    sent = [json.dumps(call, ensure_ascii=False) for call in scripted.calls]
    assert "bicicletta_rossa.png could NOT be looked at (no vision model with room" in sent[1]
    assert "it was NOT looked at in this turn" in sent[2]


def test_a_flat_picture_is_told_as_it_was_seen(services):
    honest = "L'ho guardata: sono solo due cerchi neri su giallo, non quello che hai chiesto. La rifaccio meglio."
    turn, scripted, looks = _chat(services, [[call_chunk("run_python", {"code": "x"})],
                                             [final_chunk("Ecco: due alberi con i riflessi della luce.")],
                                             [final_chunk(honest)]], [_verdict(2, FLAT)])
    replies = turn(ASKED)
    assert len(looks) == 1 and replies == [honest]
    sent = [json.dumps(call, ensure_ascii=False) for call in scripted.calls]
    assert f"bicicletta_rossa.png, looked at: {FLAT}" in sent[1] and "repair round" in sent[1]
    assert "did not see that" in sent[2] and "light, reflection, tree" in sent[2]


def test_a_generated_image_is_looked_at_too_and_an_ordinary_turn_is_unchanged(services):
    seen = "Un cane nero in un prato."
    turn, scripted, looks = _chat(services, [[call_chunk("generate_image", {"code": ""})],
                                             [final_chunk("Ecco il cane nero nel prato.")],
                                             [final_chunk("Sì, la luce sul fiume è bellissima, vero?")]],
                                  [_verdict(5, seen)], tool="generate_image")
    assert turn("fammi una foto di un cane nero") == ["Ecco il cane nero nel prato."]
    assert len(looks) == 1 and "made by the image generator" in looks[0]
    before = len(scripted.calls)
    replies = turn("che bella giornata")
    assert replies[-1] == "Sì, la luce sul fiume è bellissima, vero?" and len(scripted.calls) == before + 1
    assert "[Visual check]" not in json.dumps(scripted.calls[-1][-2:], ensure_ascii=False)
