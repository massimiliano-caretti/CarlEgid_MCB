"""
The animated explanation kind (kinds/explainer.py, explainer_text.py): shapes and steps read leniently from one line
each, placed by code in a wide and a narrow frame, drawn as a diagram only (never a picture), every shape and arrow
knowing its step, the steps listed as text, the exports; and the refusal of a turn about news or real events
(engine/tools/artifacts/kind_steps.py): an animation of a real event would show what nobody saw.
"""

from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import examples, kinds
from engine.assistant.artifacts.kinds import explainer
from engine.assistant.artifacts.kinds.explainer_text import NARROW, WIDE, mode, parse, placed, to_markdown, wrapped
from engine.tools.artifacts import kind_steps

SOURCE = """```
# How rain forms
Water goes up as vapour and comes down as rain.

layout: flow
cerchio: Sea | where it starts
box: Cloud
rombo: Cold air?

1. Sea -> Cloud [vapour] | The Sun **warms** the sea.
2. Cloud -> Cold air? -> Rain [drops] | The cloud meets cold air.
3. Rain, Sea | The rain falls back.
step 4: Sea <- Rain: the loop closes
5. | Then it starts again.
A plain line is a caption too.
```"""


def test_shapes_and_steps_are_read_leniently_and_written_back():
    data = parse(SOURCE)
    assert data["title"] == "How rain forms" and data["subtitle"].startswith("Water goes up")
    assert [(shape["name"], shape["form"], shape["note"]) for shape in data["shapes"]] == [
        ("Sea", "circle", "where it starts"), ("Cloud", "box", ""), ("Cold air?", "diamond", ""), ("Rain", "box", "")]
    steps = data["steps"]
    assert steps[0] == {"edges": [["s0", "s1", "vapour", "to"]], "focus": ["s0", "s1"],
                        "caption": "The Sun warms the sea.", "say": ""}
    assert steps[1]["edges"] == [["s1", "s2", "", "to"], ["s2", "s3", "drops", "to"]]
    assert steps[2] == {"edges": [], "focus": ["s3", "s0"], "caption": "The rain falls back.", "say": ""}
    assert steps[3]["edges"] == [["s0", "s3", "", "back"]] and steps[3]["caption"] == "the loop closes"
    assert [step["caption"] for step in steps[4:]] == ["Then it starts again.", "A plain line is a caption too."]
    assert parse(to_markdown(data)) == data
    assert parse("# T\nlayout: ciclo\nA -> B\n")["layout"] == "circle"


def test_the_layout_is_computed_for_a_wide_and_a_narrow_frame():
    data = parse(SOURCE)
    assert mode(data) == "flow"
    wide, narrow = placed(data, True), placed(data, False)
    assert wide["s0"][0] < wide["s1"][0] < wide["s2"][0] < wide["s3"][0]          # left to right along the arrows
    assert narrow["s0"][1] < narrow["s1"][1] < narrow["s2"][1] < narrow["s3"][1]  # top to bottom on a phone
    for found, (width, height) in ((wide, WIDE), (narrow, NARROW)):
        assert all(0 < x < width and 0 < y < height for x, y in found.values())
    ring = parse("# Ring\nA -> B | 1\nB -> C | 2\nC -> A | 3\n")
    assert mode(ring) == "circle"
    assert mode(parse("# Row\nbox: A\nbox: B\nA | one\n")) == "row"
    assert wrapped("A rather long name for a single small shape here") == ["A rather long", "name for a", "single small s…"]


def test_the_page_is_a_diagram_with_its_steps_and_never_a_picture():
    page = explainer.render({"explainer.md": SOURCE})["index.html"].decode("utf-8")
    assert page.count('<svg class="ex-svg') == 2 and 'class="ex-svg ex-narrow"' in page
    assert page.count('class="ex-s ex-circle') == 2 and page.count('data-step="2" data-way="to"') == 4
    assert page.count('<button type="button" class="ex-step"') == 6 and "The Sun warms the sea." in page
    assert '<div class="ex-bar" hidden>' in page and "marker-start" in page
    assert not re.search(r"<(?:img|image|foreignObject|video)\b", page)
    hostile = explainer.render({"explainer.md": "# <img src=x onerror=alert(1)>\nbox: <b>x</b>\n<b>x</b> | <i>c</i>\n"})
    text = hostile["index.html"].decode("utf-8")
    assert "<img src=x" not in text and "&lt;b&gt;x&lt;/b&gt;" in text and "<i>c</i>" not in text
    empty = explainer.render({"explainer.md": "# Nothing yet\n"})["index.html"].decode("utf-8")
    assert "has no steps yet" in empty and "<svg class=\"ex-svg" not in empty


def test_validation_exports_and_the_showcase_example():
    assert explainer.validate({"explainer.md": SOURCE}) == []
    assert "needs explainer.md" in explainer.validate({})[0]
    assert "no step found" in explainer.validate({"explainer.md": "# T\nbox: A\nbox: B\n"})[0]
    assert kinds.blank("explainer", "Rain")["explainer.md"].startswith("# Rain")
    md = kinds.export("explainer", "md", {"explainer.md": SOURCE}, "Rain").content.decode()
    assert parse(md) == parse(SOURCE)
    svg = kinds.export("explainer", "svg", {"explainer.md": SOURCE}, "Rain")
    assert svg.ok and svg.media_type == "image/svg+xml" and svg.content.startswith(b"<svg") and b"<style>" in svg.content
    assert b'class="ex-e ex-on"' in svg.content and b"data-t-label" not in svg.content
    assert len(json.loads(kinds.export("explainer", "json", {"explainer.md": SOURCE}, "Rain").content)["steps"]) == 6
    files = examples.source("heat_pump_explainer")
    assert explainer.validate(files) == [] and mode(parse(files["explainer.md"])) == "circle"


def _context(request: str = ""):
    return SimpleNamespace(delegation=SimpleNamespace(request_text=request) if request else None, conversation_id="c")


@pytest.mark.parametrize("request_text, title", [
    ("spiegami con un'animazione cosa è successo ieri a Roma", "Rain"),
    ("an animated explanation of today's news", "Rain"),
    ("explain it with an animation", "The headlines of the day"),
    ("animami la notizia del giorno", "Notizia"),
])
def test_an_explanation_of_news_or_real_events_is_refused(request_text, title):
    files = [{"path": "explainer.md", "content": f"# {title}\nA -> B | one\n"}]
    with pytest.raises(kind_steps.Refused, match="never shows news"):
        asyncio.run(kind_steps.prepared("explainer", files, _context(request_text)))


def test_an_explanation_of_a_concept_passes_unchanged():
    files = [{"path": "explainer.md", "content": "# Breaking down a sugar\nSugar -> Energy | one\n"}]
    assert asyncio.run(kind_steps.prepared("explainer", files, _context("explain how cells get energy"))) == (files, "")
    assert asyncio.run(kind_steps.prepared("explainer", files, _context())) == (files, "")
