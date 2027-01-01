"""An artifact asked for by name (engine/agents/tool_choice/tool_selector/keywords.py ARTIFACT_INTENT): the tools that
would make a file instead (create_spreadsheet, create_document, ...) are not offered, so a small local model publishes
the artifact; without the word, the file tools stay."""

import asyncio
from types import SimpleNamespace

from engine.agents.tool_choice.tool_selector import ToolSelector
from engine.agents.tool_choice.tool_selector.keywords import ARTIFACT_RIVALS


class _Registry:
    def all(self):
        return []

    def select(self, names, computer_access=True):
        return [SimpleNamespace(name=name) for name in names]

    def get(self, name):
        return SimpleNamespace(name=name)


def _names(text, coding=False):
    selector = ToolSelector(_Registry(), None, "embed")
    return [tool.name for tool in asyncio.run(selector.select(text, True, coding=coding))]


def test_an_artifact_by_name_leaves_out_the_file_tools():
    for text in ("Crea un artefatto foglio di calcolo con la spesa", "make an artifact: a spreadsheet of costs",
                 "Erstelle ein Artefakt: eine Präsentation"):
        names = _names(text)
        assert "artifact_publish" in names, text
        assert not set(names) & ARTIFACT_RIVALS, (text, set(names) & ARTIFACT_RIVALS)


def test_without_the_word_the_file_tools_stay():
    names = _names("crea un foglio di calcolo excel con la spesa")
    assert "create_spreadsheet" in names and "artifact_publish" not in names


def test_a_coding_turn_keeps_write_file():
    assert "write_file" in _names("write the artifact loader in engine/x.py", coding=True)


def test_a_voice_artifact_leaves_out_the_audio_file_tools():
    names = _names("crea un artefatto voce che legge questo testo con la voce di Sara")
    assert "artifact_publish" in names and "speak_with_voice" not in names and "text_to_audio" not in names
