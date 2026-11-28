"""
Repair of mistyped paths for the read / list tools (engine/tools/framework/path_repair.py):
  - the case of a real chat: the chat's folder id with a dropped hex character and spaces before "/outputs"
    is repaired to the CURRENT chat's outputs folder (absolute, and relative to the install folder)
  - another chat's id (or a typo of it) is never repaired to the current chat nor into the other chat
  - write tools never use a repaired path: the suggestion is only in the error
  - short names: "outputs/x" reaches the chat's folder when the open project has no "outputs", the project's own
    "outputs/" wins when it exists
  - errors list the closest names and the chat's folder (shell-quoted when it has spaces)
  - setting off: errors and paths as before
  - a multi-turn ChatRunner turn where a scripted model lists the mistyped folder and gets its listing
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.ids import new_id


def make_context(services, conversation_id: str, project_root: Path | None = None, restricted: bool = False):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit,
                       project_root=project_root, restricted=restricted)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def typo_of(chat_id: str) -> str:
    """The log case: one hex character dropped."""
    return chat_id[:17] + chat_id[18:]


def chat_with_output(services, name="plot.png"):
    chat_id = new_id()
    context = make_context(services, chat_id)
    (context.workspace / "outputs" / name).write_bytes(b"\x89PNG")
    return chat_id, context


# --------------------------------------------------------------------------- #
# The log case
# --------------------------------------------------------------------------- #

def test_dropped_character_and_spaces_are_repaired_to_the_current_chat(services):
    from engine.tools.files.files import ListDirectoryTool

    chat_id, context = chat_with_output(services)
    workspace_dir = services.settings.paths.workspace_dir
    for raw in (f"{workspace_dir}/{typo_of(chat_id)}  /outputs/", f"{workspace_dir}/{typo_of(chat_id)} /outputs"):
        result = run(ListDirectoryTool(), {"path": raw}, context)
        assert result.ok, result.output
        real = context.workspace / "outputs"
        assert result.output.startswith(f"(path corrected: {real})\n{real}\n")
        assert "plot.png" in result.output
        # the permission checks see the same repaired path
        assert ListDirectoryTool().target_paths({"path": raw}, context) == [real]


def test_relative_data_workspace_path_is_repaired(services, tmp_path):
    from engine.tools.files.files import ListDirectoryTool, ReadFileTool

    chat_id, context = chat_with_output(services)
    (context.workspace / "outputs" / "notes.txt").write_text("hello\n")
    raw = f"data/workspace/{typo_of(chat_id)} /outputs"            # relative to the install folder (process cwd)
    listed = run(ListDirectoryTool(), {"path": raw}, context)
    assert listed.ok and "notes.txt" in listed.output
    project = tmp_path / "proj"
    project.mkdir()
    read = run(ReadFileTool(), {"path": f"data/workspace/{typo_of(chat_id)}/outputs/notes.txt"},
               make_context(services, chat_id, project_root=project))
    assert read.ok and "hello" in read.output and read.output.startswith("(path corrected: ")


def test_find_files_and_search_code_use_the_same_repair(services):
    from engine.tools.files.search import FindFilesTool, SearchCodeTool

    chat_id, context = chat_with_output(services)
    (context.workspace / "outputs" / "report.txt").write_text("total = 42\n")
    raw = f"{services.settings.paths.workspace_dir}/{typo_of(chat_id)} /outputs"
    found = run(FindFilesTool(), {"pattern": "*.txt", "path": raw}, context)
    assert found.ok and found.output.startswith("(path corrected: ") and "report.txt" in found.output
    searched = run(SearchCodeTool(), {"pattern": "total", "path": raw}, context)
    assert searched.ok and searched.output.startswith("(path corrected: ") and "42" in searched.output


# --------------------------------------------------------------------------- #
# No cross-chat access
# --------------------------------------------------------------------------- #

def test_another_chats_id_is_never_repaired(services):
    from engine.tools.files.files import ListDirectoryTool

    chat_id, context = chat_with_output(services)
    other_id, other = chat_with_output(services, name="secret.png")
    workspace_dir = services.settings.paths.workspace_dir
    # a typo of the OTHER chat's id: not near the current id -> not repaired, and not into the other chat
    result = run(ListDirectoryTool(), {"path": f"{workspace_dir}/{typo_of(other_id)}/outputs"}, context)
    assert not result.ok and "secret.png" not in result.output and "plot.png" not in result.output
    assert other_id not in result.output                 # the hint never lists the other chats' folders
    # the other chat's id with spaces: the whitespace repair never lands in another chat's folder
    result = run(ListDirectoryTool(), {"path": f"{workspace_dir}/{other_id} /outputs"}, context)
    assert not result.ok and "secret.png" not in result.output
    # an existing folder of another chat is never redirected to the current chat
    from engine.tools.framework.path_repair import repair_candidate
    assert repair_candidate(f"{workspace_dir}/{other_id}/missing", Path.cwd(), context) is None


def test_network_user_repair_stays_in_their_chats(services):
    from engine.tools.framework.path_repair import repair_candidate

    chat_id, context = chat_with_output(services)
    restricted = make_context(services, chat_id, restricted=True)
    raw = f"{services.settings.paths.workspace_dir}/{typo_of(chat_id)} /outputs"
    assert repair_candidate(raw, restricted.workspace, restricted) is None     # the chat is not theirs in the db


def test_hints_never_list_folders_the_user_cannot_see(services, tmp_path):
    from engine.tools.framework.path_repair import missing_path_hint

    chat_id, context = chat_with_output(services)
    other_id, other = chat_with_output(services, name="secret.png")
    # inside another chat's folder: its names are never listed (the owner's model included)
    hint = missing_path_hint("x", other.workspace / "outputs" / "secrett.png", Path.cwd(), context)
    assert "secret.png" not in hint and "this chat's folder" in hint
    # a network user never gets the listing of a folder outside their chats
    (tmp_path / "owner_private.txt").write_text("x")
    restricted = make_context(services, chat_id, restricted=True)
    hint = missing_path_hint("x", tmp_path / "owner_privat.txt", Path.cwd(), restricted)
    assert "owner_private" not in hint


# --------------------------------------------------------------------------- #
# Write tools: suggestion only
# --------------------------------------------------------------------------- #

def test_writes_are_not_repaired(services):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import WriteFileTool

    chat_id, context = chat_with_output(services)
    target = context.workspace / "outputs" / "notes.txt"
    target.write_text("old\n")
    raw = f"{services.settings.paths.workspace_dir}/{typo_of(chat_id)} /outputs/notes.txt"
    assert WriteFileTool().target_paths({"path": raw}, context) != [target]
    result = run(EditFileTool(), {"path": raw, "old_text": "old", "new_text": "new"}, context)
    assert not result.ok
    assert f"did you mean {target}?" in result.output
    run(WriteFileTool(), {"path": raw, "content": "new\n"}, context)
    assert target.read_text() == "old\n"



def test_a_new_file_is_never_created_under_a_spaced_or_copied_chat_folder(services, tmp_path):
    """Live 2026-10-23 (VS Code): "data/workspace/<chat id> /video_face_tagger.py" created, in the owner's project,
    a copy of CarlEgid's working folder ending with a space. A new file there is refused with the right paths."""
    from engine.tools.files.files import WriteFileTool

    chat_id, _ = chat_with_output(services)
    project = tmp_path / "proj"
    project.mkdir()
    context = make_context(services, chat_id, project_root=project)
    spaced = run(WriteFileTool(), {"path": f"data/workspace/{chat_id} /tagger.py", "content": "x = 1\n"}, context)
    assert not spaced.ok and "ends with a space" in spaced.output and not (project / "data").exists()
    copied = run(WriteFileTool(), {"path": f"data/workspace/{chat_id}/tagger.py", "content": "x = 1\n"}, context)
    assert not copied.ok and repr(str(project / "tagger.py")) in copied.output
    assert not (project / "data").exists()
    plain = run(WriteFileTool(), {"path": "tools/tagger.py", "content": "x = 1\n"}, context)
    assert plain.ok and (project / "tools" / "tagger.py").read_text() == "x = 1\n"
    inside = run(WriteFileTool(), {"path": f"{context.workspace}/tagger.py", "content": "x = 1\n"}, context)
    assert inside.ok and (context.workspace / "tagger.py").exists()


# --------------------------------------------------------------------------- #
# Short names of the chat folders
# --------------------------------------------------------------------------- #

def test_short_name_reaches_the_chat_folder_when_the_project_has_none(services, tmp_path):
    from engine.tools.files.files import ReadFileTool
    from engine.tools.files.search import FindFilesTool

    project = tmp_path / "proj"
    project.mkdir()
    chat_id, _ = chat_with_output(services, name="x.png")
    context = make_context(services, chat_id, project_root=project)
    (context.workspace / "outputs" / "x.txt").write_text("from the chat\n")
    read = run(ReadFileTool(), {"path": "outputs/x.txt"}, context)
    assert read.ok and "from the chat" in read.output
    assert read.output.startswith(f"(path corrected: {context.workspace / 'outputs' / 'x.txt'})")
    found = run(FindFilesTool(), {"pattern": "x.png", "path": "outputs"}, context)
    assert found.ok and "x.png" in found.output


def test_the_projects_own_outputs_folder_wins(services, tmp_path):
    from engine.tools.files.files import ReadFileTool

    project = tmp_path / "proj"
    (project / "outputs").mkdir(parents=True)
    (project / "outputs" / "x.txt").write_text("from the project\n")
    chat_id, _ = chat_with_output(services)
    context = make_context(services, chat_id, project_root=project)
    (context.workspace / "outputs" / "x.txt").write_text("from the chat\n")
    read = run(ReadFileTool(), {"path": "outputs/x.txt"}, context)
    assert read.ok and "from the project" in read.output and "path corrected" not in read.output
    # a file missing from the project's outputs/ is not looked for in the chat
    (context.workspace / "outputs" / "only_chat.txt").write_text("chat\n")
    missing = run(ReadFileTool(), {"path": "outputs/only_chat.txt"}, context)
    assert not missing.ok


# --------------------------------------------------------------------------- #
# Errors with suggestions; setting off
# --------------------------------------------------------------------------- #

def test_errors_name_the_closest_names_and_the_chat_folder(services, tmp_path):
    from engine.tools.files.files import ListDirectoryTool, ReadFileTool

    project = tmp_path / "proj"
    (project / "src").mkdir(parents=True)
    (project / "srv").mkdir()
    chat_id, _ = chat_with_output(services)
    context = make_context(services, chat_id, project_root=project)
    result = run(ListDirectoryTool(), {"path": str(project / "srcc")}, context)
    assert not result.ok
    assert result.output.startswith(f"ERROR: not a folder: {project / 'srcc'}. closest names in {project}: src")
    assert f"the open project is {project}" in result.output         # the project, not CarlEgid's own folder
    assert "this chat's folder is" not in result.output
    read = run(ReadFileTool(), {"path": "srcc/main.py"}, context)
    assert "closest names in" in read.output and "src" in read.output


def test_chat_folder_with_spaces_is_given_shell_quoted(services, tmp_path):
    from engine.tools.files.files import ListDirectoryTool

    services.settings.paths.data_dir = tmp_path / "my data"
    chat_id, context = chat_with_output(services)
    result = run(ListDirectoryTool(), {"path": str(tmp_path / "nothing_here")}, context)
    assert f"'{context.workspace}'" in result.output


def test_setting_off_keeps_the_old_paths_and_errors(services):
    from engine.tools.files.files import ListDirectoryTool

    services.settings.agent.read_path_repair = False
    chat_id, context = chat_with_output(services)
    raw = f"{services.settings.paths.workspace_dir}/{typo_of(chat_id)} /outputs"
    result = run(ListDirectoryTool(), {"path": raw}, context)
    assert result.output == f"ERROR: not a folder: {Path(raw).resolve()}"
    assert ListDirectoryTool().target_paths({"path": raw}, context) == [Path(raw).resolve()]


def test_settings_default():
    from engine.core.settings import AgentSettings

    assert AgentSettings().read_path_repair is True


def test_edit_distance():
    from engine.tools.framework.path_repair import edit_distance, strip_component_spaces

    assert edit_distance("abcdef", "abdef") == 1
    assert edit_distance("abcdef", "xyzdef") == 3
    assert strip_component_spaces("a/b") is None
    assert strip_component_spaces("/a /b/ ") == "/a/b"
    assert strip_component_spaces("a/ ../b") is None            # never a new ".." component


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_where_the_model_lists_the_mistyped_outputs_folder(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("list_directory"), services.tools.get("read_file")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        context = make_context(services, conversation["id"])
        (context.workspace / "outputs" / "chart.png").write_bytes(b"\x89PNG")
        wrong = f"{services.settings.paths.workspace_dir}/{typo_of(conversation['id'])}  /outputs/"
        fake.scripts = [call("list_directory", path=wrong),
                        {"message": {"content": "The outputs folder holds chart.png."}, "done": True}]
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="What is in your outputs?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, events, context

    conversation, events, context = asyncio.run(scenario())
    assert events[-1]["type"] == "done"
    assert not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert tool_messages and "(path corrected: " in tool_messages[0]["content"]
    assert "chart.png" in tool_messages[0]["content"]
    assert any("chart.png" in str(m.get("content")) for m in fake.calls[-1])


def test_mistyped_chat_id_in_a_shell_command_and_a_script_is_repaired(services):
    from engine.tools.framework.path_repair import repair_chat_ids_in_text

    chat_id, context = chat_with_output(services, "song.wav")
    current = context.workspace
    workspace = Path(services.settings.paths.workspace_dir)
    typo = typo_of(current.name)
    command = f'ls -la "{workspace}/{typo}/outputs/song.wav"'
    fixed, note = repair_chat_ids_in_text(command, context)
    assert fixed == f'ls -la "{current}/outputs/song.wav"'          # the chat's real folder (its home's media)
    assert typo in note and current.name in note
    code = f'open("data/workspace/{typo}/outputs/song.wav", "rb")'
    fixed, note = repair_chat_ids_in_text(code, context)
    assert f"data/workspace/{current.name}/outputs/song.wav" in fixed and note
    # another chat's existing folder and an unrelated id are left alone
    other = workspace / new_id()
    (other / "outputs").mkdir(parents=True)
    text = f"cat {other}/outputs/x.txt {workspace}/zzzzzzzzzzzzzzzz/outputs/y"
    assert repair_chat_ids_in_text(text, context) == (text, "")


def test_run_shell_uses_the_repaired_chat_folder(services):
    from engine.tools.code.execution import RunShellTool

    chat_id, context = chat_with_output(services, "song.wav")
    current = context.workspace
    workspace = Path(services.settings.paths.workspace_dir)
    result = run(RunShellTool(), {"command": f'ls "{workspace}/{typo_of(current.name)}/outputs/"'}, context)
    assert result.ok, result.output
    assert "song.wav" in result.output and "chat folder corrected" in result.output


def test_a_copied_chat_folder_with_the_project_name_points_into_the_project(services, tmp_path):
    """Live 2026-11-06 (VS Code, FACE_TAG): ".../data/workspace/<chat>/FACE_TAG/tests/x.py" is the project's tests/x.py."""
    from engine.tools.files.files import WriteFileTool

    chat_id, _ = chat_with_output(services)
    project = tmp_path / "FACE_TAG"
    project.mkdir()
    context = make_context(services, chat_id, project_root=project)
    raw = f"home/u/data/workspace/{chat_id}/FACE_TAG/tests/test_core.py"
    copied = run(WriteFileTool(), {"path": raw, "content": "x = 1\n"}, context)
    assert not copied.ok and repr(str(project / "tests" / "test_core.py")) in copied.output


def test_shell_files_made_in_carlegids_folder_of_a_coding_chat_are_flagged(services, tmp_path):
    """Live 2026-11-06: run_shell `cat > <workspace>/FACE_TAG/...` built the project outside the open folder, silently."""
    from engine.tools.code.execution import misplaced_project_files

    chat_id, _ = chat_with_output(services)
    project = tmp_path / "FACE_TAG"
    project.mkdir()
    context = make_context(services, chat_id, project_root=project)
    stray = context.workspace / "FACE_TAG" / "core" / "engine.py"
    stray.parent.mkdir(parents=True)
    stray.write_text("x = 1\n")
    own = context.workspace / "outputs" / "plot.png"
    note = misplaced_project_files([stray, own], context.workspace, context)
    assert note.startswith("WARNING") and str(stray) in note and str(own) not in note and str(project) in note
    assert misplaced_project_files([own], context.workspace, context) == ""
    assert misplaced_project_files([stray], context.workspace, make_context(services, chat_id)) == ""   # no project


def test_a_relative_path_prefixed_with_the_projects_name_lands_in_the_project(services, tmp_path):
    """Live 2026-11-06 (FACE_TAG): "FACE_TAG/core/engine.py" built FACE_TAG/FACE_TAG/core/engine.py."""
    from engine.tools.files.files import ListDirectoryTool, ReadFileTool, WriteFileTool

    chat_id, _ = chat_with_output(services)
    project = tmp_path / "FACE_TAG"
    (project / "core").mkdir(parents=True)
    (project / "tests").mkdir()
    (project / "tests" / "test_a.py").write_text("x = 1\n")
    context = make_context(services, chat_id, project_root=project)
    written = run(WriteFileTool(), {"path": "FACE_TAG/core/engine.py", "content": "y = 2\n"}, context)
    assert written.ok and (project / "core" / "engine.py").read_text() == "y = 2\n"
    assert not (project / "FACE_TAG").exists()
    read = run(ReadFileTool(), {"path": "FACE_TAG/tests/test_a.py"}, context)
    assert read.ok and "x = 1" in read.output
    listed = run(ListDirectoryTool(), {"path": "FACE_TAG"}, context)
    assert listed.ok and "core/" in listed.output


def test_a_new_package_named_like_the_project_is_still_created(services, tmp_path):
    from engine.tools.files.files import WriteFileTool

    chat_id, _ = chat_with_output(services)
    project = tmp_path / "myapp"
    project.mkdir()
    context = make_context(services, chat_id, project_root=project)
    written = run(WriteFileTool(), {"path": "myapp/__init__.py", "content": ""}, context)
    assert written.ok and (project / "myapp" / "__init__.py").exists()
    again = run(WriteFileTool(), {"path": "myapp/core.py", "content": "z = 3\n"}, context)   # the package exists now
    assert again.ok and (project / "myapp" / "core.py").exists()


def test_the_projects_path_repeated_or_guessed_wrong_lands_in_the_project(services, tmp_path):
    """Live 2026-11-06 (FACE_TAG): "CARLEGID_CODING/FACE_TAG/core/engine.py" relative, the absolute path without its
    "/", and "~/Scrivania/PYTHON CODE/CARLEGID_CODING/FACE_TAG/..." (a parent that does not exist)."""
    from engine.coding.workspace.paths import resolve_code_path
    from engine.tools.files.files import ReadFileTool, WriteFileTool

    chat_id, _ = chat_with_output(services)
    project = tmp_path / "CARLEGID_CODING" / "FACE_TAG"
    (project / "core").mkdir(parents=True)
    (project / "core" / "engine.py").write_text("x = 1\n")
    context = make_context(services, chat_id, project_root=project)
    target = project / "core" / "engine.py"
    assert resolve_code_path("CARLEGID_CODING/FACE_TAG/core/engine.py", context) == target
    assert resolve_code_path(str(target).lstrip("/"), context) == target
    guessed = tmp_path / "Scrivania" / "PYTHON CODE" / "CARLEGID_CODING" / "FACE_TAG" / "core" / "engine.py"
    assert resolve_code_path(str(guessed), context) == target
    read = run(ReadFileTool(), {"path": str(guessed)}, context)
    assert read.ok and "x = 1" in read.output
    written = run(WriteFileTool(), {"path": "CARLEGID_CODING/FACE_TAG/gui/app.py", "content": "y = 2\n"}, context)
    assert written.ok and (project / "gui" / "app.py").exists() and not (project / "CARLEGID_CODING").exists()


def test_a_real_folder_named_like_the_project_elsewhere_is_left_alone(services, tmp_path):
    from engine.coding.workspace.paths import resolve_code_path

    chat_id, _ = chat_with_output(services)
    project = tmp_path / "work" / "FACE_TAG"
    project.mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    context = make_context(services, chat_id, project_root=project)
    assert resolve_code_path(str(other / "FACE_TAG" / "x.py"), context) == other / "FACE_TAG" / "x.py"
