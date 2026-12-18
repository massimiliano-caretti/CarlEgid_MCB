"""
Learned rules installed as hooks (SG-5), enforced through the real ChatRunner and agent loop with a scripted model
(multi-turn: the next turn of the chat still works):

  - a guard "ask": the dialog appears even with full access and names the learned rule; refused, the command does not
    run; the hook records that it fired; switched off, the same kind of call runs without the dialog;
  - a guard "deny" on a folder: the write is refused without a dialog, the model told which rule refused it;
  - a check: a written Python function without type hints gets the report the model reads, a correct one gets none;
  - a run: the user's command runs as an after_edit project hook after a matching write;
  - nothing is enforced before the user's OK (an offer alone changes nothing), and a deleted rule takes its hook away.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.memory.correction_learner import feedback_content
from engine.memory.rule_hooks.offers import install, offer
from engine.memory.rule_hooks.store import rule_hook_store
from engine.security.permissions import rule_sources
from tests.unit.security.permissions.test_guard_and_learning import offline_embeddings
from tests.unit.security.permissions.test_permission_rules_turns import Chat


@pytest.fixture(autouse=True)
def _fresh_file_cache():
    rule_sources.reset_cache()
    yield
    rule_sources.reset_cache()


def learned(services, rule: str, command: str | None = None, confirm: bool = True) -> tuple[dict, dict | None]:
    """A rule saved as the learner saves it, offered as a hook and (confirm) installed: (memory, hook)."""
    offline_embeddings(services)
    memory = asyncio.run(services.long_term_memory.save(content=feedback_content(rule), description=rule,
                                                        memory_type="feedback", user_id=None))
    proposal = offer(services, memory, None, None)
    assert proposal is not None and proposal["kind"] == "rule_hook"
    if not confirm:
        return memory, None
    _, hook = install(services, proposal["id"], None, command, restricted=False)
    return memory, hook


def answer(text="Done."):
    return {"message": {"content": text}, "done": True}


def tool_texts(chat) -> list[str]:
    return [str(m["content"]) for m in chat.tool_messages()]


def test_an_ask_guard_asks_names_the_rule_fires_and_can_be_switched_off(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    _, hook = learned(services, "Non lanciare mai `echo` senza chiedermelo.")
    services.permissions.set_policy("run_shell", "auto")
    chat = Chat(services, tmp_path, decision="deny")
    chat.turn("say hello", [call("run_shell", command="echo hello"), answer("Not run.")], full_access=True)
    (request,) = chat.requests                                         # asked although full access is on
    assert request["permission_rule"]["rule"] == "Bash(echo:*)" and request["permission_rule"]["decided"] == "ask"
    assert request["permission_rule"]["source"].startswith('learned rule "Non lanciare mai')
    assert not chat.results[-1]["ok"] and "DENIED" in tool_texts(chat)[-1]
    fired = rule_hook_store(services).get(hook["id"])
    assert fired["fired"] == 1 and fired["last_fired_at"]
    # Switched off from the memory panel: the next turn's command runs without the dialog
    rule_hook_store(services).set_enabled(hook["id"], False)
    chat.turn("again", [call("run_shell", command="echo hello"), answer()], full_access=True)
    assert len(chat.requests) == 1 and chat.results[-1]["ok"] and "hello" in chat.results[-1]["output"]
    assert rule_hook_store(services).get(hook["id"])["fired"] == 1


def test_a_deny_guard_on_a_folder_refuses_the_write(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    learned(services, "Never write to the folder `data`.")
    chat = Chat(services, tmp_path, tools=("write_file", "read_file"))
    chat.turn("save the numbers", [call("write_file", path="data/numbers.txt", content="1 2 3\n"), answer("Refused.")],
              full_access=True)
    assert chat.requests == [] and not chat.results[-1]["ok"]
    refused = tool_texts(chat)[-1]
    assert "REFUSED by the user's permission rule Edit(data/**)" in refused and "learned rule" in refused
    assert not (chat.project / "data" / "numbers.txt").exists()
    # The next turn writes elsewhere as before
    chat.turn("save them in notes", [call("write_file", path="notes.txt", content="1 2 3\n"), answer()], full_access=True)
    assert chat.results[-1]["ok"] and (chat.project / "notes.txt").read_text() == "1 2 3\n"


def test_a_check_reports_a_function_without_type_hints_to_the_model(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    _, hook = learned(services, "Always add type hints to Python functions.")
    chat = Chat(services, tmp_path, tools=("write_file", "read_file"))
    chat.turn("write a helper", [call("write_file", path="helper.py", content="def double(x):\n    return 2 * x\n"),
                                 answer()], full_access=True)
    report = tool_texts(chat)[-1]
    assert "[Rule check]" in report and "functions without complete type hints: double (line 1)" in report
    assert rule_hook_store(services).get(hook["id"])["fired"] == 1
    chat.turn("fix it", [call("write_file", path="helper.py", content="def double(x: int) -> int:\n    return 2 * x\n"),
                         answer()], full_access=True)
    assert "[Rule check]" not in tool_texts(chat)[-1] and chat.results[-1]["ok"]
    assert rule_hook_store(services).get(hook["id"])["fired"] == 1
    # A file the rule does not speak of is not read
    chat.turn("notes", [call("write_file", path="notes.md", content="def x(y): pass\n"), answer()], full_access=True)
    assert "[Rule check]" not in tool_texts(chat)[-1]


def test_a_run_hook_runs_the_users_command_after_a_matching_edit(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    _, hook = learned(services, "Every time you edit a Python file, run `echo learned-hook-ran`.")
    assert hook["spec"]["event"] == "after_edit" and hook["spec"]["command"] == "echo learned-hook-ran"
    services.permissions.set_policy("run_shell", "auto")
    chat = Chat(services, tmp_path, tools=("write_file", "read_file"), decision="allow")
    chat.turn("write it", [call("write_file", path="tool.py", content="X = 1\n"), answer()], full_access=True)
    output = tool_texts(chat)[-1]
    assert "$ echo learned-hook-ran -> OK" in output, output
    assert rule_hook_store(services).get(hook["id"])["fired"] == 1
    chat.turn("and a note", [call("write_file", path="note.txt", content="x\n"), answer()], full_access=True)
    assert "learned-hook-ran" not in tool_texts(chat)[-1]                  # not a Python file


def test_nothing_is_enforced_before_the_users_ok_and_a_deleted_rule_takes_its_hook(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    memory, _ = learned(services, "Never write to the folder `data`.", confirm=False)
    chat = Chat(services, tmp_path, tools=("write_file", "read_file"))
    chat.turn("save", [call("write_file", path="data/a.txt", content="a\n"), answer()], full_access=True)
    assert chat.results[-1]["ok"]                                       # offered only: nothing enforced
    memory, hook = learned(services, "Never write to the folder `cache`.")
    assert rule_hook_store(services).get(hook["id"]) is not None
    services.long_term_memory.delete(memory["id"], None)
    rule_hook_store(services).remove_for_memory(memory["id"])            # what the delete route does
    chat.turn("save", [call("write_file", path="cache/a.txt", content="a\n"), answer()], full_access=True)
    assert chat.results[-1]["ok"]
