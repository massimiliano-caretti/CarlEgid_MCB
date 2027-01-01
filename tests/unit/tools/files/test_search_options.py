"""
search_code's grep options (T3): multiline, type, lines before / after, pages (offset / limit), hidden files; and
find_files' hidden switch. Each option runs through ripgrep AND the Python fallback (ripgrep monkeypatched away) with
the same answer; without the new arguments the answer and the ripgrep command line are those of before them.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.tools.files import search
from engine.tools.files.search import FindFilesTool, SearchCodeTool, context_sides
from engine.tools.framework.base import ToolContext

HAS_RIPGREP = search.ripgrep_executable() is not None
BACKENDS = [pytest.param(True, id="ripgrep", marks=pytest.mark.skipif(not HAS_RIPGREP, reason="ripgrep not installed")),
            pytest.param(False, id="python")]


@pytest.fixture()
def code(tmp_path):
    folder = tmp_path / "code"                     # tmp_path itself holds the isolated settings and data
    (folder / "pkg").mkdir(parents=True)
    (folder / "pkg" / "calls.py").write_text("def total(\n    price,\n    tax):\n    return price + tax\n\nx = 1\n",
                                             encoding="utf-8")
    (folder / "pkg" / "view.ts").write_text("function total(price) {\n  return price;\n}\n", encoding="utf-8")
    (folder / ".env").write_text("price = 'hidden'\n", encoding="utf-8")
    (folder / ".github").mkdir()
    (folder / ".github" / "ci.yml").write_text("price: 1\n", encoding="utf-8")
    (folder / ".git").mkdir()
    (folder / ".git" / "config").write_text("price = internal\n", encoding="utf-8")
    return folder


def make_context(services) -> ToolContext:
    async def emit(event):
        return None

    return ToolContext(conversation_id="search-options", model_name="m", services=services, emit=emit)


def search_code(services, arguments: dict):
    return asyncio.run(SearchCodeTool().run(arguments, make_context(services)))


def backend(monkeypatch, ripgrep: bool) -> None:
    if not ripgrep:
        monkeypatch.setattr(search, "ripgrep_executable", lambda: None)


def side(line: str, ripgrep: bool) -> str:
    """A context line as each backend writes it: ripgrep "path-4-text", the Python fallback (as always) "path:4-text"."""
    return line if ripgrep else line.replace(".py-", ".py:", 1)


# --------------------------------------------------------------------------- #
# Without the new arguments: the answer and the command of before
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("ripgrep", BACKENDS)
def test_absent_options_give_the_old_answer(services, code, monkeypatch, ripgrep):
    backend(monkeypatch, ripgrep)
    result = search_code(services, {"pattern": "price", "path": str(code)})
    header, *body = result.output.split("\n")
    assert header == f"Results in {code} (4 lines):"
    expected = ["pkg/calls.py:2:    price,", "pkg/calls.py:4:    return price + tax",
                "pkg/view.ts:1:function total(price) {", "pkg/view.ts:2:  return price;"]
    assert (body if ripgrep else sorted(body)) == expected                 # the Python walk keeps the folder's order
    around = search_code(services, {"pattern": "tax\\)", "path": str(code), "context_lines": 1})
    assert around.output == "\n".join([f"Results in {code} (3 lines):", side("pkg/calls.py-2-    price,", ripgrep),
                                       "pkg/calls.py:3:    tax):", side("pkg/calls.py-4-    return price + tax", ripgrep)])


@pytest.mark.parametrize("ripgrep", BACKENDS)
def test_over_the_cap_without_paging_keeps_the_old_trailer(services, tmp_path, monkeypatch, ripgrep):
    backend(monkeypatch, ripgrep)
    (tmp_path / "many").mkdir()
    (tmp_path / "many" / "a.txt").write_text("hit\n" * 130, encoding="utf-8")
    result = search_code(services, {"pattern": "hit", "path": str(tmp_path / "many")})
    assert result.output.startswith(f"Results in {tmp_path / 'many'} (130 lines):\na.txt:1:hit\n")
    assert result.output.endswith("a.txt:120:hit\n... 10 more results: narrow the search")


def test_the_ripgrep_command_without_options_is_unchanged(tmp_path, monkeypatch):
    commands = []

    class Done:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*command, **kwargs):
        commands.append(list(command))
        return Done()

    monkeypatch.setattr(search, "ripgrep_executable", lambda: "rg")
    monkeypatch.setattr(search.spawn, "start", fake_exec)               # ripgrep starts off the loop (PERF1)
    asyncio.run(search.run_search("x", tmp_path, "*.py", True, "content", 2))
    ignored = [f"--glob=!{d}" for d in sorted(search.IGNORED_DIRS)]
    assert commands == [["rg", "--no-heading", "--line-number", "--color", "never", "--max-columns", "300",
                         "--null", "--max-filesize", "2M", *ignored, "--ignore-case", "--glob=*.py", "--context", "2", "--sort",
                         "path", "--regexp", "x", str(tmp_path)]]
    commands.clear()
    options = search.SearchOptions(before=1, after=3, multiline=True, file_type="py", hidden=True)
    asyncio.run(search.run_search("x", tmp_path, "*", False, "content", options=options))
    assert commands == [["rg", "--no-heading", "--line-number", "--color", "never", "--max-columns", "300",
                         "--null", "--max-filesize", "2M", *ignored, "--multiline", "--multiline-dotall", "--type=py", "--glob=*",
                         "--hidden", "--glob=!.git", "--glob=!.hg", "--glob=!.svn", "--before-context", "1",
                         "--after-context", "3", "--sort", "path", "--regexp", "x", str(tmp_path)]]


# --------------------------------------------------------------------------- #
# multiline, type, before / after
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("ripgrep", BACKENDS)
def test_multiline_matches_across_lines(services, code, monkeypatch, ripgrep):
    backend(monkeypatch, ripgrep)
    pattern = r"def total\(.*?\):"
    assert "No results" in search_code(services, {"pattern": pattern, "path": str(code)}).output
    result = search_code(services, {"pattern": pattern, "path": str(code), "multiline": True})
    assert result.output.splitlines()[1:] == ["pkg/calls.py:1:def total(", "pkg/calls.py:2:    price,",
                                              "pkg/calls.py:3:    tax):"]
    assert [hit["line"] for hit in result.structured["matches"]] == [1, 2, 3]
    counted = search_code(services, {"pattern": pattern, "path": str(code), "multiline": True, "mode": "count"})
    assert counted.structured["matches"] == [{"path": "pkg/calls.py", "count": 1}]


@pytest.mark.parametrize("ripgrep", BACKENDS)
def test_type_filters_by_language(services, code, monkeypatch, ripgrep):
    backend(monkeypatch, ripgrep)
    typed = search_code(services, {"pattern": "price", "path": str(code), "type": "ts", "mode": "files"})
    assert [hit["path"] for hit in typed.structured["matches"]] == ["pkg/view.ts"]
    python = search_code(services, {"pattern": "price", "path": str(code), "type": "py", "mode": "files"})
    assert [hit["path"] for hit in python.structured["matches"]] == ["pkg/calls.py"]
    unknown = search_code(services, {"pattern": "price", "path": str(code), "type": "klingon"})
    assert not unknown.ok and "unknown file type 'klingon'" in unknown.output and "glob" in unknown.output
    assert not search_code(services, {"pattern": "price", "path": str(code), "type": "--pre=x"}).ok


def test_a_type_without_ripgrep_outside_the_known_subset_says_so(services, code, monkeypatch):
    backend(monkeypatch, False)
    result = search_code(services, {"pattern": "price", "path": str(code), "type": "elm"})
    assert not result.ok and "without ripgrep" in result.output and "py" in result.output


@pytest.mark.parametrize("ripgrep", BACKENDS)
def test_before_and_after_context(services, code, monkeypatch, ripgrep):
    backend(monkeypatch, ripgrep)
    result = search_code(services, {"pattern": "tax\\)", "path": str(code), "context_lines": "0,2"})
    assert result.output.splitlines()[1:] == ["pkg/calls.py:3:    tax):",
                                              side("pkg/calls.py-4-    return price + tax", ripgrep),
                                              side("pkg/calls.py-5-", ripgrep)]
    before = search_code(services, {"pattern": "return price \\+", "path": str(code), "context_lines": "3,0"})
    assert before.output.splitlines()[1:] == [side("pkg/calls.py-1-def total(", ripgrep),
                                              side("pkg/calls.py-2-    price,", ripgrep),
                                              side("pkg/calls.py-3-    tax):", ripgrep),
                                              "pkg/calls.py:4:    return price + tax"]


def test_context_sides_parsing():
    assert context_sides(None) == (0, 0) and context_sides(3) == (3, 3) and context_sides("2") == (2, 2)
    assert context_sides(99) == (5, 5)                        # one number: clamped 0-5, as before
    assert context_sides(2.5) == (2, 2) and context_sides("") == (0, 0)
    assert context_sides("2,10") == (2, 10) and context_sides(" 1 , 40 ") == (1, 20)
    assert context_sides("many") == (0, 0) and context_sides("-3,x") == (0, 0)


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("ripgrep", BACKENDS)
def test_offset_and_limit_page_through_the_results(services, tmp_path, monkeypatch, ripgrep):
    backend(monkeypatch, ripgrep)
    folder = tmp_path / "many"
    folder.mkdir()
    (folder / "a.txt").write_text("".join(f"hit {n}\n" for n in range(1, 451)), encoding="utf-8")
    first = search_code(services, {"pattern": "hit", "path": str(folder), "limit": 100})
    lines = first.output.splitlines()
    assert lines[0] == f"Results in {folder} (450 lines, 1-100 shown):" and lines[1] == "a.txt:1:hit 1"
    assert lines[-1] == "... 350 more: call again with offset=100" and len(first.structured["matches"]) == 100
    second = search_code(services, {"pattern": "hit", "path": str(folder), "offset": 100, "limit": 100})
    assert second.output.splitlines()[1] == "a.txt:101:hit 101"
    widest = search_code(services, {"pattern": "hit", "path": str(folder), "offset": 0, "limit": 9999})
    assert "1-400 shown" in widest.output and widest.output.endswith("... 50 more: call again with offset=400")
    last = search_code(services, {"pattern": "hit", "path": str(folder), "offset": 440})
    assert last.output.splitlines()[-1] == "a.txt:450:hit 450" and "more" not in last.output
    past = search_code(services, {"pattern": "hit", "path": str(folder), "offset": 999})
    assert past.ok and "none from offset 999" in past.output and past.structured["matches"] == []


def test_a_page_runs_ripgrep_once(services, tmp_path, monkeypatch):
    if not HAS_RIPGREP:
        pytest.skip("ripgrep not installed")
    real, calls = search.spawn.start, []

    async def counting(*command, **kwargs):
        calls.append(command)
        return await real(*command, **kwargs)

    (tmp_path / "many").mkdir()
    (tmp_path / "many" / "a.txt").write_text("hit\n" * 300, encoding="utf-8")
    monkeypatch.setattr(search.spawn, "start", counting)
    search_code(services, {"pattern": "hit", "path": str(tmp_path / "many"), "offset": 150, "limit": 50})
    assert len(calls) == 1


# --------------------------------------------------------------------------- #
# Hidden files
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("ripgrep", BACKENDS)
def test_hidden_includes_dotfiles_but_never_git(services, code, monkeypatch, ripgrep):
    backend(monkeypatch, ripgrep)
    plain = search_code(services, {"pattern": "price", "path": str(code), "mode": "files"})
    assert sorted(hit["path"] for hit in plain.structured["matches"]) == ["pkg/calls.py", "pkg/view.ts"]
    for glob in (None, "*"):                                # '*' must not bring .git back (a later glob wins in rg)
        hidden = search_code(services, {"pattern": "price", "path": str(code), "mode": "files", "hidden": True,
                                        **({"glob": glob} if glob else {})})
        assert sorted(hit["path"] for hit in hidden.structured["matches"]) == [".env", ".github/ci.yml",
                                                                                "pkg/calls.py", "pkg/view.ts"]


def test_hidden_asks_first_like_read_file_on_a_dotfile(services, code):
    tool, context = SearchCodeTool(), make_context(services)
    assert not tool.requires_confirmation({"pattern": "x", "path": str(code)}, context)
    assert tool.requires_confirmation({"pattern": "x", "path": str(code), "hidden": True}, context)
    assert tool.requires_confirmation({"pattern": "x", "path": str(code), "hidden": "true"}, context)
    assert not tool.requires_confirmation({"pattern": "x", "path": str(code), "hidden": False}, context)


def test_find_files_hidden_lists_dot_folders_but_never_git(services, code):
    def listed(arguments):
        result = asyncio.run(FindFilesTool().run({"path": str(code), **arguments}, make_context(services)))
        return sorted(result.structured["files"])

    assert listed({}) == [".env", "pkg/calls.py", "pkg/view.ts"]               # as before: dot folders skipped
    assert listed({"hidden": True}) == [".env", ".github/ci.yml", "pkg/calls.py", "pkg/view.ts"]


def test_the_python_fallback_marks_a_hit_inside_another_hits_context_as_a_hit(services, code, monkeypatch):
    backend(monkeypatch, False)
    result = search_code(services, {"pattern": "price|tax", "path": str(code / "pkg" / "calls.py"), "context_lines": 1})
    assert [hit["line"] for hit in result.structured["matches"]] == [2, 3, 4]


def test_the_compact_options_string_spreads_into_the_named_arguments():
    from engine.tools.files.search import SearchCodeTool, with_options

    spread = with_options({"pattern": "x", "options": "multiline, hidden type=py before=2 after=4 offset=120 junk"})
    assert spread == {"pattern": "x", "multiline": True, "hidden": True, "type": "py", "offset": "120",
                      "context_lines": "2,4"}
    assert with_options({"pattern": "x", "options": "offset=5", "offset": 9})["offset"] == 9    # a named one wins
    assert with_options({"pattern": "x"}) == {"pattern": "x"}
    assert set(SearchCodeTool().input_schema["properties"]) == {"pattern", "path", "glob", "ignore_case",
                                                                 "context_lines", "mode", "options"}
    assert SearchCodeTool().requires_confirmation({"pattern": "x", "options": "hidden"}, None) is True
