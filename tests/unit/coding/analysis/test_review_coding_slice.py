"""
Regression tests of the round-11 line-by-line review of engine/coding (localization, ripple, repo_index, lsp,
runtime_trace, language packs, ...): fixes that have no better home among the existing test files.
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
from pathlib import Path

import pytest

from engine.coding import language_packs
from engine.coding.repo_index import index as index_module

POSIX = sys.platform != "win32"


@pytest.mark.skipif(not POSIX, reason="the persistent shell test drives bash")
def test_shell_session_timeout_closes_the_shell(tmp_path):
    """A timed-out command must not keep running in the shell and leak its output into the next command."""
    from engine.coding.workspace import shell_sessions as S

    async def scenario():
        manager = S.ShellSessionManager()
        session = await manager.session("chat", tmp_path)
        try:
            code, _, _ = await session.run("sleep 30", 0.5)
            assert code is None
            assert not session.alive
            assert manager.current("chat") is None
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


def test_repo_index_closes_the_connection_when_the_schema_fails(tmp_path, monkeypatch):
    closed: list[bool] = []
    real_connect = sqlite3.connect

    class Tracked:
        def __init__(self, *args, **kwargs):
            self._conn = real_connect(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def __setattr__(self, name, value):
            if name == "_conn":
                object.__setattr__(self, name, value)
            else:
                setattr(self._conn, name, value)

        def executescript(self, script):
            raise sqlite3.DatabaseError("file is not a database")

        def close(self):
            closed.append(True)
            self._conn.close()

    monkeypatch.setattr(index_module.sqlite3, "connect", Tracked)
    with pytest.raises(sqlite3.DatabaseError):
        index_module.RepoIndex(tmp_path, tmp_path / "db" / "index.sqlite")
    assert closed == [True]


def test_pack_note_is_built_once_per_chat(tmp_path, monkeypatch):
    calls: list[Path] = []

    def note(root, settings):
        calls.append(root)
        return "## Pack note\nline"

    pack = language_packs.LanguagePack("fakepack", "Fake", lambda root: True, (), note)
    monkeypatch.setitem(language_packs._chats, "chat-n",
                        language_packs.ChatPack(str(tmp_path), "fakepack"))
    first = language_packs.chat_pack_note("chat-n", pack, tmp_path, None)
    second = language_packs.chat_pack_note("chat-n", pack, tmp_path, None)
    assert first == second == "## Pack note\nline"          # byte-identical turn note
    assert len(calls) == 1
    # A chat without a decision (or another project) is never served a stale note
    assert language_packs.chat_pack_note("other-chat", pack, tmp_path, None) == first
    assert len(calls) == 2


def test_pack_note_failure_is_not_cached(tmp_path, monkeypatch):
    attempts: list[int] = []

    def note(root, settings):
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("toolchain probe failed")
        return "ok"

    pack = language_packs.LanguagePack("fakepack2", "Fake", lambda root: True, (), note)
    monkeypatch.setitem(language_packs._chats, "chat-f", language_packs.ChatPack(str(tmp_path), "fakepack2"))
    assert language_packs.chat_pack_note("chat-f", pack, tmp_path, None) == ""
    assert language_packs.chat_pack_note("chat-f", pack, tmp_path, None) == "ok"


# --------------------------------------------------------------------------- localization

def test_go_frame_line_lookup_ignores_blank_lines_and_crlf():
    from engine.coding.analysis.localization import parse_stack_frames

    text = ("panic: boom\r\n\r\ngoroutine 1 [running]:\r\nmain.compute(0x1)\r\n\t/src/app/calc.go:12 +0x1d\r\n"
            "main.main()\r\n\t/src/app/main.go:5 +0x2a\r\n")
    frames = [f for f in parse_stack_frames(text) if f.language == "go"]
    assert [(f.file, f.line, f.function) for f in frames] == [("/src/app/calc.go", 12, "main.compute"),
                                                               ("/src/app/main.go", 5, "main.main")]


def test_range_pick_past_the_symbol_is_clamped_inside_it():
    from engine.coding.analysis.localization import SymbolInfo, parse_range_picks

    symbol = SymbolInfo("a.py", "f", "function", 1, 10)
    [location] = parse_range_picks("a.py:12-14 - off by one", [symbol])
    assert (location.start, location.end) == (10, 10)


def test_windows_absolute_trace_path_outside_the_project_is_not_a_namesake(tmp_path):
    from engine.coding.analysis.localization import map_to_repo

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "util.py").write_text("x = 1\n")
    assert map_to_repo("C:\\Python311\\Lib\\util.py", tmp_path, ["pkg/util.py"]) == ""


def test_bare_failing_test_file_is_not_read_as_a_function_name(tmp_path):
    from engine.coding.analysis.localization import ProjectFacts, rank_files

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n")
    (tmp_path / "py.py").write_text("def py():\n    return 1\n")       # a function named like the file suffix
    facts = ProjectFacts(tmp_path)
    result = rank_files(tmp_path, "FAILED tests/test_a.py\nplease fix", facts)
    assert "tests/test_a.py" in result.tests
    assert "py.py" not in result.tests


def test_frame_functions_alone_do_not_count_as_mentions(tmp_path):
    from engine.coding.analysis.localization import ProjectFacts, rank_files

    (tmp_path / "app.py").write_text("def handler():\n    return 1 / 0\n")
    facts = ProjectFacts(tmp_path)
    trace = 'Traceback (most recent call last):\n  File "app.py", line 2, in handler\nZeroDivisionError'
    result = rank_files(tmp_path, "fix the crash", facts, context_texts=[trace])
    assert "messages" in result.sources and "mentions" not in result.sources


# --------------------------------------------------------------------------- ripple

@pytest.mark.skipif(not POSIX, reason="directory symlinks need privileges on Windows")
def test_ripple_walk_does_not_follow_directory_symlinks(tmp_path):
    from engine.coding.analysis.ripple import Repo

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("x = 1\n")
    (tmp_path / "pkg" / "loop").symlink_to(tmp_path, target_is_directory=True)
    assert Repo(tmp_path, []).files == ["pkg/a.py"]


# --------------------------------------------------------------------------- reproduction

def test_materialize_never_writes_outside_the_isolated_copy(tmp_path):
    from engine.coding.analysis.reproduction import ReproductionTest, materialize

    copy = tmp_path / "copy"
    copy.mkdir()
    test = ReproductionTest(status="confirmed", path="../outside/test_repro_x.py", content="def test_x():\n    pass\n")
    relative = materialize(test, copy)
    assert relative == "test_repro_x.py"
    assert (copy / "test_repro_x.py").is_file()
    assert not (tmp_path / "outside").exists()


def test_spec_symbol_heads_skip_symbols_past_the_end_of_the_file(tmp_path):
    from engine.coding.analysis.localization import SymbolInfo
    from engine.coding.analysis.spec_inference import symbol_heads

    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    stale = SymbolInfo("a.py", "g", "function", 40, 50)                  # indexed before the file shrank
    assert symbol_heads(tmp_path, [stale]) == []


# --------------------------------------------------------------------------- code graph

class _FilesIndex:
    def __init__(self, paths):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT)")
        self.conn.executemany("INSERT INTO files(path) VALUES (?)", [(p,) for p in paths])

    def query(self, sql, params=()):
        return self.conn.execute(sql, tuple(params)).fetchall()


def test_seed_file_prefers_the_exact_path_and_treats_underscore_literally():
    from engine.coding.analysis.code_graph import seed_file

    index = _FilesIndex(["vendor/deep/a.py", "a.py", "pkg/myXmod.py", "pkg/sub/my_mod.py"])
    assert seed_file(index, "a.py")["path"] == "a.py"
    assert seed_file(index, "./a.py")["path"] == "a.py"
    assert seed_file(index, "my_mod.py")["path"] == "pkg/sub/my_mod.py"
    assert seed_file(index, "mod.py") is None


# --------------------------------------------------------------------------- fast apply

def test_fast_apply_invalidates_residency_when_the_load_times_out(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from engine.coding.strategies import fast_apply

    invalidated: list[bool] = []

    async def choose(services, main_model):
        return fast_apply.ApplyModel("coder:1.5b", {}, False)          # not loaded: the request loads it

    async def slow_chat(*args, **kwargs):
        await asyncio.sleep(5)

    agent = SimpleNamespace(apply_model="auto", apply_model_max_lines=800, apply_model_timeout_s=0.05)
    services = SimpleNamespace(settings=SimpleNamespace(agent=agent), ollama=SimpleNamespace(chat=slow_chat),
                               residency=SimpleNamespace(invalidate=lambda: invalidated.append(True)))

    async def status(text):
        pass

    context = SimpleNamespace(services=services, model_name="main", status=status)
    monkeypatch.setattr(fast_apply, "choose_apply_model", choose)
    request = fast_apply.edit_request([("a = 1", "a = 2")])
    assert asyncio.run(fast_apply.merge_edit(context, tmp_path / "m.py", "a = 1\n", request)) is None
    assert invalidated == [True]


# --------------------------------------------------------------------------- review on demand

@pytest.mark.skipif(__import__("shutil").which("git") is None, reason="git not installed")
def test_working_tree_diff_of_a_repository_without_commits(tmp_path):
    import subprocess

    from engine.coding.strategies.review_on_demand import working_tree_diff

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "staged.py").write_text("a = 1\n")
    (tmp_path / "loose.py").write_text("b = 2\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "staged.py"], check=True)
    diff = working_tree_diff(tmp_path, 100_000)
    assert "b/staged.py" in diff and "+a = 1" in diff
    assert "b/loose.py" in diff and "+b = 2" in diff


# --------------------------------------------------------------------------- lessons

def test_error_signature_of_a_long_message_and_of_windows_paths():
    from engine.coding.turn.lessons import error_signature

    long_message = "ValueError: could not convert " + "x" * 300
    assert error_signature(long_message).startswith("ValueError: could not convert xxx")
    posix = error_signature("FileNotFoundError: No such file: /home/u/proj/data.csv")
    windows = error_signature("FileNotFoundError: No such file: C:\\Users\\u\\proj\\data.csv")
    assert posix == windows == "FileNotFoundError: No such file: PATH"


# --------------------------------------------------------------------------- failing-test pre-fetch, verifier

def test_prefetch_never_passes_an_option_looking_test_id():
    from engine.coding.analysis.failing_test_prefetch import pytest_ids

    assert pytest_ids("-pevil.py::x fails\ntests/test_a.py::test_b fails") == ["tests/test_a.py::test_b"]


def test_turn_diff_skips_a_changed_path_that_cannot_be_read(tmp_path):
    from types import SimpleNamespace

    from engine.coding.strategies.code_verifier import turn_diff

    (tmp_path / "now_a_folder").mkdir()                    # a changed file replaced by a folder
    (tmp_path / "a.py").write_text("x = 2\n")
    store = SimpleNamespace(turn_changes=lambda conversation: [(tmp_path / "now_a_folder", "old\n"),
                                                                (tmp_path / "a.py", "x = 1\n")])
    context = SimpleNamespace(services=SimpleNamespace(checkpoints=store), conversation_id="c", project_root=tmp_path)
    diff = turn_diff(context)
    assert "+x = 2" in diff and "now_a_folder" not in diff


# --------------------------------------------------------------------------- tree-sitter, test runner

def test_tree_sitter_reset_reaches_the_parsers_of_other_threads(monkeypatch):
    import threading

    from engine.coding.analysis import tree_sitter_grammars as G

    available = {"value": False}
    monkeypatch.setattr(G, "providers", lambda: {"python": ["package"]} if available["value"] else {})
    monkeypatch.setattr(G, "_make_parser", lambda language, provider: object())
    G.reset()
    try:
        assert G.parser("python") is None                  # no grammar yet: cached as missing in this thread
        available["value"] = True                          # a grammar is installed meanwhile...
        other = threading.Thread(target=G.reset)           # ...and another thread resets the detection
        other.start()
        other.join()
        assert G.parser("python") is not None              # this thread's cache followed the reset
    finally:
        G.reset()


def test_project_python_finds_a_windows_virtual_environment(tmp_path):
    from engine.coding.strategies.test_runner import project_python

    scripts = tmp_path / ".venv" / "Scripts"
    scripts.mkdir(parents=True)
    (scripts / "python.exe").write_text("")
    assert project_python(tmp_path, "python3") == str(scripts / "python.exe")


# --------------------------------------------------------------------------- repo index resolver

def test_python_modules_that_only_start_with_test_are_not_tests():
    from engine.coding.repo_index.resolver import classify_test_file

    assert classify_test_file("app/testimonials.py") == (False, "")
    assert classify_test_file("app/testing_utils.py") == (False, "")
    assert classify_test_file("app/tests.py") == (True, "")
    assert classify_test_file("tests/test_cart.py") == (True, "cart")


def test_regex_extractor_bounds_every_kind_of_reference():
    from engine.coding.repo_index.extractors import MAX_REFS_PER_FILE, extract

    calls = "\n".join(f"  f{n}();" for n in range(MAX_REFS_PER_FILE))
    news = "\n".join(f"  x = new Thing{n}();" for n in range(500))
    text = f"function main() {{\n{calls}\n{news}\n}}\n"
    facts = extract("big.js", text, use_tree_sitter=False)
    assert len(facts.refs) <= MAX_REFS_PER_FILE


# --------------------------------------------------------------------------- lsp

def test_lsp_start_locks_one_per_project_and_bound_to_their_loop():
    from engine.coding.lsp.manager import LspManager

    manager = LspManager()
    key = ("/proj", "python")

    async def lock_of():
        return manager._start_lock(key, asyncio.get_running_loop())

    async def same_loop_twice():
        return await lock_of(), await lock_of()

    first, again = asyncio.run(same_loop_twice())
    assert first is again                                  # one lock per (project, language) on a loop
    for _ in range(5):                                     # every new loop: a fresh lock, never an unbounded table
        assert asyncio.run(lock_of()) is not first
    assert len(manager._locks) == 1


def test_rust_lifetimes_are_not_character_literals_in_the_leftover_check():
    from engine.coding.lsp.navigation import strip_comments_and_strings

    text = "fn get<'a>(x: &'a Store) -> Item { let c = 'x'; let n = '\\n'; Item::new() }\n"
    stripped = strip_comments_and_strings(text, ".rs")
    assert "Store" in stripped and "Item::new" in stripped
    assert "'x'" not in stripped and "'\\n'" not in stripped              # real character literals stay blanked


def test_an_invalid_custom_lsp_server_entry_is_ignored():
    from engine.coding.lsp.servers import custom_servers, language_for_path

    custom = {"bad": {"command": ["bad-ls"], "start_timeout_s": "slow"},
              "good": {"command": ["my-ls", "--stdio"], "extensions": [".my"], "language": "mylang"}}
    assert list(custom_servers(custom)) == ["good"]
    assert language_for_path("x.my", custom) == "mylang"


def test_server_status_never_offers_a_server_of_an_untrusted_project(tmp_path, monkeypatch):
    import os

    from engine.coding.lsp import servers

    (tmp_path / "a.py").write_text("x = 1\n")
    local_bin = tmp_path / "node_modules" / ".bin"
    local_bin.mkdir(parents=True)
    fake = local_bin / "pyright-langserver"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setattr(servers, "_local_allowed", lambda root: False)
    monkeypatch.setattr(servers.shutil, "which", lambda name: None)
    monkeypatch.setattr(servers, "_common_folders",
                        lambda root, local=True: [local_bin] if local else [])
    [row] = [r for r in servers.server_status([tmp_path]) if r["language"] == "python"]
    assert row["path"] != str(fake) and os.fspath(fake) not in row["path"]


# --------------------------------------------------------------------------- runtime trace targets

def test_trace_target_drops_unsafe_pytest_options_given_with_a_value(tmp_path):
    from engine.coding.runtime_trace.targets import parse_target

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    target = parse_target("tests/test_a.py::test_a --pdbcls=IPython.terminal.debugger:Pdb --capture=no -x", tmp_path)
    assert target.kind == "pytest"
    assert target.pytest_args == ["tests/test_a.py::test_a", "-x"]


def test_a_js_script_in_a_folder_merely_containing_test_is_not_a_node_test(tmp_path):
    from engine.coding.runtime_trace.targets import parse_target

    for folder in ("latest", "tests"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "app.js").write_text("console.log(1)\n")
    assert parse_target("latest/app.js", tmp_path).kind == "script"
    assert parse_target("tests/app.js", tmp_path).kind == "node_test"


def test_tracer_summarizes_a_huge_integer_without_str():
    from engine.coding.runtime_trace.py_tracer import summarize

    huge = 10 ** 6000                                      # str() refuses it on Python 3.11+ (4300-digit limit)
    assert summarize(huge) == "int(~6001 digits)"
    assert summarize(-(10 ** 50)) == "int(~51 digits)"


# --------------------------------------------------------------------------- language packs

def test_toolchain_file_arguments_are_never_options(tmp_path, monkeypatch):
    from engine.coding.language_packs import toolchains

    monkeypatch.setattr(toolchains, "find_program", lambda spec, root: "/usr/bin/bash")
    resolved = toolchains.resolve("shell", "build", tmp_path, files=["--rcfile=evil.sh", "ok.sh"])
    assert resolved.argv == ["/usr/bin/bash", "-n", "./--rcfile=evil.sh", "ok.sh"]


def test_duckdb_read_only_check_is_not_fooled_by_quotes_in_comments():
    from engine.coding.language_packs.sqlkit import is_read_only_sql

    for refused in ("SELECT 1 /* ' */ ; COPY data TO 'f.csv' ; --'",          # a quote inside a comment
                    "SELECT 1 -- '\n; COPY data TO 'f.csv'; --'",
                    "SELECT E'\\'' ; COPY data TO 'f' ; --'",                 # E-string: backslash escapes
                    "SELECT $$ ' $$; COPY data TO 'f'; --'",                  # dollar quoting
                    "SELECT 1 /* /* */ ' */ ; COPY data TO 'f'",             # nested block comment
                    "SELECT 'unterminated", "/* SELECT 1 */ DELETE FROM t"):
        assert not is_read_only_sql(refused), refused
    for allowed in ("SELECT 1 -- a comment; with a semicolon\n", "/* why */ SELECT a FROM data WHERE type='x';",
                    "SELECT regexp_matches(name, '\\d+') FROM data", "SELECT * FROM data WHERE name LIKE'abc'"):
        assert is_read_only_sql(allowed), allowed


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="node not installed")
def test_js_hook_keeps_the_prototype_of_an_es5_constructor(tmp_path):
    import json
    import subprocess

    from engine.coding.runtime_trace import JS_HOOK

    (tmp_path / "lib.js").write_text("function Counter() { this.n = 0; }\n"
                                     "Counter.prototype.inc = function () { return ++this.n; };\n"
                                     "module.exports = { Counter };\n")
    (tmp_path / "main.js").write_text("const { Counter } = require('./lib');\nconst c = new Counter();\n"
                                      "console.log(c.inc(), c instanceof Counter);\n")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"root": str(tmp_path), "output_dir": str(tmp_path), "max_seconds": 20}))
    run = subprocess.run(["node", "--require", str(JS_HOOK), str(tmp_path / "main.js")], cwd=tmp_path,
                         capture_output=True, text=True, timeout=60,
                         env={**__import__("os").environ, "CARLEGID_TRACE_CONFIG": str(config)})
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "1 true"


# --------------------------------------------------------------------------- code map

def test_source_files_prunes_ignored_folders_without_walking_them(tmp_path, monkeypatch):
    from engine.coding.analysis import code_map
    from engine.core import foreign_dirs                    # code_map walks through foreign_dirs.walk (os.walk)

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n")
    (tmp_path / "node_modules" / "lib").mkdir(parents=True)
    (tmp_path / "node_modules" / "lib" / "b.js").write_text("x\n")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "c.py").write_text("x\n")
    visited: list[str] = []
    real_walk = foreign_dirs.os.walk

    def tracking_walk(top, *args, **kwargs):
        for folder, dirnames, filenames in real_walk(top, *args, **kwargs):
            visited.append(Path(folder).name)
            yield folder, dirnames, filenames

    monkeypatch.setattr(foreign_dirs.os, "walk", tracking_walk)
    assert code_map.source_files(tmp_path) == [tmp_path / "src" / "a.py"]
    assert "node_modules" not in visited and "lib" not in visited and ".hidden" not in visited


# --------------------------------------------------------------------------- #
# diagnostics wording
# --------------------------------------------------------------------------- #

def test_clean_diagnostics_name_what_was_checked():
    """A clean post-edit check is not "lint clean": the project's lint rules run at the end of the batch."""
    from engine.coding.analysis import diagnostics

    clean = diagnostics.format_diagnostics([])
    assert clean == diagnostics.CLEAN
    assert clean.startswith("Syntax / undefined-name check: no errors") and "lint rules run at the end" in clean
    assert "Diagnostics:" not in clean and "no errors" in clean                   # the edit tools' tests look for it
    assert diagnostics.format_diagnostics(["a.py:1: F821 Undefined name `x`"]).startswith("WARNING, the diagnostics found")
