"""
The owner's Viterbo deck (2026-11-16): the 9B model wrote "--- Slide [content]" separators, which ended up inside the
slides; an op with at="title" was refused; and generate_image, enabled by find_tools, was blocked as a repeated failure.
"""

from engine.agents.loop import result_checks
from engine.assistant.artifacts.edits import slides_ops
from engine.assistant.artifacts.kinds import slides_model as model
from engine.tools.framework.base import ToolResult


def test_labelled_separators_split_slides_and_never_show():
    source = ("# Deck\n\n--- Slide [title]\n<!-- layout: title -->\n# Natale\n## Village\n\n"
              "--- Slide 3 [content]\n# A\n\n- x\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
    deck = model.read({model.MARKDOWN_ENTRY: source.encode()})
    texts = [" ".join(slide.regions.values()) for slide in deck.slides]
    assert len(deck.slides) == 3 and deck.slides[1].layout == "title"
    assert not any("Slide [" in text or "Slide 3" in text for text in texts)
    assert "|---|---|" in deck.slides[2].regions["body"]                # a table rule is not a break


def test_at_title_means_the_first_slide():
    assert slides_ops._numbers("title", {}, 0) == [1] and slides_ops._numbers("copertina", {}, 0) == [1]


class _Trace:
    def event(self, *args, **kwargs):
        pass


class _Loop:
    def __init__(self):
        self._config = type("C", (), {"coding": False})()
        self._services = None
        self._trace = _Trace()
        self._tools = {"find_tools": type("T", (), {"read_only": True})()}
        self._hidden_tools = {}


def test_a_tool_not_available_is_not_remembered_and_find_tools_forgets():
    loop = _Loop()
    call = {"name": "generate_image", "arguments": {"prompt": "x"}}
    result_checks.after_call(loop, call, ToolResult.failure("ERROR: tool 'generate_image' not available. Tools: x"), False)
    assert result_checks.repeated(loop, call) is None
    other = {"name": "web_search", "arguments": {"query": "q"}}
    result_checks.after_call(loop, other, ToolResult.failure("ERROR: bad query"), False)
    assert result_checks.repeated(loop, other) is not None
    result_checks.after_call(loop, {"name": "find_tools", "arguments": {}}, ToolResult(output="Tools enabled"), False)
    assert result_checks.repeated(loop, other) is None


def test_styling_instructions_go_to_the_notes_not_on_the_slide():
    source = "# Natale\n## Village\n*Sfondo*: rosso cremisi con fiocchi\n**Font**: elegante\n\n---\n\n# A\n\n- x\n"
    deck = model.read({model.MARKDOWN_ENTRY: source.encode()})
    shown = " ".join(deck.slides[0].regions.values())
    assert "Sfondo" not in shown and "Font" not in shown and "rosso cremisi" in deck.slides[0].notes
