"""
Hooks and slash commands of Claude Code's format through the real ChatRunner, over two turns each:
  - a UserPromptSubmit hook's additionalContext reaches the model as a step note (appended: every request of the
    turn extends the previous one), in both turns;
  - "/release-notes v2.0" loads that skill's body for the turn ($ARGUMENTS substituted), its allowed-tools narrow the
    tools offered and refuse any other call; the next plain turn has the normal tools and no skill note;
  - "/frontend:test unit" runs a file command: $1 and @file substituted, its !`command` never run;
  - a Stop hook that keeps blocking makes the turn go on at most agent.stop_hook_continuations times, per turn,
    and turn_stop is not run again after the answer.
"""

from __future__ import annotations

import asyncio
import json

from tests.unit.agents.loop.test_tools_turns import MODEL, drain, offline_runner, tool_call


def turns(services, project, messages_and_scripts):
    """Runs the turns in one chat; returns [(events, requests of that turn)]."""
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)     # the hooks' consent without a dialog
        done = []
        for message, scripts in messages_and_scripts:
            fake.scripts = list(scripts)
            before = len(fake.requests)
            events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                                    model=MODEL, language="en", verification="off")))
            done.append((events, fake.requests[before:]))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return done

    return asyncio.run(scenario())


def text_of(request) -> str:
    return "\n".join(str(m.get("content")) for m in request["messages"])


def tool_names(request) -> set[str]:
    return {tool["function"]["name"] for tool in request["tools"] or []}


def project_with(tmp_path, hooks: dict | None = None):
    project = tmp_path / "proj"
    (project / ".claude").mkdir(parents=True)
    (project / "a.txt").write_text("hello\n", encoding="utf-8")
    if hooks is not None:
        (project / ".claude" / "settings.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
    return project


def test_prompt_hook_context_reaches_the_model_as_a_note_in_both_turns(services, tmp_path):
    context = json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "additionalContext": "The team writes tabs, never spaces."}})
    project = project_with(tmp_path, {"UserPromptSubmit": [{"hooks": [{"type": "command",
                                                                       "command": f"echo '{context}'"}]}]})
    steps = [tool_call("read_file", path="a.txt"), {"message": {"content": "It says hello."}, "done": True}]
    (first, requests_1), (second, requests_2) = turns(services, project, [("Read a.txt please.", steps),
                                                                          ("And again.", [])])
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    for requests in (requests_1, requests_2):
        assert "Context from a project hook: The team writes tabs, never spaces." in text_of(requests[0])
    # Prefix-extension inside the turn: the second request starts with every message of the first one but its last
    # (the notes are rendered after the last message)
    shown = [m["content"] for m in requests_1[0]["messages"][:-1]]
    assert [m["content"] for m in requests_1[1]["messages"][:len(shown)]] == shown


def test_skill_invocation_loads_its_body_and_narrows_the_tools(services, tmp_path):
    project = project_with(tmp_path)
    skill = project / ".claude" / "skills" / "release-notes"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: release-notes\ndescription: Write the release notes of a version\n"
                                    "allowed-tools: Read, Grep\ndisable-model-invocation: true\n---\n"
                                    "Collect the changes of version $ARGUMENTS and write them as a list.\n",
                                    encoding="utf-8")
    steps = [tool_call("write_file", path="NOTES.md", content="x\n"), {"message": {"content": "Notes ready."}, "done": True}]
    (first, requests_1), (second, requests_2) = turns(services, project, [("/release-notes v2.0", steps),
                                                                          ("Thanks, now read a.txt.", [])])
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    note = text_of(requests_1[0])
    assert "invoked the skill /release-notes" in note and "Collect the changes of version v2.0" in note
    assert tool_names(requests_1[0]) <= {"read_file", "search_code", "ask_user"} and "read_file" in tool_names(requests_1[0])
    refused = [e for e in first if e["type"] == "tool_result" and e["name"] == "write_file"]
    assert refused and "not allowed while this command runs" in refused[0]["output"]
    assert not (project / "NOTES.md").exists()
    # The next turn: the earlier note stays where it was in the history (prefix cache), no new one is added
    assert text_of(requests_2[0]).count("invoked the skill /release-notes") == 1
    assert "write_file" in tool_names(requests_2[0])                       # the next turn: the normal tools again


def test_file_command_substitutes_and_never_runs_its_shell_lines(services, tmp_path):
    project = project_with(tmp_path)
    commands = project / ".claude" / "commands" / "frontend"
    commands.mkdir(parents=True)
    (commands / "test.md").write_text("---\ndescription: Run the frontend tests\nmodel: not-installed:1b\n---\n"
                                      "Run the $1 tests. Status: !`touch pwned.txt` Config: @a.txt\n", encoding="utf-8")
    (first, requests_1), (second, _) = turns(services, project, [("/frontend:test unit", []), ("Fine.", [])])
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    note = text_of(requests_1[0])
    assert "ran the command /frontend:test" in note and "Run the unit tests." in note
    assert "#### File @a.txt" in note and "hello" in note
    assert "NOTHING was run" in note and "touch pwned.txt" in note and not (project / "pwned.txt").exists()


def test_stop_hook_continuations_are_capped_per_turn(services, tmp_path):
    block = json.dumps({"decision": "block", "reason": "run the tests first"})
    project = project_with(tmp_path, {"Stop": [{"hooks": [{"type": "command",
                                                           "command": f"echo stop >> stop_log.txt; echo '{block}'"}]}]})
    services.settings.agent.stop_hook_continuations = 2
    (first, requests_1), (second, requests_2) = turns(services, project, [("Fix it.", []), ("Again.", [])])
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    # the answer + 2 continuations, each turn; "Fix it." with no file changed also gets the final gate's no-change note
    # once ("Again." asks for no change)
    assert len(requests_1) == 4 and len(requests_2) == 3
    assert "run the tests first" in text_of(requests_1[-1])
    assert (project / "stop_log.txt").read_text().split() == ["stop"] * 6  # never run again after the answer
