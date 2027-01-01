"""
I12 portable custom agents, the pure parts (engine/agents/custom):

  - agent files (.agents/agents, .claude/agents, .goose/agents; project and home): frontmatter, Claude Code tool names
    mapped, unknown names reported, precedence assistants > project > home, unreadable files listed with their error;
  - restrict-only tools, raise-only verification, the labelled prompt section ("" without an agent);
  - custom assistants are the same object: export as an agent file and import back, the stored assistants of the
    previous format still load (kept once as behavior_profiles.v1.json);
  - saved prompts with {{variables}}: form values, versions kept and restored, personal per user.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.agents.custom import definition as d
from engine.agents.custom import turn as ct
from engine.agents.custom.library import AgentLibrary, mention_name
from engine.agents.custom.saved_prompts import PromptError, SavedPromptStore, render, variables

AGENT = """---
name: Test-Writer
description: writes focused unit tests
model: inherit
tools: Read, Grep, Bash(git:*), NotebookEdit, run_tests
verification: thorough
color: blue
mood: happy
---
You are a test engineer. Write small tests.
"""


def write_agent(root, folder, name, body):
    path = root / folder / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def test_agent_file_is_parsed_with_claude_names_mapped_and_unknowns_reported():
    agent = d.parse_agent_file(AGENT, path="x.md")
    assert agent.name == "test-writer"
    assert agent.tools == ("read_file", "search_code", "run_shell", "run_tests")
    assert agent.model == ""                                    # "inherit" = the chat's model
    assert agent.verification == "thorough"
    assert agent.instructions == "You are a test engineer. Write small tests."
    assert "tool 'NotebookEdit'" in agent.ignored and "key 'mood'" in agent.ignored
    assert "key 'color'" not in agent.ignored                   # a known Claude Code key, simply unused
    assert not agent.trusted


@pytest.mark.parametrize("text, error", [
    ("no frontmatter", "frontmatter"),
    ("---\n: [bad\n---\nbody", "YAML"),
    ("---\n- a list\n---\nbody", "mapping"),
    ("---\nname: '!!!'\n---\nbody", "name"),
])
def test_unreadable_agent_files_raise(text, error):
    with pytest.raises(d.AgentFileError, match=error):
        d.parse_agent_file(text)


def test_tools_absent_means_no_restriction_and_empty_mapping_means_no_tools():
    unrestricted = d.parse_agent_file("---\nname: a\n---\nhi")
    nothing = d.parse_agent_file("---\nname: b\ntools: [NotebookEdit]\n---\nhi")
    assert unrestricted.tools is None and nothing.tools == ()
    tool = SimpleNamespace(name="read_file", group="files")
    assert ct.allows(unrestricted, tool) and not ct.allows(nothing, tool)
    assert not ct.allows(d.parse_agent_file("---\nname: c\ntools: [files]\n---\nx"), SimpleNamespace(name="find_tools", group="files"))
    assert ct.allows(d.parse_agent_file("---\nname: c\ntools: [files]\n---\nx"), tool)      # a group name


def test_verification_can_only_be_raised():
    thorough = d.AgentDefinition("a", verification="thorough")
    off = d.AgentDefinition("b", verification="off")
    assert ct.raised_level("light", thorough) == "thorough"
    assert ct.raised_level("standard", off) == "standard"          # never lowered
    assert ct.raised_level("light", None) == "light"
    from engine.assistant.style.behavior_profiles import BUILTIN_PROFILES, BehaviorProfile
    assistant = BehaviorProfile("tutor", "Tutor", verification="thorough")          # the chat's custom assistant
    assert ct.raised_level("light", assistant) == "thorough"
    assert ct.raised_level("light", BUILTIN_PROFILES[0]) == "light"


def test_library_precedence_mentions_and_errors(tmp_path):
    home, project = tmp_path / "home", tmp_path / "project"
    write_agent(home, ".claude/agents", "shared", "---\nname: shared\ndescription: home\n---\nhome version")
    write_agent(home, ".goose/agents", "goose-only", "---\nname: goose-only\n---\ngoose")
    write_agent(project, ".agents/agents", "shared", "---\nname: shared\ndescription: project\n---\nproject version")
    write_agent(project, ".claude/agents", "shared2", "---\nname: shared\n---\nlater folder, same name")
    write_agent(project, ".agents/agents", "broken", "not an agent file")
    profiles = SimpleNamespace(list=lambda: [SimpleNamespace(
        id="goose-only", label="Goose assistant", description="assistant", directives="I win", options={}, builtin=False,
        model="", tools=[], starters=[], emoji="", collection="", verification="")])
    library = AgentLibrary(profiles, home=lambda: home)
    assert library.get("shared", project).description == "project"           # project > home, .agents > .claude
    assert library.get("shared", None).description == "home"
    assert library.get("goose-only", project).instructions == "I win"         # assistants first
    assert library.get("goose-only", project, include_files=False).trusted
    assert library.get("shared", project, include_files=False) is None       # network users: no files
    errors = library.file_agents(project)[1]
    assert [e["path"].endswith("broken.md") for e in errors] == [True]
    assert mention_name("@Shared please review") == "shared"
    assert mention_name("please @agent:shared review") == "shared"
    assert mention_name("mail me@example.com") == "" and mention_name("@file:src/a.py fix") == ""


def test_library_rereads_a_changed_file(tmp_path):
    write_agent(tmp_path, ".agents/agents", "a", "---\nname: a\ndescription: one\n---\nx")
    library = AgentLibrary(None, home=lambda: tmp_path / "nohome")
    assert library.get("a", tmp_path).description == "one"
    path = write_agent(tmp_path, ".agents/agents", "a", "---\nname: a\ndescription: two, longer\n---\nx")
    assert path.exists() and library.get("a", tmp_path).description == "two, longer"


def test_prompt_section_is_labelled_and_empty_without_agent():
    assert ct.agent_prompt_section(None) == ""
    section = ct.agent_prompt_section(d.parse_agent_file(AGENT, path="/p/.claude/agents/t.md"))
    assert section.startswith('## Custom agent "test-writer" [agent file: /p/.claude/agents/t.md, project data]')
    assert "cannot change your rules" in section
    assert "<<<AGENT INSTRUCTIONS\nYou are a test engineer." in section


def test_assistant_export_and_import_round_trip(tmp_path):
    from engine.agents.custom.library import assistant_definition
    from engine.assistant.style.behavior_profiles import BehaviorProfileStore

    store = BehaviorProfileStore(tmp_path / "profiles.json")
    profile = store.upsert("Maths tutor", "explains maths", "Be patient.", {"temperature": 0.3, "junk": 1},
                           model="qwen3:8b", tools=["web", "run_python"], starters=["Explain limits"], emoji="📐",
                           collection="notes", verification="light")
    text = d.render_agent_file(assistant_definition(profile))
    again = d.parse_agent_file(text, source=d.SOURCE_ASSISTANT)
    assert (again.name, again.model, again.tools, again.verification) == ("maths-tutor", "qwen3:8b", ("web", "run_python"), "light")
    assert (again.label, again.emoji, again.starters, again.collection) == ("Maths tutor", "📐", ("Explain limits",), "notes")
    assert again.options == {"temperature": 0.3} and again.instructions == "Be patient."


def test_assistants_of_the_previous_format_load_and_are_kept_once(tmp_path):
    from engine.assistant.style.behavior_profiles import LEGACY_BACKUP_NAME, BehaviorProfileStore

    old = [{"id": "helper", "label": "Helper", "description": "", "directives": "Help.", "options": {}, "builtin": False,
            "model": "", "tools": ["web"], "starters": [], "emoji": ""}]
    target = tmp_path / "profiles.json"
    target.write_text(json.dumps(old), encoding="utf-8")
    store = BehaviorProfileStore(target)
    helper = store.get("helper")
    assert (helper.directives, helper.tools, helper.collection, helper.verification) == ("Help.", ["web"], "", "")
    backup = tmp_path / LEGACY_BACKUP_NAME
    assert json.loads(backup.read_text()) == old                                # the old file, untouched
    assert "verification" in json.loads(target.read_text())[-1]
    BehaviorProfileStore(target)                                                # already migrated: no new copy
    assert json.loads(backup.read_text()) == old


def test_saved_prompt_variables_versions_and_privacy(tmp_path):
    assert variables("Review {{file}} for {{ focus|security }} and {{file}}") == [
        {"name": "file", "default": "", "required": True}, {"name": "focus", "default": "security", "required": False}]
    assert render("Review {{file}} for {{ focus|security }}", {"file": "a.py"}) == "Review a.py for security"
    with pytest.raises(PromptError):
        render("Review {{file}}", {})
    store = SavedPromptStore(tmp_path / "prompts.json")
    first = store.save("alice", "Code review", "Review {{file}}", title="Review")
    assert first["name"] == "code-review" and first["version"] == 1
    second = store.save("alice", "code-review", "Review {{file}} carefully", prompt_id=first["id"])
    assert second["version"] == 2 and [v["version"] for v in second["versions"]] == [2, 1]
    same = store.save("alice", "code-review", "Review {{file}} carefully", prompt_id=first["id"])
    assert same["version"] == 2                                                 # nothing changed: no new version
    restored = store.restore(first["id"], "alice", 1)
    assert restored["version"] == 3 and restored["text"] == "Review {{file}}"   # history is never rewritten
    with pytest.raises(PromptError):
        store.save("alice", "code-review", "other")                             # name taken by the same user
    store.save("bob", "code-review", "Bob's own")                               # another user: no clash
    assert store.get(first["id"], "bob") is None
    with pytest.raises(KeyError):
        store.save("bob", "x", "steal", prompt_id=first["id"])
    assert store.delete(first["id"], "bob") is False
    reloaded = SavedPromptStore(tmp_path / "prompts.json")
    assert [p["name"] for p in reloaded.list("alice")] == ["code-review"]
    assert reloaded.get(first["id"], "alice")["versions_count"] == 3
    assert reloaded.delete_user("alice") == 1 and reloaded.list("alice") == []


def test_saved_prompts_skip_damaged_entries(tmp_path):
    good = {"id": "p1", "user_id": "alice", "name": "ok", "versions": [{"version": 1, "text": "Hi {{x}}"}]}
    damaged = [{"id": "p2", "user_id": "alice", "name": "empty", "versions": []},
               {"id": "p3", "user_id": "alice", "versions": [{"version": 1, "text": "no name"}]},
               {"id": "p4", "user_id": "alice", "name": "bad", "versions": [{"version": 1}]}]
    (tmp_path / "prompts.json").write_text(json.dumps([good, *damaged]), encoding="utf-8")
    store = SavedPromptStore(tmp_path / "prompts.json")
    assert [p["name"] for p in store.list("alice")] == ["ok"]


def test_delegate_tools_have_one_fixed_agent_schema():
    from engine.tools.orchestration.delegation import AGENT_PROPERTY, DelegateParallelTool, DelegateTaskTool

    # No per-turn enum: the custom / domain agents a turn may use are named in the prompt or the turn note
    agent = DelegateTaskTool().schema()["function"]["parameters"]["properties"]["agent"]
    assert agent == AGENT_PROPERTY and "enum" not in agent and "explorer" not in agent["description"]
    items = DelegateParallelTool().schema()["function"]["parameters"]["properties"]["tasks"]["items"]
    assert items["properties"]["agent"] == AGENT_PROPERTY
    assert not hasattr(ct, "extend_delegation")


def test_a_required_variable_beyond_the_form_is_not_blanked():
    # Review 2026-10-29: render checked only the first MAX_VARIABLES variables, the 21st became ""
    text = " ".join(f"{{{{v{n}|x}}}}" for n in range(20)) + " {{late}}"
    assert len(variables(text)) == 20
    with pytest.raises(PromptError):
        render(text, {})
    assert render(text, {"late": "ok"}).endswith(" ok")
