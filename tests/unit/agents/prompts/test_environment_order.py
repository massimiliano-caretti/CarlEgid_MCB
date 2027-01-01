"""
The Environment section of the stable prompt names the open project BEFORE the working folder of the chat and marks
the working folder as scratch (coding review 2026-10-12, project-root discipline: the model read the chat folder,
inside CarlEgid's data, as the place of the code). Without an open project the section is byte-identical to the one
of always. Through the real ChatRunner: the two turns of a chat with an open project send one system prompt, with
that order, and the second turn's requests extend the first's.
"""

from __future__ import annotations

from pathlib import Path

from engine.agents.prompts.prompts import PromptContext, environment_section


def ctx(**overrides) -> PromptContext:
    return PromptContext(model_name="m", model_has_vision=False, model_has_tools=True,
                         workspace=Path("/data/workspace/chat1"), computer_access=True, **overrides)


def test_project_first_and_workspace_marked_as_scratch(tmp_path):
    lines = environment_section(ctx(project_root=tmp_path)).splitlines()
    project = next(i for i, line in enumerate(lines) if line.startswith("- Project root: "))
    workspace = next(i for i, line in enumerate(lines) if line.startswith("- Working folder of this chat: "))
    assert project < workspace
    assert lines[project] == (f"- Project root: {tmp_path} — write every file of the task there (relative paths are "
                              "relative to it, and of the searches); never inside the working folder below")
    assert lines[workspace] == "- Working folder of this chat: /data/workspace/chat1  (scripts/, outputs/, downloads/: scratch, not the project)"
    assert lines[workspace + 1].startswith("- Computer access")


def test_without_a_project_the_section_is_the_one_of_always():
    section = environment_section(ctx())
    assert "Project root" not in section and "scratch" not in section
    assert "\n- Working folder of this chat: /data/workspace/chat1  (scripts/, outputs/, downloads/)\n- Computer access" in section
    # The worktree / added-folder notes still follow the working folder line
    section = environment_section(ctx(worktree_note="\n- Isolated worktree of X"))
    assert "downloads/)\n- Isolated worktree of X\n- Computer access" in section


def test_added_folders_follow_the_project_line(tmp_path):
    section = environment_section(ctx(project_root=tmp_path, extra_folders=(tmp_path / "lib",)))
    assert section.index("- Project root") < section.index("- Added working folders") < section.index("- Working folder of this chat")
    assert "downloads/: scratch, not the project)\n- Computer access" in section


def test_two_turns_of_a_project_chat_send_one_prompt_with_the_project_first(services, tmp_path):
    from tests.unit.agents.loop.test_tools_turns import assert_clean, make_project, tool_call, two_turns
    from tests.unit.llm.context.test_turn_prefix_extension import extends

    steps = [tool_call("read_file", path="pkg/lib.py"), {"message": {"content": "Looked."}, "done": True}]
    project = make_project(tmp_path)
    first, second, turn_1, turn_2, _ = two_turns(services, project, steps, [])
    assert_clean(first)
    assert_clean(second)
    systems = {r["messages"][0]["content"] for r in turn_1 + turn_2}
    assert len(systems) == 1                                        # byte-identical in both turns
    system = systems.pop()
    assert system.index(f"- Project root: {project}") < system.index("- Working folder of this chat:")
    assert "downloads/: scratch, not the project)" in system
    assert extends(turn_1[-1]["messages"], turn_2[0]["messages"])   # the second turn extends the first (prefix cache)
