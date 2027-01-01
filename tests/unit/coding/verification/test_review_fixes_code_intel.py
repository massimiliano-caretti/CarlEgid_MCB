"""
Regression tests of the 2026-10-06 code review fixes in the coding intelligence area: test runner detection (M33),
cargo selection (M34), LSP line ends (M35), verification content hash (M36), symbol check (M37), versioned LSP
diagnostics (M38), C/C++ regex backtracking (M39), repository index walker (M40), project folder validation (M15)
and the LOW items (timeouts that kill, static checks without the original, LSP write timeout, app check on a busy
port, red/green errored copy, gitignore without git, runtime trace targets outside the project, sqlite durability).
"""

from __future__ import annotations

import asyncio
import http.server
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tests.unit.coding.verification.test_verification_core import CALC, TEST_CALC, edit, make_project, new_session, write


# --------------------------------------------------------------------------- M33

def test_node_tests_inside_node_modules_do_not_select_node(tmp_path, monkeypatch):
    from engine.coding.strategies import test_runner

    root = tmp_path / "goproj"
    write(root, {"go.mod": "module example.com/m\n", "main.go": "package main\n",
                 "node_modules/dep/index.test.js": "", "web/node_modules/x/a.test.mjs": "", ".cache/b.test.js": ""})
    assert test_runner.node_test_files(root) == []
    monkeypatch.setattr(test_runner.shutil, "which", lambda name: None)
    plan = test_runner.plan_tests(root, "", sys.executable, tmp_path / "junit.xml")
    assert plan is None or plan.framework != "node"
    write(root, {"test/app.test.js": "", "lib/b.test.mjs": ""})
    assert test_runner.node_test_files(root) == ["lib/b.test.mjs", "test/app.test.js"]
    plan = test_runner.plan_tests(root, "", sys.executable, tmp_path / "junit.xml")
    assert plan.framework == "node" and plan.command == ["node", "--test", "lib/b.test.mjs", "test/app.test.js"]


# --------------------------------------------------------------------------- M34

CARGO_OUTPUT = """\
   Compiling my-crate v0.1.0
     Running unittests src/lib.rs (target/debug/deps/my_crate-0123456789abcdef)

running 1 test
test tests::unit ... ok

     Running unittests src/main.rs (target/debug/deps/my-tool-fedcba9876543210)

running 1 test
test cli::parses ... FAILED

     Running tests/integration.rs (target/debug/deps/integration-00112233aabbccdd)

running 2 tests
test adds_up ... ok
test breaks ... FAILED

failures:

---- breaks stdout ----
thread 'breaks' panicked at tests/integration.rs:9:5

failures:
    breaks

   Doc-tests my_crate

running 1 test
test src/lib.rs - add (line 3) ... ok
"""


def _cargo_workspace(root: Path) -> Path:
    write(root, {
        "Cargo.toml": '[workspace]\nmembers = ["crates/*"]\n',
        "crates/core/Cargo.toml": '[package]\nname = "my-crate"\nversion = "0.1.0"\n\n[[bin]]\nname = "my-tool"\n'
                                  'path = "src/main.rs"\n',
        "crates/core/src/lib.rs": "", "crates/core/src/main.rs": "", "crates/core/tests/integration.rs": "",
        "crates/other/Cargo.toml": '[package]\nname = "other"\nversion = "0.1.0"\n',
        "crates/other/src/lib.rs": "",
    })
    return root


def test_cargo_ids_map_to_packages_and_targets(tmp_path):
    from engine.coding.verification.frameworks import Framework, cargo_selection, parse_cargo, plan_run

    outcome = parse_cargo(CARGO_OUTPUT)
    assert outcome.statuses == {
        "my_crate::tests::unit": "passed", "my-tool::cli::parses": "failed",
        "integration::adds_up": "passed", "integration::breaks": "failed",
        "my_crate(doc)::src/lib.rs - add (line 3)": "passed"}
    assert "panicked" in outcome.failures["integration::breaks"]

    root = _cargo_workspace(tmp_path / "ws")
    planned = plan_run(Framework("cargo", root), root, tmp_path / "artifacts",
                       test_ids=["integration::breaks", "my-tool::cli::parses"])
    assert planned.command == ["cargo", "test", "--no-fail-fast", "-p", "my-crate", "--test", "integration", "--bin", "my-tool",
                               "--", "--exact", "breaks", "cli::parses"]
    assert cargo_selection(root, None, ["my_crate::tests::unit"]) == ["-p", "my-crate", "--lib"]
    # previously failing ids come back as "packages" (binary names); real package names select whole packages
    assert cargo_selection(root, ["integration"], None) == ["-p", "my-crate", "--test", "integration"]
    assert cargo_selection(root, ["other", "integration"], None) == ["-p", "other", "-p", "my-crate"]
    assert cargo_selection(root, ["unknown_binary"], None) == []          # never a `-p` cargo would reject


# --------------------------------------------------------------------------- M35

def test_lsp_edits_break_lines_only_on_lsp_line_ends():
    from engine.coding.lsp.edits import apply_text_edits

    text = "a\x0cb = 1\nold tail\x85x\r\nkeep\rlast"
    edits = [{"range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 3}}, "newText": "new"},
             {"range": {"start": {"line": 3, "character": 0}, "end": {"line": 3, "character": 4}}, "newText": "LAST"}]
    assert apply_text_edits(text, edits) == "a\x0cb = 1\nnew tail\x85x\r\nkeep\rLAST"


# --------------------------------------------------------------------------- M36

def test_content_hash_covers_every_text_file_and_disables_the_cache_when_capped(tmp_path, monkeypatch):
    from engine.coding.verification import history

    root = tmp_path / "proj"
    write(root, {"app.py": "x = 1\n", "schema.proto": "message A {}\n", "fixtures/data.csv": "a,b\n",
                 "README.md": "hi\n", "Gemfile": "gem 'x'\n"})
    (root / "logo.png").write_bytes(b"\x89PNG\0\0data")
    (root / "blob.dat").write_bytes(b"abc\0def")
    first = history.content_hash(root)
    for name, text in (("schema.proto", "message B {}\n"), ("fixtures/data.csv", "a,c\n"), ("Gemfile", "gem 'y'\n")):
        (root / name).write_text(text)
        assert history.content_hash(root) != first, name
        first = history.content_hash(root)
    (root / "logo.png").write_bytes(b"\x89PNG\0\0other")
    (root / "blob.dat").write_bytes(b"xyz\0def")
    assert history.content_hash(root) == first                        # binaries do not count

    monkeypatch.setattr(history, "MAX_HASHED_FILES", 2)
    assert history.content_hash(root) == ""
    store = history.ProjectHistory(None, root)
    store.store_baseline("", "pytest", {"t::a": "passed"}, [], True)
    assert store.baseline("", "pytest") is None and store.data["baselines"] == {}


# --------------------------------------------------------------------------- M37

def test_symbol_check_knows_type_aliases_and_skips_extended_classes(tmp_path):
    from engine.coding.verification.symbol_check import symbol_problems

    write(tmp_path, {"pkg/__init__.py": "", "pkg/types.py": "type UserId = int\n"})
    source = (
        "from pkg.types import UserId\n\n\n"
        "class SaveMixin:\n    def save(self):\n        return self.serialize()\n\n\n"
        "class Base:\n    def run(self):\n        return self.step()\n\n\n"
        "class Job(Base):\n    def step(self):\n        return 1\n\n\n"
        "class Plain:\n    def go(self):\n        return self.missing()\n"
    )
    problems = symbol_problems(tmp_path, "pkg/app.py", source)
    assert [(p.code, p.line) for p in problems] == [("unknown-symbol", 21)]
    assert "missing" in problems[0].message


# --------------------------------------------------------------------------- M38

def _bare_client(tmp_path):
    from engine.coding.lsp.client import LspClient
    from engine.coding.lsp.servers import ServerSpec

    client = LspClient(ServerSpec("fake", "c", ["fake"]), ["fake"], tmp_path)

    async def notify(method, params):
        return None
    client.notify = notify
    return client


def test_lsp_diagnostics_of_an_older_version_are_never_returned(tmp_path):
    from engine.coding.lsp import LspError
    from engine.coding.lsp.protocol import path_to_uri

    source = tmp_path / "a.c"
    source.write_text("int main(void) { return 0; }\n")

    async def scenario():
        client = _bare_client(tmp_path)
        uri = path_to_uri(source.resolve())
        await client.sync_file(source)                                # version 1
        client._diagnostics[uri] = (time.monotonic(), 1, [{"message": "old problem", "severity": 1,
                                                          "range": {"start": {"line": 0, "character": 0},
                                                                    "end": {"line": 0, "character": 1}}}])
        source.write_text("int main(void) { return 1; }\n")         # version 2: the published list is stale
        with pytest.raises(LspError):
            await client.diagnostics(source, wait_s=0.3)

        async def publish_later():
            await asyncio.sleep(0.1)
            await client._dispatch({"method": "textDocument/publishDiagnostics",
                                    "params": {"uri": uri, "version": 2, "diagnostics": []}})
        task = asyncio.create_task(publish_later())
        found = await client.diagnostics(source, wait_s=3)
        await task
        return found

    assert asyncio.run(scenario()) == []


def test_lsp_write_to_a_server_that_stops_reading_times_out(tmp_path, monkeypatch):
    from engine.coding.lsp import client as client_module
    from engine.coding.lsp.protocol import LspTimeout

    monkeypatch.setattr(client_module, "WRITE_TIMEOUT_S", 0.5)

    async def scenario():
        client = _bare_client(tmp_path)
        client.process = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import time; time.sleep(30)", stdin=asyncio.subprocess.PIPE,
            start_new_session=True)
        started = time.monotonic()
        with pytest.raises(LspTimeout):
            await client._send({"jsonrpc": "2.0", "method": "x", "params": {"blob": "y" * 4_000_000}})
        elapsed = time.monotonic() - started
        await asyncio.wait_for(client.process.wait(), 5)             # the stuck server was stopped
        return elapsed

    assert asyncio.run(scenario()) < 5


# --------------------------------------------------------------------------- M39

def test_c_and_cpp_declaration_patterns_do_not_backtrack_catastrophically():
    from engine.coding.repo_index.extractors import REGEX_DECLS, extract

    lines = ["a" + "*a" * 300 + " x(", "int " + "* " * 300 + "x;", "a&" * 300 + "(", "std::a<b> " * 300 + "f("]
    started = time.monotonic()
    for language in ("c", "cpp"):
        for decl in REGEX_DECLS[language]:
            for line in lines:
                list(decl.pattern.finditer(line))
    assert time.monotonic() - started < 2
    names = [s.name for s in extract("x.c", "static const char *name(int a) {\n}\nint **f(void) { return 0; }\n").symbols]
    assert names == ["name", "f"]
    cpp = extract("x.cpp", "const std::vector<int>& Foo::bar(int a) const {\n}\n").symbols
    assert [(s.container, s.name) for s in cpp] == [("Foo", "bar")]


# --------------------------------------------------------------------------- M40 + LOW (symlinks, sqlite)

def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=root, check=True,
                   capture_output=True)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_index_drops_deleted_tracked_files_and_tracked_symlinks(tmp_path):
    from engine.coding.repo_index import walker
    from engine.coding.repo_index.index import RepoIndex

    outside = tmp_path / "outside.py"
    outside.write_text("def secret():\n    pass\n")
    root = tmp_path / "repo"
    write(root, {"a.py": "def a():\n    pass\n", "b.py": "def b():\n    pass\n"})
    (root / "link.py").symlink_to(outside)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    index = RepoIndex(root, tmp_path / "db" / "index.sqlite")
    try:
        index.refresh()
        assert {r["path"] for r in index.query("SELECT path FROM files")} == {"a.py", "b.py"}
        (root / "b.py").unlink()                                      # deleted, not staged
        assert walker.list_source_files(root, 100) == (["a.py"], False)
        index.refresh()
        assert {r["path"] for r in index.query("SELECT path FROM files")} == {"a.py"}
        assert not index.query("SELECT 1 FROM symbols WHERE name = 'b'")
        # a rebuildable cache in WAL mode: synchronous=NORMAL (never OFF), as the main database
        assert index.query("PRAGMA synchronous")[0][0] == 1
        assert str(index.query("PRAGMA journal_mode")[0][0]).lower() == "wal"
    finally:
        index.close()


# --------------------------------------------------------------------------- M15

def test_project_folder_refuses_home_ancestors_and_mount_roots(tmp_path, monkeypatch):
    from engine.coding.workspace.project import validate_code_folder

    home = tmp_path / "home" / "me"
    home.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for folder in (tmp_path / "home", tmp_path, home):
        with pytest.raises(ValueError):
            validate_code_folder(str(folder))
    for root in ("/tmp", "/mnt", "/media", "/opt", "/srv", "/home"):
        if Path(root).is_dir() and not Path(root).is_symlink():
            with pytest.raises(ValueError):
                validate_code_folder(root)
    project = home / "code" / "proj"
    project.mkdir(parents=True)
    assert validate_code_folder(str(project)) == project.resolve()


# --------------------------------------------------------------------------- LOW: timeouts kill and report

def test_diagnostics_timeout_kills_the_checker_and_is_not_success(tmp_path, monkeypatch):
    from engine.coding.analysis import diagnostics

    monkeypatch.setattr(diagnostics, "DIAGNOSTIC_TIMEOUT_S", 0.3)
    monkeypatch.setattr(diagnostics, "ruff_executable", lambda: None)
    marker = tmp_path / "still-running"
    script = tmp_path / "slow.py"
    script.write_text("x = 1\n")
    real_run = diagnostics._run

    async def slow(arguments, cwd):
        return await real_run([sys.executable, "-c", f"import time, pathlib; time.sleep(2); "
                                                     f"pathlib.Path({str(marker)!r}).write_text('x')"], cwd)
    monkeypatch.setattr(diagnostics, "_run", slow)
    problems = asyncio.run(diagnostics.diagnose_file(script))
    assert len(problems) == 1 and "timed out" in problems[0]
    assert diagnostics.format_diagnostics(problems).startswith("Diagnostics: not run")
    time.sleep(2.5)
    assert not marker.exists()                                        # the checker was killed


def test_worktree_git_timeout_kills_and_reports_failure(tmp_path, monkeypatch):
    from engine.coding.workspace import worktrees
    from engine.sandbox import git_safety

    monkeypatch.setattr(worktrees, "GIT_TIMEOUT_S", 0.3)

    async def argv(cwd, *args, cwd_option=True):
        return [sys.executable, "-c", "import time; time.sleep(5)"]
    monkeypatch.setattr(git_safety, "git_argv_async", argv)
    started = time.monotonic()
    code, output = asyncio.run(worktrees._git(["status"], tmp_path))
    assert code == -1 and "timed out" in output and time.monotonic() - started < 4
    manager = worktrees.WorktreeManager.__new__(worktrees.WorktreeManager)
    assert asyncio.run(manager._overlay_uncommitted(tmp_path, tmp_path / "tree")) is False


# --------------------------------------------------------------------------- LOW: static checks without original

def test_only_problems_on_changed_lines_when_the_original_cannot_be_checked(tmp_path):
    from engine.coding.verification.static_checks import Problem, changed_lines, on_changed_lines

    original = "a = 1\nb = undefined_old\nc = 3\n"
    current = "a = 1\nb = undefined_old\nc = undefined_new\nd = 4\n"
    write(tmp_path, {"m.py": current, "new.py": "x = y\n"})
    assert changed_lines(original, current) == {3, 4}
    problems = [Problem("tool", "m.py", 2, "F821", "old", "error"), Problem("tool", "m.py", 3, "F821", "new", "error"),
                Problem("tool", "new.py", 1, "F821", "new file", "error"),
                Problem("tool", "other.py", 1, "F821", "untouched file", "error")]
    kept = on_changed_lines(problems, {"m.py": original, "new.py": None}, tmp_path)
    assert [(p.file, p.line) for p in kept] == [("m.py", 3), ("new.py", 1)]


# --------------------------------------------------------------------------- LOW: app check on a busy port

def test_app_check_does_not_inspect_a_server_already_on_the_port(tmp_path, monkeypatch):
    from engine.coding.verification import app_check
    from engine.tools.web import headless_browser

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    launched = []

    async def launcher(command, cwd, env, log_path):
        launched.append(command)
        raise AssertionError("must not launch")
    monkeypatch.setattr(headless_browser, "find_browser", lambda: "/usr/bin/chromium")
    spec = app_check.AppSpec("static", "sleep 30", tmp_path, url=f"http://127.0.0.1:{port}/")
    try:
        result = asyncio.run(app_check.run_app_check(tmp_path, spec=spec, launcher=launcher, budget_s=60))
    finally:
        server.shutdown()
    assert not launched and not result.started and "already in use" in result.not_run


# --------------------------------------------------------------------------- LOW: red/green errored copy

def test_red_green_errored_copy_run_is_not_a_proof(tmp_path):
    root = make_project(tmp_path / "proj")
    session = new_session(root, tmp_path)
    edit(session, root, "calc.py", CALC + "\n\ndef mul(a, b):\n    return a * b\n")
    # the old code has no mul: in the original copy the test module does not even import (an error, not a failure)
    edit(session, root, "tests/test_calc.py", TEST_CALC.replace("import add", "import add, mul") +
         "\n\ndef test_mul():\n    assert mul(2, 3) == 6\n")
    report = asyncio.run(session.finalize())
    assert report.proofs and report.proofs[0]["effective"] == []
    assert "tests/test_calc.py::test_mul" in report.proofs[0]["unproven"]
    assert any("not conclusive" in s for s in report.skipped)
    session.cleanup()


# --------------------------------------------------------------------------- LOW: gitignore, runtime trace target

def test_is_gitignored_without_git_uses_the_gitignore_files(tmp_path):
    from engine.coding.verification.security_gate import is_gitignored

    write(tmp_path, {".gitignore": ".env\n", ".env": "KEY=1\n", "app.env.example": ""})
    (tmp_path / ".git").mkdir()
    assert is_gitignored(tmp_path, ".env", use_git=False)
    assert not is_gitignored(tmp_path, "app.env.example", use_git=False)


def test_runtime_trace_target_outside_the_project_is_a_clean_error(tmp_path):
    from engine.coding.runtime_trace.targets import parse_target

    project = tmp_path / "proj"
    project.mkdir()
    write(tmp_path, {"outside.py": "def f(x):\n    return x\n", "outside.js": "exports.f = x => x\n"})
    for target in ("../outside.py:f(1)", f"{tmp_path / 'outside.py'}:f(1)", "../outside:f(1)"):
        parsed = parse_target(target, project)
        assert parsed.error and "not found in the project" in parsed.error, target


# --------------------------------------------------------------------------- M31 (auto_format keeps the file format)

def test_auto_format_keeps_line_endings_and_legacy_encoding(tmp_path):
    from engine.coding.assist.auto_format import Formatter, format_turn

    target = tmp_path / "m.py"
    # mostly CRLF (one stray LF line) and cp1252 ("é" is one byte): both must survive the formatting
    original = "A = {'a':1}\nS = 'café'\n"
    target.write_bytes(b"A = {'a':1}\r\nS = 'caf\xe9'\r\nX = 0\nB = {'b':2}\r\n")
    seen = []

    def runner(argv, text, cwd, timeout):              # a formatter that prints LF
        seen.append(text)
        return 0, "".join(line.replace("'", '"') if line.startswith("B") else line
                          for line in text.splitlines(keepends=True)), ""
    report = format_turn(tmp_path, [(target, original)], runner=runner,
                         formatters={".py": Formatter("fake", ("fake",), (".py",))})
    assert report.formatted and "\r" not in seen[0] and "café" in seen[0]
    assert target.read_bytes() == b"A = {'a':1}\r\nS = 'caf\xe9'\r\nX = 0\r\nB = {\"b\":2}\r\n"

    # a character the file's encoding cannot store: the file is left alone (never silently re-encoded)
    target.write_bytes(b"S = 'caf\xe9'\nB = {'b':2}\n")

    def emoji(argv, text, cwd, timeout):
        return 0, text.replace("{'b':2}", "{'b': '☃\U0001F600'}"), ""
    report = format_turn(tmp_path, [(target, "S = 'café'\n")], runner=emoji,
                         formatters={".py": Formatter("fake", ("fake",), (".py",))})
    assert not report.formatted and target.read_bytes() == b"S = 'caf\xe9'\nB = {'b':2}\n"
    assert report.skipped and "cp1252" in report.skipped[0][1]
