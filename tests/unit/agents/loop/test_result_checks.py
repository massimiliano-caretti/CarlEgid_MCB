"""
engine/agents/loop/result_checks.py and failure_report.py on the real cases: #9986/#9988 (the same failure twice), #9730
(a file written beside the chat's folder), #9513 (a failed create_document and a turn closed in silence).
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import failure_report as fr
from engine.agents.loop import result_checks as rc
from engine.tools.framework.base import ToolResult

PNG = "/w/outputs/image_00030_.png"
BINARY = "ERROR: binary file: use run_python to process it or analyze_image if it is an image"


def _loop(tools=None, coding=False):
    trace = SimpleNamespace(event=lambda *a, **k: None)
    return SimpleNamespace(_config=SimpleNamespace(coding=coding, stream_to_user=True), _trace=trace,
                           _tools=tools or {}, _hidden_tools={},
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(verified_results=True))))


def _read(start, lines):
    return {"id": "x", "name": "read_file", "arguments": {"path": PNG, "start_line": start, "max_lines": lines}}


def test_the_same_failure_with_other_line_numbers_is_refused():
    loop = _loop({"read_file": SimpleNamespace(read_only=True)})
    assert rc.repeated(loop, _read(1, 200)) is None
    rc.after_call(loop, _read(1, 200), ToolResult(BINARY, ok=False), False)
    refused = rc.repeated(loop, _read(1, 1))
    assert not refused.ok and "not run again" in refused.output and "analyze_image" in refused.output


def test_another_argument_runs():
    loop = _loop()
    rc.after_call(loop, _read(1, 200), ToolResult(BINARY, ok=False), False)
    assert rc.repeated(loop, {"name": "read_file", "arguments": {"path": "/w/a.txt"}}) is None


def test_a_change_in_between_lets_it_run_again():
    tools = {"read_file": SimpleNamespace(read_only=True), "install_package": SimpleNamespace(read_only=False)}
    loop = _loop(tools)
    rc.after_call(loop, _read(1, 9), ToolResult(BINARY, ok=False), False)
    rc.after_call(loop, {"name": "read_file", "arguments": {"path": "/w/b"}}, ToolResult("text"), False)
    assert rc.repeated(loop, _read(1, 9)) is not None        # a reading changes nothing
    rc.after_call(loop, {"name": "install_package", "arguments": {}}, ToolResult("ok"), False)
    assert rc.repeated(loop, _read(1, 9)) is None


def test_a_timeout_a_denial_and_a_coding_turn_may_try_again():
    loop = _loop()
    rc.after_call(loop, _read(1, 9), ToolResult("ERROR: Timed out after 30 seconds", ok=False), False)
    rc.after_call(loop, _read(2, 9), ToolResult(BINARY, ok=False), True)
    assert rc.repeated(loop, _read(1, 9)) is None
    coding = _loop(coding=True)
    rc.after_call(coding, _read(1, 9), ToolResult(BINARY, ok=False), False)
    assert rc.repeated(coding, _read(1, 9)) is None


def _write(tmp_path, *parts):
    path = tmp_path.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("print(1)\n")
    return path


def _checked(call, result, workspace, group="files"):
    loop = _loop({call["name"]: SimpleNamespace(read_only=False, group=group)})
    loop._ctx = SimpleNamespace(workspace=workspace, conversation_id="00000000")
    rc.read_back(loop, call, result)
    return result


def test_a_file_beside_the_chats_folder_is_a_failed_write(tmp_path):
    real = tmp_path / "CarlEgid_MCB/data/workspace/00000000"
    real.mkdir(parents=True)
    stray = _write(tmp_path, "CarlEgid/data/workspace/00000000 ", "video_face_tagger.py")
    result = _checked({"name": "write_file", "arguments": {"content": "x"}}, ToolResult("File created", files=[stray]), real)
    assert not result.ok and str(real) in result.output and result.files == []
    twin = _write(tmp_path, "CarlEgid/data/workspace/00000000", "video_face_tagger.py")
    assert not _checked({"name": "write_file", "arguments": {}}, ToolResult("ok", files=[twin]), real).ok


def test_a_file_in_the_chat_or_in_a_project_is_fine(tmp_path):
    real = tmp_path / "w" / "00000000"
    good = _write(real, "outputs", "a.txt")
    other = _write(tmp_path, "project", "a.py")
    result = _checked({"name": "write_file", "arguments": {}}, ToolResult("ok", files=[good, other]), real)
    assert result.ok


def test_a_file_missing_or_empty_fails(tmp_path):
    gone = tmp_path / "report.pdf"
    assert "not there" in _checked({"name": "create_document", "arguments": {}}, ToolResult("ok", files=[gone]), tmp_path).output
    gone.write_bytes(b"")
    assert "empty" in _checked({"name": "create_document", "arguments": {}}, ToolResult("ok", files=[gone]), tmp_path).output


def test_an_empty_file_may_be_the_point(tmp_path):
    empty = tmp_path / "__init__.py"
    empty.write_bytes(b"")
    assert _checked({"name": "write_file", "arguments": {"content": ""}}, ToolResult("ok", files=[empty]), tmp_path).ok
    assert _checked({"name": "run_python", "arguments": {}}, ToolResult("ok", files=[empty]), tmp_path, "code").ok


def _turn(log, outputs):
    loop = _loop()
    loop.tool_log, loop.tool_outputs, loop._ctx = log, outputs, SimpleNamespace(language="")
    return loop


CREATE = "ERROR: invalid arguments for create_document: missing required argument `markdown` (string)."


def test_silence_after_a_failed_tool_is_not_a_final_answer():
    loop = _turn([("create_document", False)], [CREATE])
    assert fr.unreported(loop, "")
    assert fr.unreported(loop, "Ecco il report.")
    assert not fr.unreported(loop, "Non sono riuscito a creare il PDF: mancava il testo.")
    assert not fr.unreported(loop, "create_document non è partito.")


def test_a_failure_repaired_later_needs_no_words():
    assert not fr.unreported(_turn([("read_file", False), ("web_search", True)], [CREATE, "ok"]), "Le notizie.")
    assert not fr.unreported(_turn([("create_document", False), ("create_document", True)], [CREATE, "ok"]), "Fatto.")


def test_a_failed_work_stays_open_after_other_calls():
    assert fr.unreported(_turn([("create_document", False), ("web_search", True)], [CREATE, "ok"]), "Fatto.")


def test_a_denial_is_no_failure_to_report():
    assert not fr.unreported(_turn([("run_shell", False)], ["ERROR: the user DENIED the permission"]), "Fatto.")


def test_the_closing_line_names_tool_and_error():
    loop = _turn([("create_document", False)], [CREATE])
    assert fr.closing(loop, "", fr.open_failures(loop)).startswith("Note: create_document failed (ERROR: invalid")
    assert fr.closing(loop, "Ecco.", fr.open_failures(loop)).startswith("Ecco.\n\nNote: ")


def _failing_tool(services):
    tool = services.tools.get("create_document")

    async def run(arguments, context):
        return ToolResult.failure(CREATE[7:])
    tool.run = run
    return tool


CALL = {"message": {"content": "", "tool_calls": [{"function": {"name": "create_document",
                                                                "arguments": {"markdown": "# Report"}}}]}, "done": True}


def test_a_scripted_turn_empty_twice_ends_with_the_line(services):
    from tests.unit.agents.loop.test_final_rewrites import _saved
    from tests.unit.agents.loop.test_loop_capability_check import turn
    from tests.unit.coding.verification.test_agent_loop_fixes import offline_runner

    runner, fake = offline_runner(services, [_failing_tool(services)])
    empty = {"message": {"content": ""}, "done": True}
    events = turn(services, runner, fake, [CALL, empty, empty], message="fammi il PDF")
    assert any("A tool failed" in str(m.get("content")) for m in fake.calls[-1])
    assert _saved(services, events)[-1].startswith("Nota: create_document non è riuscito")


def test_a_scripted_turn_that_names_it_stays_as_written(services):
    from tests.unit.agents.loop.test_final_rewrites import _saved
    from tests.unit.agents.loop.test_loop_capability_check import turn
    from tests.unit.coding.verification.test_agent_loop_fixes import offline_runner

    runner, fake = offline_runner(services, [_failing_tool(services)])
    honest = {"message": {"content": "Non sono riuscito a fare il PDF."}, "done": True}
    events = turn(services, runner, fake, [CALL, honest], message="fammi il PDF")
    assert _saved(services, events)[-1] == "Non sono riuscito a fare il PDF."
    assert len(fake.calls) == 2
