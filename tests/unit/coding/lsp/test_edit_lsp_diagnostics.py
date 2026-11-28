"""
Fresh language-server errors right after each write (engine/coding/analysis/edit_lsp.py, through edit_lint's
after_write_checks): a NEW error of an already running server is in the edit's result, a pre-existing one is never
repeated, a server that does not answer in time adds nothing, no server means no wait, agent.edit_lsp_diagnostics off
leaves the result exactly as before; VS Code's pushed diagnostics win in turns from its panel. The fake server
(tests/support/fakes/fake_lsp_server.py) reports every `missing_<name>` as an error; the files are `.foo` so the
critical diagnostics and the project linter stay silent. The multi-turn test goes through the real chat runner.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from engine.coding.analysis import edit_lsp
from engine.coding.analysis.edit_lsp import Fetched, Found, lsp_text, new_problems, text_hash
from engine.coding.lsp import get_manager, lsp_for
from engine.integrations.editor_context import MAX_FILE_DIAGNOSTICS, EditorContextStore
from engine.tools.files.edit import EditFileTool
from engine.tools.files.files import ReadFileTool
from tests.unit.coding.lsp.test_lsp_refactor import (MODEL, ChatModel, drain, fake_server, make_context, offline_runner,
                                                     text, tool_call)

SOURCE = "x = 1\nmissing_a()\n\n\ny = 2\n"
NOTE = "new error from the language server after this edit, fix them:"


@pytest.fixture(autouse=True)
def fresh_manager():
    manager = get_manager()
    manager.kill_all()
    manager.reset_failures()
    manager.configure(None, enabled=True, custom=fake_server(language="foo", extensions=(".foo",)),
                      request_timeout_s=10.0, start_timeout_s=20.0, idle_shutdown_s=600.0, max_servers=0)
    edit_lsp.forget_latencies()
    yield manager
    manager.kill_all()
    manager.reset_failures()
    manager.configure(None, custom={}, enabled=True)
    edit_lsp.forget_latencies()


def project(tmp_path, source: str = SOURCE):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "m.foo").write_text(source, encoding="utf-8")
    return root


async def edit(context, old: str, new: str):
    assert (await ReadFileTool().run({"path": "m.foo"}, context)).ok
    result = await EditFileTool().run({"path": "m.foo", "old_text": old, "new_text": new}, context)
    assert result.ok, result.output
    return result.output


async def server(root, *options: str, synced: bool = True):
    """The fake server started in this event loop; synced: it already has the file (the baseline before the edit)."""
    if options:
        get_manager().configure(None, custom=fake_server(*options, language="foo", extensions=(".foo",)))
    client = await lsp_for(root, "foo")
    assert client is not None
    if synced:
        await client.diagnostics(root / "m.foo", wait_s=5.0)
    return client


# --------------------------------------------------------------------------- #
# An already running language server
# --------------------------------------------------------------------------- #

def test_a_new_error_of_the_running_server_is_in_the_edit_result(services, tmp_path):
    root = project(tmp_path)
    context = make_context(services, root)

    async def scenario():
        await server(root)
        output = await edit(context, "y = 2\n", "y = missing_b()\n")
        await get_manager().shutdown_all()
        return output

    output = asyncio.run(scenario())
    assert f"1 {NOTE}" in output
    assert 'm.foo:5: [lsp:fake undefined] "missing_b" is not defined' in output
    assert "missing_a" not in output.split(NOTE)[1]                    # there before the edit: not repeated


def test_a_pre_existing_error_is_never_repeated(services, tmp_path):
    root = project(tmp_path)
    context = make_context(services, root)

    async def scenario():
        await server(root)                                           # baseline: the server published missing_a
        moved = await edit(context, "x = 1\n", "# header\nx = 1\n")   # missing_a moves to line 3, on a changed line's edge
        return moved

    assert "language server" not in asyncio.run(scenario())
    assert edit_lsp._latency                                         # the server did answer: compared, not timed out


def test_without_a_baseline_only_errors_near_the_changed_lines_count(services, tmp_path):
    root = project(tmp_path, "missing_a()\n" + "z = 0\n" * 10 + "y = 2\n")
    context = make_context(services, root)

    async def scenario():
        await server(root, synced=False)                             # the server never saw the file before the edit
        return await edit(context, "y = 2\n", "y = missing_c()\n")

    output = asyncio.run(scenario())
    assert f"1 {NOTE}" in output and "missing_c" in output and "m.foo:1:" not in output


def test_a_server_that_does_not_answer_in_time_adds_nothing(services, tmp_path, monkeypatch):
    monkeypatch.setattr(edit_lsp, "MAX_WAIT_S", 0.4)
    root = project(tmp_path)
    context = make_context(services, root)

    async def scenario():
        await server(root, "--slow", "textDocument/didChange:3")
        started = time.monotonic()
        output = await edit(context, "y = 2\n", "y = missing_b()\n")
        return output, time.monotonic() - started

    output, elapsed = asyncio.run(scenario())
    assert "language server" not in output
    assert elapsed < 2.5                                             # the bounded wait, not the server's 3 s


def test_no_running_server_means_no_wait(services, tmp_path, monkeypatch):
    budgets = []
    monkeypatch.setattr(edit_lsp, "wait_budget", lambda source: budgets.append(source) or 1.5)
    root = project(tmp_path)
    context = make_context(services, root)
    output = asyncio.run(edit(context, "y = 2\n", "y = missing_b()\n"))   # the fake server is configured, never started
    assert "language server" not in output and budgets == []
    assert get_manager().running(root, "foo") is None


def test_off_leaves_the_result_exactly_as_without_a_server(services, tmp_path):
    services.settings.agent.edit_lsp_diagnostics = "off"
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir(), second.mkdir()

    async def scenario():
        with_server = make_context(services, project(first))
        await server(first / "proj")
        off = await edit(with_server, "y = 2\n", "y = missing_b()\n")
        await get_manager().shutdown_all()
        services.settings.agent.edit_lsp_diagnostics = "auto"
        plain = await edit(make_context(services, project(second)), "y = 2\n", "y = missing_b()\n")
        return off, plain

    off, plain = asyncio.run(scenario())
    assert off == plain and "language server" not in off


def test_the_wait_adapts_to_the_server_latency(services, tmp_path):
    root = project(tmp_path)
    context = make_context(services, root)

    async def scenario():
        client = await server(root)
        await edit(context, "y = 2\n", "y = 3\n")
        return f"lsp:{client.name}:{client.root}"

    source = asyncio.run(scenario())
    assert edit_lsp.MIN_WAIT_S <= edit_lsp.wait_budget(source) < edit_lsp.MAX_WAIT_S


# --------------------------------------------------------------------------- #
# VS Code's own diagnostics, pushed by the extension
# --------------------------------------------------------------------------- #

def vscode_context(services, root):
    context = make_context(services, root)
    context.client = "vscode"
    context.user_id = None
    return context


def push(store, root, content: str, diagnostics: list[dict], **extra):
    store.update(None, {"workspace": str(root), "file": str(root / "m.foo"), "pushes_file_diagnostics": True,
                        "file_diagnostics": [{"file": str(root / "m.foo"), "hash": text_hash(content),
                                              "diagnostics": diagnostics}], **extra})


def test_vscode_diagnostics_of_the_written_content_are_preferred(services, tmp_path):
    root = project(tmp_path)
    services.editor = EditorContextStore()
    old = {"line": 2, "severity": "error", "message": "old problem", "code": "E1"}
    push(services.editor, root, SOURCE, [old])
    context = vscode_context(services, root)
    after = SOURCE.replace("y = 2\n", "y = broken(\n")

    async def scenario():
        await server(root)                                           # a running server too: VS Code wins

        async def editor_reports():
            await asyncio.sleep(0.2)
            push(services.editor, root, after, [old, {"line": 5, "severity": "error", "message": "'(' was never closed",
                                                      "code": "E999"}, {"line": 5, "severity": "warning", "message": "w"}])
        reporter = asyncio.create_task(editor_reports())
        output = await edit(context, "y = 2\n", "y = broken(\n")
        await reporter
        return output

    output = asyncio.run(scenario())
    assert f"1 {NOTE}" in output and "m.foo:5: [vscode E999] '(' was never closed" in output
    assert "old problem" not in output and "lsp:fake" not in output and ": w" not in output


def test_vscode_without_the_file_open_falls_back_to_the_language_server(services, tmp_path):
    root = project(tmp_path)
    services.editor = EditorContextStore()
    services.editor.update(None, {"workspace": str(root), "file": str(root / "other.foo"), "pushes_file_diagnostics": True})
    context = vscode_context(services, root)

    async def scenario():
        await server(root)
        return await edit(context, "y = 2\n", "y = missing_b()\n")

    assert "[lsp:fake undefined]" in asyncio.run(scenario())


def test_pushed_file_diagnostics_are_typed_and_bounded(tmp_path):
    store = EditorContextStore()
    many = [{"line": n, "severity": "error", "message": "m" * 5000, "code": 7} for n in range(200)]
    store.update(None, {"pushes_file_diagnostics": True, "file_diagnostics": [
        {"file": str(tmp_path / "a.foo"), "hash": "h1", "diagnostics": many + ["junk", {"line": "1"}]},
        {"file": str(tmp_path / "b.foo"), "diagnostics": many},                   # no hash: unsaved, dropped
        "junk"]})
    entry = store.file_diagnostics(None, str((tmp_path / "a.foo").resolve()))
    assert entry.hash == "h1" and len(entry.items) == MAX_FILE_DIAGNOSTICS
    assert entry.items[0] == {"line": 0, "severity": "error", "code": "7", "message": "m" * 1000}
    assert store.file_diagnostics(None, str((tmp_path / "b.foo").resolve())) is None
    assert store.current(None).pushes_file_diagnostics is True
    store.update(None, {"pushes_file_diagnostics": "yes"})
    assert store.current(None).pushes_file_diagnostics is False
    assert store.file_diagnostics(None, str((tmp_path / "a.foo").resolve())) is entry   # kept until pushed again


# --------------------------------------------------------------------------- #
# New problems, the note, the setting
# --------------------------------------------------------------------------- #

def test_new_problems_compare_by_message_and_skip_reported_lines():
    error = lambda line, message: Found(line, "error", "c", message)          # noqa: E731
    fetched = Fetched("lsp:x", [error(9, "old"), error(9, "old"), error(3, "new"), error(4, "dup")],
                      [error(1, "old")])
    assert [d.message for d in new_problems(fetched, {3}, {4}, ("error",))] == ["old", "new"]
    without = Fetched("lsp:x", fetched.after, None)
    assert [d.message for d in new_problems(without, {3}, set(), ("error",))] == ["new", "dup"]
    assert len(new_problems(without, None, set(), ("error",))) == 4


def test_the_note_lists_at_most_six_problems():
    problems = [Found(n, "error", "", f"bad {n}") for n in range(1, 10)]
    note = lsp_text("lsp:x", "m.foo", problems, False)
    assert note.startswith("9 new errors from the language server after this edit, fix them:")
    assert note.count("[lsp:x]") == edit_lsp.NOTE_PROBLEMS and "... and 3 more" in note
    assert lsp_text("lsp:x", "m.foo", [], False) == ""


def test_setting_default_in_the_code_and_in_the_configuration():
    from pathlib import Path

    import yaml

    from engine.core.settings.agent import AgentSettings

    assert AgentSettings().edit_lsp_diagnostics == "auto"
    config = Path(__file__).resolve().parents[4] / "config" / "settings.yaml"
    assert yaml.safe_load(config.read_text(encoding="utf-8"))["agent"]["edit_lsp_diagnostics"] == "auto"
    assert [edit_lsp.edit_lsp_mode(type("S", (), {"edit_lsp_diagnostics": v})) for v in ("auto", "WARNINGS", "off", "x")] \
        == ["auto", "warnings", "off", "off"]


# --------------------------------------------------------------------------- #
# MULTI-TURN: an edit with a new server error in turn 1, the chat goes on in turn 2
# --------------------------------------------------------------------------- #

def test_multi_turn_chat_with_a_language_server_error_in_the_edit_result(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest

    root = project(tmp_path)
    runner, fake = offline_runner(services)
    assert isinstance(fake, ChatModel)

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("edit_file")]

    services.tool_selector.select = select
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(root))
    first, second = "In m.foo set y to missing_b().", "Now fix the error you introduced."

    async def scenario():
        await server(root)
        fake.scripts = [tool_call("read_file", {"path": "m.foo"}),
                        tool_call("edit_file", {"path": "m.foo", "old_text": "y = 2\n", "new_text": "y = missing_b()\n"}),
                        text("Set y.")]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=first,
                                                                 model=MODEL, language="en")))
        calls_before = len(fake.calls)
        fake.scripts = [tool_call("edit_file", {"path": "m.foo", "old_text": "y = missing_b()\n", "new_text": "y = 2\n"}),
                        text("Fixed.")]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        await get_manager().shutdown_all()
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    turn1 = json.dumps(fake.calls[:calls_before])
    assert NOTE in turn1 and "missing_b" in turn1
    second_calls = json.dumps(fake.calls[calls_before:])
    assert first in second_calls and second in second_calls          # turn 2 sees turn 1
    assert (root / "m.foo").read_text(encoding="utf-8") == SOURCE
