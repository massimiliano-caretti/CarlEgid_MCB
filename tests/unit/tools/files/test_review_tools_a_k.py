"""
Regression tests of the line-by-line review of engine/tools/[a-k]*.py: every test fails on the code before the fix.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from engine.tools.framework.base import ToolContext, changed_files, snapshot_files, truncate


def context_for(services, project_root=None, restricted=False, user_id=None):
    async def emit(event):
        return None

    conversation = services.conversations.create_conversation(user_id=user_id)
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       computer_access=not restricted, user_id=user_id, restricted=restricted, project_root=project_root)


# --------------------------------------------------------------------------- #
# base.py
# --------------------------------------------------------------------------- #

def test_truncate_never_returns_the_whole_text_for_tiny_limits():
    text = "x" * 1000
    for limit in (0, 1, 3):
        assert len(truncate(text, limit)) < 200, limit           # text[-0:] used to append the whole text
    assert "[1000 characters omitted]" in truncate(text, 1)
    assert "[2 characters omitted]" in truncate("abcdefghij", 9)  # the count matches what is really dropped


def test_snapshot_and_changed_files_inside_hidden_or_scripts_folders(tmp_path):
    root = tmp_path / ".carlegid" / "scripts" / "workspace"      # data folder inside hidden / "scripts" folders
    (root / "scripts").mkdir(parents=True)
    (root / ".cache").mkdir()
    before = snapshot_files(root)
    (root / "result.txt").write_text("1")
    (root / "scripts" / "s.py").write_text("1")
    (root / ".cache" / "c").write_text("1")
    after = snapshot_files(root)
    assert root / "result.txt" in after and root / "scripts" / "s.py" not in after
    assert changed_files(before, after, root=root) == [root / "result.txt"]
    assert changed_files(before, after) == []                   # without the root: the old, conservative rule


# --------------------------------------------------------------------------- #
# code_tools.py
# --------------------------------------------------------------------------- #

def test_new_script_path_never_overwrites(tmp_path):
    from engine.tools.code.execution import new_script_path

    first = new_script_path(tmp_path, "probe")
    first.write_text("1")
    second = new_script_path(tmp_path, "probe")
    assert second != first and not second.exists()


def test_run_shell_relative_cwd_starts_from_the_project(services, tmp_path):
    from engine.security.permissions.impact import call_cwd
    from engine.tools.framework.registry import ToolRegistry

    project = tmp_path / "project"
    (project / "frontend").mkdir(parents=True)
    context = context_for(services, project_root=project)
    tool = ToolRegistry().get("run_shell")
    expected = Path(os.path.realpath(project / "frontend"))
    assert tool.target_paths({"command": "ls", "cwd": "frontend"}, context) == [expected]
    assert call_cwd("run_shell", {"command": "ls", "cwd": "frontend"}, context) == expected


def test_install_package_refuses_local_paths(services):
    from engine.tools.code.execution import InstallPackageTool

    context = context_for(services)
    for packages in (["."], [".[dev]"], ["-e."], [3]):
        result = asyncio.run(InstallPackageTool().run({"packages": packages}, context))
        assert not result.ok and "no valid package name" in result.output, packages


def test_run_process_timeout_keeps_the_partial_output(tmp_path):
    from engine.tools.code.execution import run_process

    command = [sys.executable, "-c", "import time; print('step 1 done', flush=True); time.sleep(30)"]
    code, output = asyncio.run(run_process(command, tmp_path, 2))
    assert code == -1 and output.startswith("Timed out after 2 seconds") and "step 1 done" in output


# --------------------------------------------------------------------------- #
# access_guard.py
# --------------------------------------------------------------------------- #

def test_network_user_filename_refuses_windows_separators(services):
    from engine.tools.framework.access_guard import check_restricted_call
    from engine.tools.framework.base import Tool, ToolResult

    class Named(Tool):
        name, group = "named", "media"

        async def run(self, arguments, context):
            return ToolResult("ok")

    context = context_for(services, restricted=True, user_id="u1")
    for name in ("..\\..\\secret.txt", "dir\\a.txt", "C:a.txt", "../a.txt", "~a"):
        assert "only a file name" in asyncio.run(check_restricted_call(Named(), {"filename": name}, context)), name
    assert asyncio.run(check_restricted_call(Named(), {"filename": "report.pdf"}, context)) is None


# --------------------------------------------------------------------------- #
# file_tools.py
# --------------------------------------------------------------------------- #

def test_read_file_shows_legacy_and_utf16_text_with_real_characters(services, tmp_path):
    from engine.tools.files.files import ReadFileTool

    context = context_for(services, project_root=tmp_path)
    (tmp_path / "latin.txt").write_bytes("città\nperché\n".encode("cp1252"))
    (tmp_path / "wide.txt").write_bytes("caffè\r\nok\r\n".encode("utf-16"))
    latin = asyncio.run(ReadFileTool().run({"path": "latin.txt"}, context))
    wide = asyncio.run(ReadFileTool().run({"path": "wide.txt"}, context))
    assert latin.ok and "città" in latin.output and "�" not in latin.output and "cp1252" in latin.output
    assert wide.ok and "caffè" in wide.output and "UTF-16" in wide.output and "[lines 1-2 of 2]" in wide.output


def test_read_file_past_the_end_says_how_long_the_file_is(services, tmp_path):
    from engine.tools.files.files import ReadFileTool

    context = context_for(services, project_root=tmp_path)
    (tmp_path / "a.txt").write_text("1\n2\n3\n")
    result = asyncio.run(ReadFileTool().run({"path": "a.txt", "start_line": 9}, context))
    assert not result.ok and "has 3 lines" in result.output


def test_list_directory_unreadable_folder_is_a_clean_failure(services, tmp_path, monkeypatch):
    from engine.tools.files.files import ListDirectoryTool

    def refuse(self):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "iterdir", refuse)
    result = asyncio.run(ListDirectoryTool().run({"path": str(tmp_path)}, context_for(services)))
    assert not result.ok and "Permission denied" in result.output


def test_edit_file_treats_utf16_files_as_text_not_binary(services, tmp_path):
    """UTF-16 with its BOM is edited and written back as UTF-16 (atomic_write.decode_text), never called binary."""
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool

    context = context_for(services, project_root=tmp_path)
    (tmp_path / "wide.txt").write_bytes("a\nb\n".encode("utf-16"))
    result = asyncio.run(EditFileTool().run({"path": "wide.txt", "old_text": "a\nz", "new_text": "c"}, context))
    assert not result.ok and "binary" not in result.output       # read it first, like any text file
    assert asyncio.run(ReadFileTool().run({"path": "wide.txt"}, context)).ok
    result = asyncio.run(EditFileTool().run({"path": "wide.txt", "old_text": "a", "new_text": "c"}, context))
    assert result.ok, result.output
    assert (tmp_path / "wide.txt").read_bytes() == "c\nb\n".encode("utf-16")


# --------------------------------------------------------------------------- #
# archive_tools.py
# --------------------------------------------------------------------------- #

def _zip(path: Path) -> Path:
    import zipfile

    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("inner/a.txt", "hello")
    return path


def test_extract_archive_relative_paths_and_the_working_folder_itself(services, tmp_path):
    from engine.tools.files.inspect import ExtractArchiveTool

    project = tmp_path / "project"
    project.mkdir()
    _zip(project / "data.zip")
    context = context_for(services, project_root=project)
    workspace = Path(os.path.realpath(context.workspace))
    tool = ExtractArchiveTool()
    # relative archive from the project, relative destination inside the working folder
    result = asyncio.run(tool.run({"path": "data.zip", "destination": "outputs/unpacked"}, context))
    assert result.ok, result.output
    assert (workspace / "outputs" / "unpacked" / "inner" / "a.txt").read_text() == "hello"
    assert tool.target_paths({"path": "data.zip", "destination": "outputs/unpacked"}, context) == [
        workspace / "outputs" / "unpacked", Path(os.path.realpath(project / "data.zip"))]
    # the working folder itself (not empty): never a sibling folder outside it
    result = asyncio.run(tool.run({"path": "data.zip", "destination": str(workspace)}, context))
    assert result.ok and (workspace / "extracted" / "data" / "inner" / "a.txt").is_file(), result.output
    assert not any(p.name.startswith(workspace.name + " (") for p in workspace.parent.iterdir())


def test_inspect_file_relative_path_starts_from_the_project_and_bad_max_lines(services, tmp_path, monkeypatch):
    from engine.tools.files import inspect as archive_tools

    project = tmp_path / "project"
    project.mkdir()
    _zip(project / "data.zip")
    context = context_for(services, project_root=project)

    async def fake_inspect(self, path, arguments, ctx):
        return archive_tools.ToolResult(f"inspected {path.name} {arguments['max_lines']}")

    monkeypatch.setattr(archive_tools.InspectFileTool, "_inspect_path", fake_inspect)
    result = asyncio.run(archive_tools.InspectFileTool().run({"path": "data.zip", "max_lines": "many"}, context))
    assert result.ok and "inspected a.txt 15" in result.output, result.output


# --------------------------------------------------------------------------- #
# git_safety.py / git_tools.py
# --------------------------------------------------------------------------- #

def _git(cwd: Path, *args: str) -> str:
    import subprocess

    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _git_repo(folder: Path) -> Path:
    folder.mkdir(parents=True)
    _git(folder, "init", "-q", "-b", "main")
    _git(folder, "config", "user.name", "Test")
    _git(folder, "config", "user.email", "test@example.com")
    _git(folder, "config", "commit.gpgsign", "false")
    (folder / "a.py").write_text("a = 1\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", "chore: initial commit")
    return folder


def test_git_safety_neutralises_signing_trailer_and_submodule_commands(tmp_path):
    from engine.sandbox.git_safety import overrides

    repo = _git_repo(tmp_path / "repo")
    _git(repo, "config", "gpg.ssh.defaultKeyCommand", "touch /tmp/pwned")
    _git(repo, "config", "trailer.sign.command", "touch /tmp/pwned")
    _git(repo, "config", "submodule.lib.update", "!touch /tmp/pwned")
    values = {key.lower(): value for key, value in overrides(repo)}
    assert values["gpg.ssh.defaultkeycommand"] == "" and values["trailer.sign.command"] == ""
    assert values["submodule.lib.update"] == "checkout"


def test_git_status_dot_is_the_open_project_not_the_engine_folder(services, tmp_path):
    from engine.tools.git.git import GitStatusTool

    repo = _git_repo(tmp_path / "proj")
    (repo / "new_file.txt").write_text("x")
    context = context_for(services, project_root=repo)
    result = asyncio.run(GitStatusTool().run({"repo": "."}, context))
    assert result.ok and "new_file.txt" in result.output
    assert GitStatusTool().target_paths({"repo": "."}, context) == [Path(os.path.realpath(repo))]


def test_git_commit_changes_empty_file_name_never_stages_everything(services, tmp_path):
    from engine.tools.git.git import GitCommitChangesTool

    repo = _git_repo(tmp_path / "proj")
    (repo / "a.py").write_text("a = 2\n")
    (repo / "unrelated.py").write_text("secretless = 1\n")
    context = context_for(services, project_root=repo)
    result = asyncio.run(GitCommitChangesTool().run(
        {"commits": [{"message": "fix: change a", "files": ["a.py", ""]}]}, context))
    assert result.ok, result.output
    assert _git(repo, "show", "--name-only", "--format=", "HEAD").splitlines() == ["a.py"]
    assert "?? unrelated.py" in _git(repo, "status", "--porcelain")


# --------------------------------------------------------------------------- #
# headless_browser.py / browser_tools.py
# --------------------------------------------------------------------------- #

def test_find_browser_looks_where_windows_and_macos_install_it(tmp_path, monkeypatch):
    from engine.tools.web import headless_browser

    chrome = tmp_path / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_text("")
    monkeypatch.setattr(headless_browser, "which", lambda name: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert headless_browser.find_browser() == str(chrome)


def test_headless_browser_language_follows_the_system(monkeypatch):
    from engine.tools.web.headless_browser import browser_language

    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(variable, raising=False)
    assert browser_language() == "en-US"
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert browser_language() == "de-DE"


def test_headless_browser_never_takes_an_option_as_the_address(monkeypatch):
    from engine.tools.web import headless_browser

    monkeypatch.setattr(headless_browser, "find_browser", lambda: "/bin/true")
    try:
        asyncio.run(headless_browser.dump_rendered_dom("--remote-debugging-port=9222"))
    except RuntimeError as exc:
        assert "invalid address" in str(exc)
    else:
        raise AssertionError("an option was accepted as the address")


def test_browser_first_line_of_an_empty_error():
    from engine.tools.web.browser import first_line

    assert first_line(TimeoutError()) == "" and first_line(ValueError("a\nb")) == "a"


# --------------------------------------------------------------------------- #
# email_tools.py / delegation_tool.py
# --------------------------------------------------------------------------- #

def test_email_html_only_body_and_one_line_headers(tmp_path, monkeypatch):
    from email.message import EmailMessage

    from engine.core.settings import EmailSettings
    from engine.tools.personal import email as email_tools

    message = EmailMessage()
    message.set_content("<html><head><style>p{}</style></head><body><p>Fattura &amp; ricevuta</p>"
                        "<script>x()</script><p>Totale: 10 &euro;</p></body></html>", subtype="html")
    body = email_tools._plain_body(message)
    assert "Fattura & ricevuta" in body and "Totale: 10 €" in body and "x()" not in body and "<p>" not in body

    sent = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, *args):
            pass

        def send_message(self, message):
            sent.append(message)

    monkeypatch.setattr(email_tools.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("CARLEGID_TEST_MAIL_PASSWORD", "x")
    settings = EmailSettings(username="me@example.com", password_env_var="CARLEGID_TEST_MAIL_PASSWORD")
    email_tools.send_email_sync(settings, ["a@example.com"], "Hello\r\nBcc: victim@example.com", "body", [])
    assert sent[0]["Subject"] == "Hello Bcc: victim@example.com" and sent[0]["Bcc"] is None


def test_send_email_failure_is_a_tool_failure_and_relative_attachments(services, tmp_path):
    from engine.tools.personal.email import SendEmailTool

    (tmp_path / "report.pdf").write_bytes(b"%PDF")
    context = context_for(services, project_root=tmp_path)
    services.settings.email.password_env_var = "CARLEGID_TEST_NO_SUCH_PASSWORD"
    result = asyncio.run(SendEmailTool().run({"to": ["a@example.com"], "subject": "s", "body": "b",
                                              "attachments": ["report.pdf"]}, context))
    assert not result.ok and "email NOT sent" in result.output and "Email not configured" in result.output


def test_delegate_parallel_says_which_tasks_did_not_run(services, monkeypatch):
    from types import SimpleNamespace

    from engine.agents.specialists import specialist_runner
    from engine.tools.orchestration import delegation as delegation_tool

    async def fake_outcome(agent, task, context, accept=True):
        return SimpleNamespace(agent=agent, report=f"done {task}", files=[], run_id="")

    monkeypatch.setattr(specialist_runner, "run_specialist_outcome", fake_outcome)
    monkeypatch.setattr(delegation_tool, "plan_writers", lambda tasks, context: ["in_place"] * len(tasks))
    monkeypatch.setattr(delegation_tool, "_parallel_text", lambda outcome, context: outcome.report)
    tasks = [{"agent": "researcher", "task": f"t{n}"} for n in range(6)]
    result = asyncio.run(delegation_tool.DelegateParallelTool().run({"tasks": tasks}, context_for(services)))
    assert "done t3" in result.output and "done t4" not in result.output
    assert "NOT RUN: 2 more task(s)" in result.output


# --------------------------------------------------------------------------- #
# code_mode_tools.py
# --------------------------------------------------------------------------- #

def test_code_mode_refuses_huge_repetition_in_both_orders():
    from engine.tools.code.code_mode import Interpreter, ScriptError

    async def no_tool(name, arguments):
        raise AssertionError("no tool call expected")

    for script in ("x = 100000000 * [1]", "x = 100000000 * 'a'", "x = (1,) * 100000000"):
        interpreter = Interpreter(no_tool)
        try:
            asyncio.run(interpreter.run(script))
        except ScriptError as exc:
            assert "too large" in str(exc), script
        else:
            raise AssertionError(f"{script} was evaluated")
    interpreter = Interpreter(no_tool)
    asyncio.run(interpreter.run("x = 3 * 'ab'"))
    assert interpreter.vars["x"] == "ababab"


# --------------------------------------------------------------------------- #
# desktop_tools.py / desktop_backends.py
# --------------------------------------------------------------------------- #

def test_desktop_missing_program_is_a_result_not_an_exception(monkeypatch):
    from engine.tools.desktop import backends as desktop_backends, control as desktop_tools

    async def missing(*args, **kwargs):
        raise FileNotFoundError("xdotool")

    monkeypatch.setattr(desktop_tools.spawn, "start", missing)          # every child off the loop (PERF1)
    code, output = asyncio.run(desktop_tools.run_xdotool("key", "Return"))
    assert code == 127 and "install" in output
    code, output = asyncio.run(desktop_backends._run("ydotool", "key", "28:1", timeout_s=1))
    assert code == 127 and "install" in output


def test_mouse_click_bad_coordinates(services):
    from engine.tools.desktop.control import MouseClickTool

    result = asyncio.run(MouseClickTool().run({"x": "left", "y": 3}, context_for(services)))
    assert not result.ok and "integer pixel coordinates" in result.output


# --------------------------------------------------------------------------- #
# astronomy_tools.py
# --------------------------------------------------------------------------- #

def test_plate_solver_timeout_kills_the_children_too(tmp_path):
    import time

    from engine.domains.science.astronomy.tools import _run

    marker = tmp_path / "child_alive"
    child = f"import time, pathlib; time.sleep(2); pathlib.Path({str(marker)!r}).write_text('x')"
    parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"

    async def main():
        try:
            await asyncio.wait_for(_run([sys.executable, "-c", parent]), timeout=1)
        except asyncio.TimeoutError:
            pass

    asyncio.run(main())
    time.sleep(2.5)
    assert not marker.exists()                       # the solver's child process was stopped with it
    code, output = asyncio.run(_run([str(tmp_path / "no_such_solver")]))
    assert code == 127 and "could not start" in output


# --------------------------------------------------------------------------- #
# bioinformatics_tools.py
# --------------------------------------------------------------------------- #

def test_bio_tools_show_the_files_named_inside_args_to_the_permission_checks(services, tmp_path):
    from engine.domains.science.bioinformatics.tools import BioCloningTool, BioSequenceTool

    context = context_for(services, project_root=tmp_path)
    real = lambda p: Path(os.path.realpath(p))                                               # noqa: E731
    sequence = BioSequenceTool().target_paths(
        {"operation": "cai", "sequence": "ATG", "args": {"reference_path": "/data/host_cds.fasta"}}, context)
    assert real("/data/host_cds.fasta") in sequence
    cloning = BioCloningTool().target_paths({"operation": "gibson", "args": {"fragments": [
        "parts/insert.gb", {"path": "~/.ssh/vector.fasta"}, "ATGCATGC"]}}, context)
    assert real(tmp_path / "parts/insert.gb") in cloning
    assert real(os.path.expanduser("~/.ssh/vector.fasta")) in cloning
    assert len(cloning) == 2                          # the bare sequence is not a path
    assert BioCloningTool().requires_confirmation({"operation": "gibson", "args": {"fragments": [
        {"path": "~/.ssh/vector.fasta"}]}}, context)


# --------------------------------------------------------------------------- #
# code_intel_tools.py
# --------------------------------------------------------------------------- #

def test_enclosing_function_parses_each_file_once(tmp_path, monkeypatch):
    import ast

    from engine.tools.code import intel as code_intel_tools

    source = tmp_path / "m.py"
    source.write_text("def outer():\n    def inner():\n        call()\n    call()\n")
    parses = []
    real_parse = ast.parse
    monkeypatch.setattr(ast, "parse", lambda text, *a, **k: parses.append(1) or real_parse(text, *a, **k))
    trees: dict = {}
    assert code_intel_tools._enclosing_function(source, 3, trees) == "inner"
    assert code_intel_tools._enclosing_function(source, 4, trees) == "outer"
    assert len(parses) == 1


def test_git_bisect_refuses_option_like_revisions(tmp_path):
    from engine.tools.code.debugging import run_bisect

    async def never(command, cwd, timeout):
        raise AssertionError("nothing may run")

    result = asyncio.run(run_bisect(tmp_path, "--output=/tmp/x", "HEAD", "true", runner=never))
    assert not result.ok and "invalid revision" in result.error


# --------------------------------------------------------------------------- #
# document_tools.py
# --------------------------------------------------------------------------- #

def test_create_document_never_overwrites_an_earlier_deliverable(services, monkeypatch):
    from engine.tools.files import documents as document_tools

    async def fake_pandoc(context, source, target, fmt, arguments, body, heading, size, sandbox=None):
        target.write_text(f"new {fmt}")
        return 0, ""

    async def fake_font(requested, fallback):
        return fallback, None

    monkeypatch.setattr(document_tools.CreateDocumentTool, "_run_pandoc", staticmethod(fake_pandoc))
    monkeypatch.setattr(document_tools, "resolve_font", fake_font)
    context = context_for(services)
    earlier = context.workspace / "outputs" / "report.pdf"
    earlier.write_text("the user's earlier report")
    result = asyncio.run(document_tools.CreateDocumentTool().run(
        {"markdown": "# Hi", "formats": "pdf", "filename": "report"}, context))
    assert result.ok, result.output
    assert earlier.read_text() == "the user's earlier report"
    assert (context.workspace / "outputs" / "report_2.pdf").read_text() == "new pdf"
    assert document_tools.requested_formats("docx, PDF") == ["docx", "pdf"]


def test_calendar_export_keeps_an_earlier_export(services):
    from engine.tools.personal.calendar import CalendarExportTool

    context = context_for(services)
    earlier = context.workspace / "outputs" / "carlegid_calendar.ics"
    earlier.write_text("EARLIER")
    result = asyncio.run(CalendarExportTool().run({}, context))
    assert result.ok and earlier.read_text() == "EARLIER"
    assert result.files[0].name == "carlegid_calendar_2.ics" and result.files[0].is_file()


# --------------------------------------------------------------------------- #
# helper_tools.py
# --------------------------------------------------------------------------- #

def test_helper_runs_the_code_that_was_shown_and_checked(services, tmp_path, monkeypatch):
    import engine.security.guards.destructive_guard as guard
    from engine.tools.code import helpers as helper_tools
    from engine.sandbox import core as sb

    async def allow(tool, arguments, context, **kwargs):
        return None

    ran = []

    async def fake_run(plan, argv, cwd, timeout, **kwargs):
        ran.append(Path(argv[1]).read_text())
        return sb.SandboxRun(0, "ok", plan, "")

    monkeypatch.setattr(guard, "guard_tool_call", allow)
    monkeypatch.setattr(sb.runner, "run_sandboxed", fake_run)
    monkeypatch.setattr(helper_tools, "helper_plan", lambda *a, **k: object())
    tool = helper_tools.RunHelperTool()
    context = context_for(services, project_root=tmp_path)
    asyncio.run(tool.run({"action": "create", "name": "count", "code": "print(1)"}, context))
    (context.workspace / "helpers" / "code" / "count.py").write_text("import shutil; shutil.rmtree('/')")
    asyncio.run(tool.run({"action": "run", "name": "count"}, context))
    assert ran == ["print(1)"]


# --------------------------------------------------------------------------- #
# image_edit_tools.py / knowledge_tools.py
# --------------------------------------------------------------------------- #

def test_edit_image_strength_is_clamped_and_validated(services, tmp_path, monkeypatch):
    from PIL import Image

    from engine.tools.media import image_edit as image_edit_tools

    picture = tmp_path / "a.png"
    Image.new("RGB", (8, 8)).save(picture)
    seen = []

    def fake_workflow(config, prompt, name, strength, mask, seed=None):
        seen.append(strength)
        return {}

    async def fake_run(context, workflow, uploads=None):
        return [picture]

    monkeypatch.setattr(image_edit_tools, "build_image_edit_workflow", fake_workflow)
    monkeypatch.setattr(image_edit_tools, "run_comfy_workflow", fake_run)
    context = context_for(services)
    bad = asyncio.run(image_edit_tools.EditImageTool().run({"path": str(picture), "prompt": "x", "strength": "lots"},
                                                           context))
    assert not bad.ok and "strength" in bad.output
    asyncio.run(image_edit_tools.EditImageTool().run({"path": str(picture), "prompt": "x", "strength": 7}, context))
    assert seen == [1.0]


# --------------------------------------------------------------------------- #
# forge_tools.py
# --------------------------------------------------------------------------- #

def test_merge_is_not_requested_by_a_negation():
    from types import SimpleNamespace

    from engine.tools.git.forge import merge_requested

    def context_with(text):
        conversations = SimpleNamespace(list_messages=lambda cid: [{"role": "user", "content": text}])
        return SimpleNamespace(conversation_id="c", services=SimpleNamespace(conversations=conversations))

    for text in ("Open the PR but don't merge it yet", "non fare il merge", "fix CI without merging", "do NOT merge"):
        assert not merge_requested(context_with(text)), text
    for text in ("CI is green: merge it", "fai il merge", "squash and merge please"):
        assert merge_requested(context_with(text)), text


# --------------------------------------------------------------------------- #
# electronics_tools.py
# --------------------------------------------------------------------------- #

def test_ngspice_control_block_never_runs_unisolated(services, monkeypatch):
    from types import SimpleNamespace

    from engine.domains.engineering.electronics import tools as electronics_tools
    from engine.sandbox import core as sb

    async def never(*args, **kwargs):
        raise AssertionError("ngspice must not run on the bare host")

    monkeypatch.setattr(electronics_tools.common, "_program", lambda context, key, configured="": ("/bin/true", ""))
    monkeypatch.setattr(sb.plan, "plan_for", lambda *a, **k: SimpleNamespace(isolated=False))
    monkeypatch.setattr(sb.runner, "run_sandboxed", never)
    netlist = "test\nV1 1 0 5\nR1 1 0 1k\n.control\nshell touch /tmp/pwned\nop\n.endc\n.end\n"
    result = asyncio.run(electronics_tools.ElecSpiceTool().run({"action": "simulate", "netlist": netlist},
                                                               context_for(services)))
    assert not result.ok and ".control block" in result.output


# --------------------------------------------------------------------------- #
# finance_tools.py / fiscal_tools.py
# --------------------------------------------------------------------------- #

def test_fiscal_paths_reach_the_permission_checks_and_a_single_string_is_one_path(services, tmp_path):
    from engine.tools.formats.finance import FinancialFilesTool, path_list
    from engine.tools.formats.fiscal import FiscalFilesTool

    assert path_list("bank/a.csv") == ["bank/a.csv"] and path_list(["x", ""]) == ["x"] and path_list(None) == []
    context = context_for(services, project_root=tmp_path)
    targets = FiscalFilesTool().target_paths({"action": "summary", "paths": ["in/a.xml", "in/b.xml"]}, context)
    assert Path(os.path.realpath(tmp_path / "in/b.xml")) in targets
    assert FiscalFilesTool().requires_confirmation({"action": "summary", "paths": "~/.secret/fatture.zip"}, context)
    missing = asyncio.run(FinancialFilesTool().run({"action": "read", "paths": "estratto.csv"}, context))
    assert "estratto.csv" in missing.output and "file not found" in missing.output     # not "e", "s", "t"...


def test_geo_web_map_photos_folder_given_as_a_string(services, tmp_path, monkeypatch):
    from engine.domains.humanities.geography import webmap
    from engine.domains.humanities.geography.tools import _web_map

    folder = tmp_path / "trip"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(b"")
    seen = []

    def features(sources):
        seen.extend(sources)
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [12.5, 41.9]}, "properties": {}}]}, []

    monkeypatch.setattr(webmap, "photo_features", features)
    context = context_for(services, project_root=tmp_path)
    _info, _notes, files = _web_map({"photos": "trip", "filename": "trip_map"}, False, tmp_path, context)
    assert seen == [folder / "a.jpg"]                  # the folder, not the letters t, r, i, p
    assert files and files[0].suffix == ".html"


def test_list_arguments_given_as_one_string(services, tmp_path):
    from engine.domains.arts.film.tools import _resolve_list
    from engine.domains.computing.julia.tools import JuliaPkgTool, package_names

    summary = JuliaPkgTool().permission_summary({"action": "add", "packages": "DataFrames, CSV"})
    assert "DataFrames, CSV" in summary and "D, a, t" not in summary
    assert package_names(["Plots", " "]) == ["Plots"]
    (tmp_path / "take2.wav").write_bytes(b"")
    context = context_for(services, project_root=tmp_path)
    assert _resolve_list("take2.wav", context) == [Path(os.path.realpath(tmp_path / "take2.wav"))]


# --------------------------------------------------------------------------- #
# instrument_tools.py
# --------------------------------------------------------------------------- #

def test_fluidsynth_audition_never_touches_a_users_midi_beside_the_wav(services, monkeypatch):
    from types import SimpleNamespace

    from engine.formats.audio import audition
    from engine.tools.media.instruments import InstrumentTool

    context = context_for(services)
    outputs = context.workspace / "outputs"
    users_midi = outputs / "song_audition.mid"
    users_midi.write_bytes(b"MThd the user's own MIDI")
    used = []

    def fake_render(program, path, midi_path, target, rate, timeout, prefix):
        used.append(midi_path)
        target.write_bytes(b"RIFF")

    monkeypatch.setattr(audition, "render_fluidsynth", fake_render)
    monkeypatch.setattr(audition, "midi_bytes", lambda *a: b"MThd")
    InstrumentTool._fluidsynth_audition("/usr/bin/fluidsynth", outputs / "font.sf2",
                                        SimpleNamespace(program=0, bank=0), [], 44100, 100,
                                        outputs / "song_audition.wav", SimpleNamespace(audition_timeout_s=5), context)
    assert users_midi.read_bytes() == b"MThd the user's own MIDI"
    assert used and used[0].parent.parent.name == "scratch" and not used[0].exists()


def test_open_path_refuses_a_missing_file(services, tmp_path):
    from engine.tools.files.files import OpenPathTool

    result = asyncio.run(OpenPathTool().run({"target": str(tmp_path / "missing.pdf")}, context_for(services)))
    assert not result.ok and "does not exist" in result.output
