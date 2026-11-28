"""update_working_memory with empty content and no section is refused: it used to blank the whole notepad."""

import asyncio
from types import SimpleNamespace

from engine.tools.personal.memory import UpdateWorkingMemoryTool


class _Notepad:
    def __init__(self):
        self.text = "## Goal\nkeep me"

    def get(self, _conversation):
        return self.text

    def set(self, _conversation, content):
        self.text = content
        return content


def _context(notepad):
    return SimpleNamespace(services=SimpleNamespace(working_memory=notepad), conversation_id="c1")


def test_empty_content_is_refused_and_keeps_the_notepad():
    notepad = _Notepad()
    for arguments in ({}, {"content": ""}, {"content": "  \n"}):
        result = asyncio.run(UpdateWorkingMemoryTool().run(arguments, _context(notepad)))
        assert not result.ok and result.error_kind == "invalid_input"
    assert notepad.text == "## Goal\nkeep me"


def test_content_is_written():
    notepad = _Notepad()
    assert asyncio.run(UpdateWorkingMemoryTool().run({"content": "## Goal\nnew"}, _context(notepad))).ok
    assert "new" in notepad.text
