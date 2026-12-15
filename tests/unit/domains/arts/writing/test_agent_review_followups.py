"""
Agent review I181 (writing, low finding): a file the writing tools cannot write (a full disk, a read-only folder)
is a clear failure, never an unhandled OSError.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.arts.writing import tools as writing_tools


@pytest.mark.parametrize("tool_class, arguments", [
    (writing_tools.WritingNewsExportTool, {"headline": "Headline", "body": "Body text."}),
    (writing_tools.WritingOnixTool, {"title": "A book", "isbn": "9788804668237"}),
])
def test_an_unwritable_output_is_a_clear_failure(tmp_path, monkeypatch, tool_class, arguments):
    module = __import__(tool_class.__module__, fromlist=["_outputs"])
    monkeypatch.setattr(module, "_outputs", lambda context, stem, suffix: tmp_path / "missing" / f"x{suffix}")
    result = asyncio.run(tool_class().run(arguments, SimpleNamespace(workspace=tmp_path)))
    assert not result.ok and "could not write" in result.output


def test_transcript_unwritable_output(tmp_path, monkeypatch):
    from engine.domains.arts.writing.tools import transcript

    source = tmp_path / "talk.srt"
    source.write_text("1\n00:00:01,000 --> 00:00:02,000\nSPEAKER_00: Hello there.\n", encoding="utf-8")
    monkeypatch.setattr(transcript, "_path", lambda arguments, context: Path(source))
    monkeypatch.setattr(transcript, "_outputs", lambda context, stem, suffix: tmp_path / "missing" / f"x{suffix}")
    result = asyncio.run(transcript.WritingTranscriptTool().run({"path": str(source)}, SimpleNamespace()))
    assert not result.ok and "could not write" in result.output
