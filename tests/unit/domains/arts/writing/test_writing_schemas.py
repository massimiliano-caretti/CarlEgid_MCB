"""
The writing tools' schemas are their real contract under strict argument validation: the calls models really make
(a comma-separated checks string, a string for a list, numbers as text, an enum in another case, a contributor
without role) still validate, what run() cannot do without is refused, and the writing_print catalogue checks each
action's own arguments.
"""

from __future__ import annotations

import pytest

from engine.domains.arts.writing import tools as writing_tools
from engine.tools.framework.arguments import tool_argument_check


def _check(tool_class, arguments: dict):
    return tool_argument_check(tool_class(), arguments, strict=True)


@pytest.mark.parametrize("tool_class, arguments", [
    (writing_tools.WritingReadabilityTool, {}),
    (writing_tools.WritingReadabilityTool, {"text": "Uno due tre.", "language": "it", "per_chapter": "false"}),
    (writing_tools.WritingStatsTool, {"path": "novel.md", "target_words": "80000", "deadline": "2026-12-31"}),
    (writing_tools.WritingProofreadTool, {"text": "x", "checks": "style, spelling"}),
    (writing_tools.WritingProofreadTool, {"text": "x", "checks": ["grammar", "spelling"]}),
    (writing_tools.WritingHeadlinesTool, {"variants": "Only one headline", "limit": "70", "news": "true"}),
    (writing_tools.WritingTranscriptTool, {"path": "talk.srt", "rename": {"SPEAKER_00": "Interviewer"},
                                           "style": "Script"}),
    (writing_tools.WritingConvertTool, {"path": "book.md", "to": ".DOCX"}),
    (writing_tools.WritingNewsExportTool, {"headline": "H", "body": "Text"}),
    (writing_tools.WritingOnixTool, {"title": "T", "isbn": "9788804668237",
                                     "contributors": [["Anna Rossi", "author"], "Marco Bianchi"], "price": "18.5"}),
    (writing_tools.WritingWordPressTool, {"title": "T", "markdown": "Body", "status": "Draft"}),
    (writing_tools.WritingMetreTool, {"text": "Nel mezzo del cammin di nostra vita"}),
    (writing_tools.WritingPrintTool, {"action": "cover", "trim": "6x9", "pages": "300", "paper": "color"}),
    (writing_tools.WritingPrintTool, {"action": "check", "trim": "a5", "path": "book.pdf", "bleed": True}),
    (writing_tools.WritingPrintTool, {"action": "build", "trim": "6x9", "path": "book.md", "font": "Libertinus"}),
    # values run() falls back from or clamps (bounds-consistency rule): accepted, not refused
    (writing_tools.WritingStatsTool, {"text": "x", "target_words": 0, "reading_wpm": 0}),
    (writing_tools.WritingStatsTool, {"text": "x", "reading_wpm": -5}),
    (writing_tools.WritingManuscriptTool, {"path": "novel.md", "chapter": 0}),
    (writing_tools.WritingHeadlinesTool, {"variants": ["A"], "limit": 0}),
    (writing_tools.WritingOnixTool, {"title": "T", "isbn": "9788804668237", "pages": 0,
                                     "contributors": [[], ["Anna", "author", "extra"]]}),
    (writing_tools.WritingPrintTool, {"action": "build", "trim": "6x9", "path": "book.md", "pages": 0}),
    (writing_tools.WritingPrintTool, {"action": "build", "trim": "6x9", "path": "book.md", "pages": 10}),
])
def test_calls_models_make_validate(tool_class, arguments):
    check = _check(tool_class, arguments)
    assert not check.violations, check.violations


@pytest.mark.parametrize("tool_class, arguments", [
    (writing_tools.WritingManuscriptTool, {"chapter": 2}),                 # path needed
    (writing_tools.WritingHeadlinesTool, {"variants": []}),                # at least one variant
    (writing_tools.WritingProofreadTool, {"checks": ["punctuation"]}),     # not a check of the list
    (writing_tools.WritingTranscriptTool, {"path": "t.srt", "style": "novel"}),
    (writing_tools.WritingNewsExportTool, {"headline": "H"}),              # body needed
    (writing_tools.WritingPrintTool, {"action": "check", "trim": "6x9"}),  # check reads a PDF: path needed
    (writing_tools.WritingPrintTool, {"action": "build", "trim": "6x9"}),
    (writing_tools.WritingPrintTool, {"action": "cover"}),                 # trim needed
    # values run() rejects or would turn into a wrong result
    (writing_tools.WritingStatsTool, {"text": "x", "target_words": -1}),          # goal() raises
    (writing_tools.WritingManuscriptTool, {"path": "novel.md", "chapter": -1}),   # "chapter must be 1..N"
    (writing_tools.WritingHeadlinesTool, {"variants": ["A"], "limit": -1}),       # every variant "over the limit"
    (writing_tools.WritingOnixTool, {"title": "T", "isbn": "9788804668237", "pages": -3}),  # negative Extent
    (writing_tools.WritingOnixTool, {"title": "T", "isbn": "9788804668237", "price": -1}),  # negative price
    (writing_tools.WritingPrintTool, {"action": "cover", "trim": "6x9", "pages": 0}),       # a 0-inch spine
])
def test_calls_run_cannot_serve_are_refused(tool_class, arguments):
    assert _check(tool_class, arguments).violations


def test_print_catalogue_and_annotations():
    tool = writing_tools.WritingPrintTool()
    assert set(tool.operations) == set(tool.input_schema["properties"]["action"]["enum"]) == {"check", "build",
                                                                                              "cover"}
    assert tool.operations["build"].args["properties"]["pages"]["default"] == 200
    hints = {cls.name: cls().definition().annotations.to_mcp() for cls in writing_tools.AGENT_TOOLS}
    assert hints["writing_readability"] == {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
    assert hints["writing_epub"]["destructiveHint"] is False and hints["writing_epub"]["openWorldHint"] is False
    assert hints["writing_wordpress"]["openWorldHint"] is True and hints["writing_wordpress"]["idempotentHint"] is False


def test_print_cover_accepts_the_american_spelling(tmp_path):
    from engine.domains.arts.writing import printready

    assert printready.cover("6x9", 300, "color")["spine_in"] == printready.cover("6x9", 300, "colour")["spine_in"]
