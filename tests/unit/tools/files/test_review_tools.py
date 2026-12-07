"""
Line-by-line review R7 (engine/tools/): one regression test per defect fixed.

  sandbox_status        no warning at all when bubblewrap is missing and no container program is installed
  git_bisect            the test command got the secret environment variables when the sandbox runs limits-only
  create_document       document_class reached the LaTeX template as raw TeX (\\directlua ...)
  read_email            a line break in the search text started a new IMAP command
  apply_patch           an insertion hunk at the first line of a changed hunk replaced the wrong line
  replace_symbol        a form feed (or \\u2028) shifted the line range of a Python definition
  mutation_test         a line range like "1-999999999" built a set of a billion integers
  install_package       a "package" starting with "-" was passed to pip as an option
  search_code           a timed-out ripgrep was killed but never reaped
  changelog_entry       a CRLF changelog was rewritten with LF line endings
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb


def tool_context(services, project=None):
    from engine.tools.framework.base import ToolContext

    async def ignore(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=ignore,
                       project_root=project, restricted=False, computer_access=True)


async def _no_status(text: str) -> None:
    pass


# --------------------------------------------------------------------------- #
# sandbox_status
# --------------------------------------------------------------------------- #

def test_missing_bubblewrap_is_reported_without_a_container_program(monkeypatch):
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: None)
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: False)
    monkeypatch.setattr(sb.detection, "container_runtime", lambda: None)
    status = sb.sandbox_status(SimpleNamespace(sandbox="task"))
    assert status["warning"] and status["warning_code"] == "missing" and not status["isolation"]
    assert "hint" not in status["container"]
    if sys.platform.startswith("linux"):
        assert status["install_hint"]
    assert sb.sandbox_status(SimpleNamespace(sandbox="off"))["warning"] == ""


# --------------------------------------------------------------------------- #
# git_bisect: the plan's environment
# --------------------------------------------------------------------------- #

def test_git_bisect_command_never_gets_secret_variables_without_isolation(services, monkeypatch):
    from engine.tools.code import debugging as debug_tools

    services.settings.agent.sandbox = "task"
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: None)
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: False)
    monkeypatch.setattr(sb.detection, "container_ready", lambda agent=None: False)
    monkeypatch.setattr(sb.limits, "limits_prefix", lambda limits, unit=None: ([], []))
    monkeypatch.setenv("GH_TOKEN", "s3cr3t-value")
    seen = {}

    async def fake_bisect(repo, good, bad, command, *, runner, step_timeout_s):
        seen["code"], seen["output"] = await runner("echo T=$GH_TOKEN", repo, 30)
        return debug_tools.BisectResult(False, error="stopped by the test")

    monkeypatch.setattr(debug_tools, "run_bisect", fake_bisect)
    context = tool_context(services)
    asyncio.run(debug_tools.GitBisectTool().run({"good": "HEAD~1", "command": "true"}, context))
    assert seen["code"] == 0 and "T=" in seen["output"]
    assert "s3cr3t-value" not in seen["output"]


# --------------------------------------------------------------------------- #
# create_document: document_class
# --------------------------------------------------------------------------- #

def test_document_class_outside_the_schema_never_reaches_the_latex_template(tmp_path, monkeypatch):
    from engine.tools.files import documents as document_tools

    captured = {}

    async def fake_run(command, cwd, timeout_s, **kwargs):
        captured["command"] = command
        return 0, ""

    monkeypatch.setattr(document_tools, "run_process", fake_run)
    agent = SimpleNamespace(python_executable=Path("/opt/env/bin/python"), command_timeout_s=10)
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), workspace=tmp_path)
    hostile = {"document_class": "article}\\directlua{os.execute('touch /tmp/x')}\\def\\x{"}
    asyncio.run(document_tools.CreateDocumentTool._run_pandoc(context, tmp_path / "a.md", tmp_path / "a.pdf", "pdf",
                                                             hostile, "DejaVu Serif", "DejaVu Sans", 11))
    command = captured["command"]
    assert "documentclass=article" in command
    assert not any("directlua" in part for part in command)
    asyncio.run(document_tools.CreateDocumentTool._run_pandoc(context, tmp_path / "a.md", tmp_path / "a.pdf", "pdf",
                                                             {"document_class": "book"}, "A", "B", 11))
    assert "documentclass=book" in captured["command"] and "--top-level-division=chapter" in captured["command"]


# --------------------------------------------------------------------------- #
# read_email: IMAP search text
# --------------------------------------------------------------------------- #

def test_read_email_search_cannot_inject_imap_commands(monkeypatch):
    from engine.tools.personal import email as email_tools

    criteria = []

    class FakeImap:
        def __init__(self, host, port, timeout=None, ssl_context=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def login(self, user, password):
            pass

        def select(self, mailbox, readonly=False):
            pass

        def search(self, charset, text):
            criteria.append(text)
            return "OK", [b""]

    monkeypatch.setattr(email_tools.imaplib, "IMAP4_SSL", FakeImap)
    monkeypatch.setenv("REVIEW_R7_IMAP_PASSWORD", "pw")
    email = SimpleNamespace(password_env_var="REVIEW_R7_IMAP_PASSWORD", imap_host="imap.example", imap_port=993,
                            username="me")
    settings = SimpleNamespace(email=email, agent=SimpleNamespace(max_tool_output_chars=4000))
    context = SimpleNamespace(services=SimpleNamespace(settings=settings))
    result = asyncio.run(email_tools.ReadEmailTool().run({"search": 'invoice"\r\nA9 DELETE INBOX\\'}, context))
    assert result.ok and criteria
    text = criteria[0]
    assert "\r" not in text and "\n" not in text and "\\" not in text
    assert text.count('"') == 4                       # only the two quoted strings of the criteria


# --------------------------------------------------------------------------- #
# apply_patch: insertions next to changed hunks
# --------------------------------------------------------------------------- #

def test_insertion_hunk_before_a_changed_line_keeps_both_changes():
    from engine.tools.files.patch import apply_hunks, parse_patch

    patch = "--- a/f.txt\n+++ b/f.txt\n@@ -1,0 +2,1 @@\n+X\n@@ -2,1 +3,1 @@\n-B\n+B2\n"
    hunks = parse_patch(patch)[0].hunks
    after, _ = apply_hunks("A\nB\nC\n", hunks)
    assert after == "A\nX\nB2\nC\n"


def test_two_insertions_at_the_same_line_keep_the_order_of_the_patch():
    from engine.tools.files.patch import apply_hunks, parse_patch

    patch = "--- a/f.txt\n+++ b/f.txt\n@@ -1,0 +2,1 @@\n+X\n@@ -1,0 +2,1 @@\n+Y\n"
    after, _ = apply_hunks("A\nB\n", parse_patch(patch)[0].hunks)
    assert after == "A\nX\nY\nB\n"


def test_insertion_inside_the_lines_of_another_hunk_is_refused():
    from engine.tools.files.patch import PatchError, apply_hunks, parse_patch

    patch = "--- a/f.txt\n+++ b/f.txt\n@@ -1,3 +1,3 @@\n A\n-B\n+B2\n C\n@@ -1,0 +2,1 @@\n+X\n"
    with pytest.raises(PatchError):
        apply_hunks("A\nB\nC\nD\n", parse_patch(patch)[0].hunks)


# --------------------------------------------------------------------------- #
# replace_symbol: line numbering of Python sources
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("separator", ["\x0c", "\u2028", "\x1c"])
def test_replace_symbol_range_is_not_shifted_by_other_line_separators(separator):
    from engine.tools.files.symbol_edit import build_after

    before = f"def a():\n    pass\n# x{separator}y\ndef b():\n    return 1\n"
    after, definition = build_after(Path("m.py"), before, "b", "def b():\n    return 2\n", "replace")
    assert (definition.start, definition.end) == (4, 5)
    assert after == f"def a():\n    pass\n# x{separator}y\ndef b():\n    return 2\n"
    inserted, _ = build_after(Path("m.py"), before, "a", "def c():\n    return 3\n", "insert_after")
    assert inserted.startswith("def a():\n    pass\n\n\ndef c():\n    return 3\n")
    assert inserted.endswith(f"\n\n# x{separator}y\ndef b():\n    return 1\n")


# --------------------------------------------------------------------------- #
# mutation_test: line ranges
# --------------------------------------------------------------------------- #

def test_mutation_line_ranges_are_cut_at_the_end_of_the_file():
    from engine.tools.code.quality_gate import _line_set

    assert _line_set("1-999999999", 50) == set(range(1, 51))
    assert _line_set("10-12,52", 50) == {10, 11, 12}
    assert _line_set("3-4") == {3, 4}
    assert _line_set("x-y", 50) is None


# --------------------------------------------------------------------------- #
# install_package: pip options
# --------------------------------------------------------------------------- #

def test_install_package_never_passes_pip_options(tmp_path, monkeypatch):
    from engine.tools.code import execution as code_tools

    captured = {}

    async def fake_run(plan, command, cwd, timeout_s, **kwargs):
        captured["command"] = command
        return SimpleNamespace(code=0, output="ok", note=lambda: "")

    monkeypatch.setattr(code_tools, "plan_for", lambda *args, **kwargs: SimpleNamespace())
    monkeypatch.setattr(code_tools, "run_sandboxed", fake_run)
    agent = SimpleNamespace(pip_executable=Path("/opt/env/bin/pip"), command_timeout_s=10)
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), workspace=tmp_path,
                              status=_no_status)
    tool = code_tools.InstallPackageTool()
    asyncio.run(tool.run({"packages": ["--target=..", "-e.", "requests", "rembg[cpu]"]}, context))
    assert captured["command"][-2:] == ["requests", "rembg[cpu]"]
    assert not any(part in ("--target=..", "-e.") for part in captured["command"])
    refused = asyncio.run(tool.run({"packages": ["--index-url=x"]}, context))
    assert not refused.ok


# --------------------------------------------------------------------------- #
# search_code: timed-out ripgrep
# --------------------------------------------------------------------------- #

def test_timed_out_ripgrep_is_killed_and_reaped(tmp_path, monkeypatch):
    from engine.tools.files import search as search_tools

    events = []

    class SlowProcess:
        returncode = None

        async def communicate(self):
            await asyncio.sleep(30)

        def kill(self):
            events.append("kill")

        async def wait(self):
            events.append("wait")
            return -9

    async def fake_exec(*args, **kwargs):
        return SlowProcess()

    monkeypatch.setattr(search_tools, "ripgrep_executable", lambda: "rg")
    monkeypatch.setattr(search_tools, "SEARCH_TIMEOUT_S", 0.05)
    monkeypatch.setattr(search_tools.spawn, "start", fake_exec)          # ripgrep starts off the loop (PERF1)
    lines, error = asyncio.run(search_tools.run_search("x", tmp_path, None, False, "content"))
    assert lines == [] and "too long" in error
    assert events == ["kill", "wait"]


# --------------------------------------------------------------------------- #
# changelog_entry: line endings
# --------------------------------------------------------------------------- #

def test_changelog_entry_keeps_crlf_line_endings(services, tmp_path):
    from engine.tools.git.git import ChangelogEntryTool

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    changelog = repo / "CHANGELOG.md"
    changelog.write_bytes(b"# Changelog\r\n\r\n## [1.0.0]\r\n\r\n### Added\r\n\r\n- first release\r\n")
    context = tool_context(services, repo)
    result = asyncio.run(ChangelogEntryTool().run({"repo": str(repo), "section": "Fixed", "entry": "a bug"}, context))
    assert result.ok, result.output
    data = changelog.read_bytes()
    assert b"- a bug\r\n" in data and b"## [Unreleased]\r\n" in data
    assert data.count(b"\n") == data.count(b"\r\n")      # no bare LF line ending
