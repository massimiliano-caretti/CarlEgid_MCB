"""Arguments whose meaning is plain although their shape is not the schema's (rematch traces 2026-12-23..25)."""

import asyncio

from engine.tools.files.files import ReadFileTool
from engine.tools.files.search import FindFilesTool, _patterns_of
from engine.tools.framework.arguments import tool_argument_check
from tests.unit.tools.files.test_coding_line_range_edit import make_context


def test_a_range_in_start_line_is_the_lines_it_means():
    for written in ("115,200", "115-200", "[115, 200]", "115:200"):
        check = tool_argument_check(ReadFileTool(), {"path": "a.py", "start_line": written}, strict=True)
        assert not check.violations and (check.arguments["start_line"], check.arguments["max_lines"]) == (115, 86), written
    kept = tool_argument_check(ReadFileTool(), {"path": "a.py", "start_line": "7"}, strict=True)
    assert kept.arguments == {"path": "a.py", "start_line": 7}
    assert tool_argument_check(ReadFileTool(), {"path": "a.py", "start_line": "20,3"}, strict=True).violations
    assert tool_argument_check(ReadFileTool(), {"path": "a.py", "start_line": "end"}, strict=True).violations


def test_several_patterns_in_one_string_find_the_files_of_each(services, tmp_path):
    for name in ("settings.ini", "app/config.py", "tests/test_a.py", "My notes 1.txt", "other.md"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("x")
    context = make_context(services, tmp_path)

    def found(pattern):
        result = asyncio.run(FindFilesTool().run({"path": str(tmp_path), "pattern": pattern}, context))
        assert result.ok, result.output
        return {name for name in ("settings.ini", "config.py", "test_a.py", "My notes 1.txt", "other.md") if name in result.output}

    assert found("**/*.ini **/*.toml **/config.py tests/test_*.py") == {"settings.ini", "config.py", "test_a.py"}
    assert found("*.ini, *.md") == {"settings.ini", "other.md"}
    assert found("My notes*.txt") == {"My notes 1.txt"}
    assert _patterns_of("**/*.py") == ["**/*.py"]
