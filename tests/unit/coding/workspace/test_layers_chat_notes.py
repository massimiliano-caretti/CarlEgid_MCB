"""
Layered instruction files (engine/coding/workspace/project.py chat_notes_with_files, wired in engine/agents/chat/runner.py):
CarlEgid.chat.md, the general notes of the open project, is read in EVERY turn of a chat bound to the folder, while
CarlEgid.md / AGENTS.md / CLAUDE.md stay for the coding turns. A misclassification can only ADD rules.

  - ChatRunner, multi-turn coding -> conversation -> coding, with the file present and absent;
  - misclassified turns (a code question taken for conversation, a conversation taken for coding);
  - detection off: the general notes are read too; no folder / a network user's turn: never read;
  - no CarlEgid.chat.md: no trace of it anywhere and the prompts are those of the turn as before;
  - the stable prompt stays byte-identical between the requests of a turn (prompt-cache contract);
  - the Run page lists exactly the instruction files of the turn (imports included);
  - @imports, path fencing, secret refusal, the instruction lint and the size cap apply as to CarlEgid.md;
  - /init drafts CarlEgid.chat.md (append-only proposal, never an overwrite; owner only).
"""

from __future__ import annotations

import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from engine.agents.prompts.prompts import PromptContext, build_orchestrator_prompt
from engine.coding.turn import conversation_detection as cd
from engine.coding.knowledge import init_draft
from engine.coding.knowledge import instruction_lint as il
from engine.coding.workspace.project import (CHAT_NOTES_FILE, MAX_NOTES_CHARS, chat_notes_with_files, project_notes_section,
                                   project_notes_with_files)

CHAT_RULE = "Always call the user Max and answer in a friendly tone."
CODING_RULE = "Run pytest -q before declaring a fix done."
AGENTS_RULE = "Agents file: prefer small functions."
HARDWARE = "quale stampante laser devo comprare per collegarne 3 con Ethernet? bastano i cavi?"
LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.50", 50000)


def write_notes(project, chat=True, coding=True, agents=False):
    if chat:
        (project / CHAT_NOTES_FILE).write_text(f"# General\n{CHAT_RULE}\n", encoding="utf-8")
    if coding:
        (project / "CarlEgid.md").write_text(f"# Coding\n{CODING_RULE}\n", encoding="utf-8")
    if agents:
        (project / "AGENTS.md").write_text(f"# Agents\n{AGENTS_RULE}\n", encoding="utf-8")


# --------------------------------------------------------------------------- #
# Reading the file
# --------------------------------------------------------------------------- #

def test_absent_empty_or_outside_file_gives_nothing(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    assert chat_notes_with_files(project) == ("", [])
    (project / CHAT_NOTES_FILE).write_text("  \n\n", encoding="utf-8")
    assert chat_notes_with_files(project) == ("", [])
    # A symbolic link that leads outside the project is not read
    (project / CHAT_NOTES_FILE).unlink()
    outside = tmp_path / "elsewhere.md"
    outside.write_text("Secret plans from another folder.\n", encoding="utf-8")
    os.symlink(outside, project / CHAT_NOTES_FILE)
    assert chat_notes_with_files(project) == ("", [])
    # Only the root file counts: one in a subfolder is not an instruction file
    (project / CHAT_NOTES_FILE).unlink()
    (project / "sub").mkdir()
    (project / "sub" / CHAT_NOTES_FILE).write_text("Sub rules.\n", encoding="utf-8")
    assert chat_notes_with_files(project) == ("", [])


def test_present_file_is_read_and_capped_like_carlegid_md(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    write_notes(project, coding=False)
    section, files = chat_notes_with_files(project)
    assert files == [CHAT_NOTES_FILE] and CHAT_RULE in section
    assert section.startswith(f"## General notes of the open project ({CHAT_NOTES_FILE})")
    (project / CHAT_NOTES_FILE).write_text("q" * (MAX_NOTES_CHARS + 500), encoding="utf-8")
    section, _ = chat_notes_with_files(project)
    assert section.count("q") == MAX_NOTES_CHARS


def test_imports_fencing_and_secrets_apply(tmp_path, isolated_settings):
    project = tmp_path / "proj"
    (project / "docs").mkdir(parents=True)
    (project / "docs" / "tone.md").write_text("Tone: warm and short.\n", encoding="utf-8")
    (project / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
    (project / "config").mkdir()
    (project / "config" / "credentials.json").write_text("{\"key\": \"SECRETKEY\"}\n", encoding="utf-8")
    (tmp_path / "outside.md").write_text("Outside text.\n", encoding="utf-8")
    (project / CHAT_NOTES_FILE).write_text(
        "General rules. @docs/tone.md\nAlso @../outside.md and @.env and @config/credentials.json and @docs/missing.md\n", encoding="utf-8")
    section, files = chat_notes_with_files(project)
    assert "Tone: warm and short." in section and files == [CHAT_NOTES_FILE, "docs/tone.md"]
    assert "Outside text." not in section and "TOKEN=abc" not in section and "SECRETKEY" not in section
    # The lint finds the refused and missing imports of CarlEgid.chat.md, and its own section carries the line
    findings = il.lint_project(project)
    kinds = {(f.kind, f.subject) for f in findings if f.file == CHAT_NOTES_FILE}
    assert (il.BLOCKED_IMPORT, "../outside.md") in kinds and (il.BLOCKED_IMPORT, "config/credentials.json") in kinds
    assert (il.MISSING_PATH, "docs/missing.md") in kinds
    assert "[Instruction check]" in section and "outside.md" in section
    # ...and CarlEgid.md's notes do not repeat it (each file's findings go with its own section)
    assert "outside.md" not in project_notes_section(project)
    # Imports off: the file alone, nothing imported
    isolated_settings.agent.instruction_imports = False
    from engine.core import settings as settings_module
    original = settings_module.get_settings
    settings_module.loading.get_settings = lambda: isolated_settings
    try:
        section, files = chat_notes_with_files(project)
    finally:
        settings_module.loading.get_settings = original
    assert files == [CHAT_NOTES_FILE] and "Tone: warm and short." not in section


def test_lint_lists_the_chat_file_and_its_cap(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / CHAT_NOTES_FILE).write_text("See `src/missing.py`.\n" + "y" * (MAX_NOTES_CHARS + 10), encoding="utf-8")
    assert project / CHAT_NOTES_FILE in il.instruction_files(project)
    findings = [f for f in il.lint_project(project) if f.file == CHAT_NOTES_FILE]
    assert {f.kind for f in findings} == {il.MISSING_PATH, il.TRUNCATED}
    # A subfolder CarlEgid.chat.md is not an instruction file
    (project / "sub").mkdir()
    (project / "sub" / CHAT_NOTES_FILE).write_text("`nothing/here.py`\n", encoding="utf-8")
    assert project / "sub" / CHAT_NOTES_FILE not in il.instruction_files(project)


def test_project_notes_files_are_listed_with_imports(tmp_path):
    project = tmp_path / "proj"
    (project / "docs").mkdir(parents=True)
    (project / "docs" / "style.md").write_text("Style.\n", encoding="utf-8")
    (project / "CarlEgid.md").write_text("Rules @docs/style.md\n", encoding="utf-8")
    (project / "AGENTS.md").write_text("Agents rules that are long enough to be kept as an extra source.\n",
                                       encoding="utf-8")
    section, files = project_notes_with_files(project)
    assert files == ["CarlEgid.md", "docs/style.md", "AGENTS.md"]
    assert section == project_notes_section(project)


def test_prompt_places_the_general_notes_in_the_stable_part(tmp_path):
    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path, computer_access=False,
                project_notes="## Open code project\n\n### Project notes (CarlEgid.md) - follow them\nCoding rules")
    without = build_orchestrator_prompt(PromptContext(**base))
    assert build_orchestrator_prompt(PromptContext(**base, chat_notes="")) == without      # absent = byte-identical
    parts = build_orchestrator_prompt(PromptContext(**base, chat_notes="## General notes (CarlEgid.chat.md)\nHi"))
    assert "[project rules: CarlEgid.chat.md]" in parts.stable and "CarlEgid.chat.md" not in parts.dynamic
    assert parts.stable.index("General notes") < parts.stable.index("Coding rules")


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def setup(services, tmp_path, enabled=True):
    from tests.unit.coding.turn.test_intent_conversation_detection import setup as i126_setup

    return i126_setup(services, tmp_path, enabled)


def chat(services, project):
    from tests.unit.coding.turn.test_intent_conversation_detection import chat as i126_chat

    return i126_chat(services, project)


def turn(runner, fake, conversation, message, script, **options):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    fake.scripts = list(script)
    start = len(fake.calls)
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="off",
        **options))))
    return fake.calls[start:]


def system_of(request):
    return str(request[0].get("content")) if request and request[0].get("role") == "system" else ""


def instruction_decisions(runner, conversation_id):
    result = []
    for run in runner.task_store.runs(conversation_id):
        result.append([e for e in runner.task_store.events(run["id"])
                       if e["kind"] == "decision" and e.get("type") == "instruction_files"])
    return result


ANSWER = {"message": {"content": "Done."}, "done": True}
CODE_MESSAGE = "Fix the bug in calc.py: average() crashes on an empty list"
BACK_TO_CODE = "torniamo al codice: aggiungi un test per average in calc.py"


def three_turns(runner, fake, conversation):
    from tests.unit.agents.chat.test_workflow_examples import call

    first = turn(runner, fake, conversation, CODE_MESSAGE, [call("read_file", path="calc.py"), ANSWER])
    second = turn(runner, fake, conversation, HARDWARE, [{"message": {"content": "Three laser printers."}, "done": True}])
    third = turn(runner, fake, conversation, BACK_TO_CODE, [call("read_file", path="calc.py"), ANSWER])
    return first, second, third


def test_coding_conversation_coding_with_the_general_notes(services, tmp_path):
    project, runner, fake, selected = setup(services, tmp_path)
    write_notes(project)
    conversation = chat(services, project)
    first, second, third = three_turns(runner, fake, conversation)
    assert [kwargs.get("coding") for kwargs in selected] == [True, False, True]
    for request in first + third:                          # coding: both files, in every request of the turn
        assert CHAT_RULE in system_of(request) and CODING_RULE in system_of(request)
    for request in second:                                 # conversation: only the general notes
        assert CHAT_RULE in system_of(request) and CODING_RULE not in system_of(request)
    decisions = instruction_decisions(runner, conversation["id"])
    assert [d[0]["files"] for d in decisions] == [[CHAT_NOTES_FILE, "CarlEgid.md"], [CHAT_NOTES_FILE],
                                                   [CHAT_NOTES_FILE, "CarlEgid.md"]]
    assert all("permanent instructions" in d[0]["user_level"] for d in decisions)


def test_coding_conversation_coding_without_the_general_notes(services, tmp_path):
    project, runner, fake, selected = setup(services, tmp_path)
    write_notes(project, chat=False)
    conversation = chat(services, project)
    first, second, third = three_turns(runner, fake, conversation)
    everything = "\n".join(str(m.get("content")) for request in first + second + third for m in request)
    assert CHAT_NOTES_FILE not in everything and "General notes" not in everything
    assert all(CODING_RULE in system_of(r) for r in first + third) and all(CODING_RULE not in system_of(r) for r in second)
    decisions = instruction_decisions(runner, conversation["id"])
    assert [d[0]["files"] for d in decisions] == [["CarlEgid.md"], [], ["CarlEgid.md"]]


def test_without_the_file_the_prompts_match_the_turn_without_general_notes(services, tmp_path, monkeypatch):
    """Absent file: the requests are those of the same chat where the general notes are never even looked up."""
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import system_text

    from engine.agents.chat import turn_phases

    project, runner, fake, _ = setup(services, tmp_path)
    write_notes(project, chat=False)
    looked_up = chat(services, project)
    with_lookup = three_turns(runner, fake, looked_up)

    monkeypatch.setattr(turn_phases.tools, "chat_notes_with_files", lambda root: ("", []))
    plain = chat(services, project)
    without_lookup = three_turns(runner, fake, plain)
    ids = (looked_up["id"], plain["id"])
    for a, b in zip(with_lookup, without_lookup):
        assert [stable(system_text(m), *ids) for m in a] == [stable(system_text(m), *ids) for m in b]


def test_misclassified_turns_only_ever_add_rules(services, tmp_path, monkeypatch):
    project, runner, fake, _ = setup(services, tmp_path)
    write_notes(project, agents=True)
    conversation = chat(services, project)
    real = cd.classify

    # A code question taken for a conversation: the general notes are still there (and no coding rules)
    monkeypatch.setattr(cd, "classify", lambda text, **kw: cd.TurnKind(cd.CONVERSATION, cd.R_TOPIC, ("forced",)))
    taken_for_conversation = turn(runner, fake, conversation, CODE_MESSAGE, [ANSWER])
    assert CHAT_RULE in system_of(taken_for_conversation[0]) and CODING_RULE not in system_of(taken_for_conversation[0])
    # A conversation taken for coding: both files (and the lower-priority AGENTS.md), as before the classification
    monkeypatch.setattr(cd, "classify", lambda text, **kw: cd.TurnKind(cd.CODING, cd.R_CODE, ("forced",)))
    taken_for_coding = turn(runner, fake, conversation, HARDWARE, [ANSWER])
    system = system_of(taken_for_coding[0])
    assert CHAT_RULE in system and CODING_RULE in system and AGENTS_RULE in system
    monkeypatch.setattr(cd, "classify", real)
    decisions = instruction_decisions(runner, conversation["id"])
    assert [d[0]["files"] for d in decisions] == [[CHAT_NOTES_FILE], [CHAT_NOTES_FILE, "CarlEgid.md", "AGENTS.md"]]


def test_detection_off_reads_the_general_notes_too(services, tmp_path):
    project, runner, fake, _ = setup(services, tmp_path, enabled=False)
    write_notes(project)
    conversation = chat(services, project)
    requests = turn(runner, fake, conversation, HARDWARE, [ANSWER])
    assert CHAT_RULE in system_of(requests[0]) and CODING_RULE in system_of(requests[0])


def test_chat_without_a_folder_never_reads_it(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    project, runner, fake, _ = setup(services, tmp_path)
    write_notes(project)
    conversation = services.conversations.create_conversation(model=MODEL)     # no code folder
    requests = turn(runner, fake, conversation, HARDWARE, [ANSWER])
    assert CHAT_RULE not in system_of(requests[0]) and CODING_RULE not in system_of(requests[0])
    assert instruction_decisions(runner, conversation["id"])[0][0]["files"] == []


def test_cloned_folder_follows_the_trust_rules_of_carlegid_md(services, tmp_path):
    """A folder that is not opened as the chat's project (e.g. cloned by git_clone): neither file is read."""
    project, runner, fake, _ = setup(services, tmp_path)
    write_notes(project)
    conversation = services.conversations.create_conversation(model="m-small")
    services.guard.for_conversation(conversation["id"]).register_external_dir(project)    # as git_clone does
    requests = turn(runner, fake, conversation, f"read {project}/calc.py", [ANSWER])
    assert CHAT_RULE not in system_of(requests[0]) and CODING_RULE not in system_of(requests[0])
    # Opened as the project (that is what trusts it): both are read, exactly like CarlEgid.md
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    requests = turn(runner, fake, conversation, CODE_MESSAGE, [ANSWER])
    assert CHAT_RULE in system_of(requests[0]) and CODING_RULE in system_of(requests[0])


def test_stable_prompt_is_byte_identical_between_the_requests_of_a_turn(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    project, runner, fake, _ = setup(services, tmp_path)
    write_notes(project)
    conversation = chat(services, project)
    requests = turn(runner, fake, conversation, CODE_MESSAGE,
                    [call("read_file", path="calc.py"), call("read_file", path="tests/test_calc.py"), ANSWER])
    systems = [system_of(r) for r in requests if system_of(r)]
    assert len(systems) >= 3 and len(set(systems)) == 1 and CHAT_RULE in systems[0]
    # The next conversation turns share their own stable prompt too (prefix cache across turns of the same kind)
    a = turn(runner, fake, conversation, HARDWARE, [ANSWER])
    b = turn(runner, fake, conversation, "e quanto costa spedirlo in Italia? meteo permettendo", [ANSWER])
    assert system_of(a[0]) == system_of(b[0])


def test_folder_instructions_join_the_run_page_when_touched(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    project, runner, fake, _ = setup(services, tmp_path)
    (project / "tests" / "CarlEgid.md").write_text("Tests folder: use plain asserts, no fixtures from conftest.\n" * 4,
                                                   encoding="utf-8")
    conversation = chat(services, project)
    turn(runner, fake, conversation, "Fix the bug in tests/test_calc.py",
         [call("read_file", path="tests/test_calc.py"), ANSWER])
    decisions = instruction_decisions(runner, conversation["id"])[0]
    assert any(d.get("folder") and d["files"] == ["tests/CarlEgid.md"] for d in decisions)


# --------------------------------------------------------------------------- #
# /init drafts CarlEgid.chat.md
# --------------------------------------------------------------------------- #

def test_init_chat_draft_new_and_append_only(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "README.md").write_text("# Demo\n\n![badge](x.svg)\n\nDemo computes averages of measurements for the "
                                       "lab.\n\n## Install\n", encoding="utf-8")
    current, draft = init_draft.init_chat_content(project)
    assert current is None and "Demo computes averages" in draft
    assert "## Tone and language" in draft and "## About me" in draft and "## The project in words" in draft
    # Existing file: the user's text byte for byte, only the missing sections appended
    mine = "# Mine\n\n## Tone\nShort answers, please.   \n"
    (project / CHAT_NOTES_FILE).write_text(mine, encoding="utf-8")
    current, updated = init_draft.init_chat_content(project)
    assert current == mine and updated.startswith(mine.rstrip()) and "## Tone and language" not in updated
    assert "## About me" in updated and "## The project in words" in updated
    # Every section present: nothing proposed
    (project / CHAT_NOTES_FILE).write_text(updated, encoding="utf-8")
    current, again = init_draft.init_chat_content(project)
    assert current == again


def test_init_route_drafts_the_chat_file_and_writes_only_on_confirm(isolated_settings, tmp_path):
    from engine.main import create_app

    project = tmp_path / "proj"
    project.mkdir()
    (project / "app.py").write_text("print('hi')\n", encoding="utf-8")
    application = create_app()
    with TestClient(application, client=LOCAL) as local:
        services = application.state.services
        conversation = services.conversations.create_conversation()
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        reply = local.post("/api/projects/init", json={"conversation_id": conversation["id"], "file": "chat"})
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert body["exists"] is False and body["proposal"]["target_label"] == CHAT_NOTES_FILE
        assert not (project / CHAT_NOTES_FILE).exists()                    # nothing written before the confirm
        assert local.post("/api/projects/init", json={"conversation_id": conversation["id"], "file": "x"}).status_code == 400
        confirmed = local.post(f"/api/proposals/{body['proposal']['id']}/confirm", json={})
        assert confirmed.status_code == 200, confirmed.text
        assert "## Tone and language" in (project / CHAT_NOTES_FILE).read_text(encoding="utf-8")
        assert not (project / "CarlEgid.md").exists()
        again = local.post("/api/projects/init", json={"conversation_id": conversation["id"], "file": "chat"}).json()
        assert again["exists"] is True and again["proposal"] is None
    with TestClient(application, client=REMOTE) as remote:
        assert remote.post("/api/projects/init", json={"path": str(project), "file": "chat"}).status_code in (401, 403)


def test_slash_command_entry_exists():
    from pathlib import Path

    base = Path(__file__).resolve().parents[4]
    slash = (base / "interface/js/components/slash_commands.js").read_text(encoding="utf-8")
    assert 'id: "init-chat"' in slash and 'openInitDraft(controller.client, "chat")' in slash


def test_instruction_files_linked_out_of_the_project_are_never_read(tmp_path):
    """CarlEgid.md, a root AGENTS.md and a subfolder AGENTS.md that are links to a file outside the project (a cloned
    repository could ship "AGENTS.md -> ~/.ssh/id_rsa") never reach the prompt, exactly like CarlEgid.chat.md."""
    from engine.coding.turn.project_knowledge import resolve_folder_instructions, root_extra_sources

    project = tmp_path / "proj"
    (project / "sub").mkdir(parents=True)
    secret = tmp_path / "id_rsa"
    secret.write_text("PRIVATE KEY MATERIAL\n", encoding="utf-8")
    os.symlink(secret, project / "CarlEgid.md")
    os.symlink(secret, project / "AGENTS.md")
    os.symlink(secret, project / "sub" / "AGENTS.md")
    notes, files = project_notes_with_files(project)
    assert "PRIVATE KEY" not in notes and "CarlEgid.md" not in files and "AGENTS.md" not in files
    assert root_extra_sources(project, None) == ""
    assert resolve_folder_instructions(project, project / "sub" / "x.py") == []
    # A link that stays inside the project is still read
    (project / "docs.md").write_text("Use tabs.\n" * 20, encoding="utf-8")
    (project / "CarlEgid.md").unlink()
    os.symlink(project / "docs.md", project / "CarlEgid.md")
    assert "Use tabs." in project_notes_section(project)


# --------------------------------------------------------------------------- #
# CarlEgid.md / AGENTS.md / CLAUDE.md reach ONLY the coding turns (media turns, text-only models: never)
# --------------------------------------------------------------------------- #

MEDIA_MESSAGE = "genera un'immagine di un tramonto sul mare"
CLAUDE_RULE = "Claude file: keep the diffs minimal and readable."


def write_all_notes(project):
    write_notes(project, agents=True)
    (project / "CLAUDE.md").write_text(f"# Claude\n{CLAUDE_RULE}\n", encoding="utf-8")


def coding_rules_in(request) -> bool:
    sent = "\n".join(str(m.get("content")) for m in request)
    return CODING_RULE in sent or AGENTS_RULE in sent or CLAUDE_RULE in sent


def test_media_turn_gets_only_the_general_notes(services, tmp_path):
    """coding -> media -> coding: the media turn (a request to create an image) never gets the coding files."""
    from tests.unit.agents.chat.test_workflow_examples import call

    project, runner, fake, _ = setup(services, tmp_path)
    write_all_notes(project)
    conversation = chat(services, project)
    first = turn(runner, fake, conversation, CODE_MESSAGE, [call("read_file", path="calc.py"), ANSWER])
    media = turn(runner, fake, conversation, MEDIA_MESSAGE, [ANSWER])
    third = turn(runner, fake, conversation, BACK_TO_CODE, [call("read_file", path="calc.py"), ANSWER])
    assert first and media and third
    assert all(coding_rules_in(r) for r in first + third)
    assert not any(coding_rules_in(r) for r in media)
    assert all(CHAT_RULE in system_of(r) for r in media if system_of(r))
    files = [d[0]["files"] for d in instruction_decisions(runner, conversation["id"])]
    assert files[1] == [CHAT_NOTES_FILE]
    assert "CarlEgid.md" in files[0] and "CarlEgid.md" in files[2]


def test_media_turn_with_detection_off_gets_no_coding_files(services, tmp_path):
    project, runner, fake, _ = setup(services, tmp_path, enabled=False)
    write_all_notes(project)
    conversation = chat(services, project)
    media = turn(runner, fake, conversation, MEDIA_MESSAGE, [ANSWER])
    assert media and not any(coding_rules_in(r) for r in media)


def test_text_only_model_never_gets_the_coding_files(services, tmp_path):
    """A model without tools cannot code: in a chat bound to the folder, over several turns (code requests
    included), it gets the general notes only, never CarlEgid.md / AGENTS.md / CLAUDE.md."""
    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    project, runner, fake, _ = setup(services, tmp_path)
    write_all_notes(project)
    text_only = ModelInfo(name=MODEL, capabilities=[], context_length=8192, parameter_size="4.0B")

    async def get_model(name):
        return text_only if name == MODEL else None

    services.models.get = get_model
    conversation = chat(services, project)
    requests = []
    for message in (CODE_MESSAGE, HARDWARE, BACK_TO_CODE):
        requests += turn(runner, fake, conversation, message, [ANSWER])
    assert len(requests) >= 3
    assert not any(coding_rules_in(r) for r in requests)
    assert all(CHAT_RULE in system_of(r) for r in requests if system_of(r))
    files = [d[0]["files"] for d in instruction_decisions(runner, conversation["id"])]
    assert files == [[CHAT_NOTES_FILE]] * 3


def test_subfolder_instructions_never_reach_a_conversation_turn_that_reads_a_file(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    project, runner, fake, _ = setup(services, tmp_path)
    folder_rule = "Tests folder: use plain asserts, no fixtures from conftest."
    (project / "tests" / "CarlEgid.md").write_text((folder_rule + "\n") * 4, encoding="utf-8")
    conversation = chat(services, project)
    requests = turn(runner, fake, conversation, HARDWARE, [call("read_file", path="tests/test_calc.py"), ANSWER])
    assert len(requests) >= 2
    assert not any(folder_rule in str(m.get("content")) for r in requests for m in r)
    decisions = instruction_decisions(runner, conversation["id"])[0]
    assert not any(d.get("folder") for d in decisions)
