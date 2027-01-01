"""
The translation tools' schemas are their real contract under strict argument validation
(engine/domains/humanities/translation/tool_schemas.py): the call shapes the tools and their tests use pass, the
per-action catalogue names what each action requires, and wrong shapes are refused before the tool runs.
"""

from __future__ import annotations

import pytest

from engine.domains.humanities.translation.tools import (
    TranslationApplyTool, TranslationFileTool, TranslationMemoryTool, TranslationMTTool, TranslationQATool,
    TranslationTermsTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_help


def _violations(tool, arguments) -> list[str]:
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (TranslationFileTool(), {"path": "app.po", "show": "drafts"}),
    (TranslationFileTool(), {"path": "carlegid:de"}),
    (TranslationApplyTool(), {"path": "app.po", "translations": {"Save the file.": "Salva il file.",
                                                                  "n files": {"one": "un file", "other": "%d file"}},
                              "target_language": "it"}),
    (TranslationApplyTool(), {"path": "app.po", "export": "xliff", "source_language": "en", "target_language": "de"}),
    (TranslationMemoryTool(), {"action": "list"}),
    (TranslationMemoryTool(), {"action": "lookup", "segments": ["The printer is off."], "source_language": "en",
                               "target_language": "it"}),
    (TranslationMemoryTool(), {"action": "add", "pairs": [["Hello", "Ciao"]]}),
    (TranslationMemoryTool(), {"action": "import", "path": "old.tmx", "threshold": "80"}),
    (TranslationTermsTool(), {"action": "add", "terms": [["printer", "stampante", "forbidden"]]}),
    (TranslationTermsTool(), {"action": "export", "format": "csv", "source_language": "en", "target_language": "it"}),
    (TranslationQATool(), {"path": "it.po", "target_language": "it", "checks": ["placeholders", "numbers"]}),
    (TranslationQATool(), {"action": "back_check", "path": "it.po", "back_translations": {"k": "text"}}),
    (TranslationQATool(), {"action": "carlegid", "languages": ["it"]}),
    (TranslationMTTool(), {"action": "status"}),
    (TranslationMTTool(), {"texts": ["Hello"], "source_language": "en", "target_language": "it"}),
])
def test_real_call_shapes_pass(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, field", [
    (TranslationFileTool(), {}, "path"),
    (TranslationMemoryTool(), {"action": "lookup"}, "segments"),
    (TranslationMemoryTool(), {"action": "pretranslate"}, "path"),
    (TranslationMemoryTool(), {"action": "lookup", "segments": ["x"], "threshold": 150}, "threshold"),
    (TranslationTermsTool(), {"action": "lookup"}, "text"),
    (TranslationQATool(), {"action": "back_check", "path": "it.po"}, "back_translations"),
    (TranslationQATool(), {"path": "it.po", "checks": ["spelling"]}, "checks"),
    (TranslationApplyTool(), {"path": "a.xml", "format": "xlf"}, "format"),
])
def test_wrong_shapes_are_refused_naming_the_field(tool, arguments, field):
    problems = _violations(tool, arguments)
    assert problems and any(field in problem for problem in problems)


def test_every_action_is_in_the_catalogue():
    for tool in (TranslationMemoryTool(), TranslationTermsTool(), TranslationQATool(), TranslationMTTool()):
        actions = tool.definition().input_schema["properties"]["action"]["enum"]
        assert set(actions) == set(tool.operations)
        assert all(f"- {action}:" in operation_help(tool) for action in actions)
