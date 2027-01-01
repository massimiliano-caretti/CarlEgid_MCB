"""
The conventions digest in the project notes (engine/coding/workspace/project.py project_notes_with_files, setting
agent.conventions_digest, default on):

  - a project without notes, or whose notes / knowledge do not document conventions, gets the block after the notes
    and before the instruction-check line; a project that documents them (CarlEgid.md heading, knowledge file
    Conventions section) does not;
  - setting off = the notes exactly as before, byte for byte; documented projects and projects with nothing to
    detect are byte-identical on and off;
  - ChatRunner, multi-turn: the block is in the stable system prompt of every request of a coding turn, absent from a
    conversation turn, the same bytes in the next coding turn even after a sampled file changed, absent from every
    request with the setting off.
"""

from __future__ import annotations

from engine.coding.knowledge import conventions_digest as cd
from engine.coding.workspace.project import project_notes_section, project_notes_with_files
from tests.unit.agents.specialists.test_curated_memory_team import python_repo
from tests.unit.coding.workspace.test_layers_chat_notes import (ANSWER, BACK_TO_CODE, CODE_MESSAGE, HARDWARE, chat,
                                                                setup, system_of, turn)

KNOWLEDGE = ("# Engineering knowledge\n\n## Architecture\n- demo/ - the package\n\n## Commands\n- test: make test\n\n"
             "## Conventions\n- snake_case functions, 4 spaces\n\n## Critical modules\n- (none yet)\n\n"
             "## Decisions\n- (none yet)\n\n## Incidents\n- (none yet)\n")


def without_digest(section: str) -> str:
    """The section with its digest block removed (the bytes the notes had before the feature)."""
    start = section.index(f"\n\n{cd.DIGEST_TITLE}")
    end = section.find("\n\n", start + 2)
    return section[:start] + (section[end:] if end >= 0 else "")


def digest_off(isolated_settings, root):
    isolated_settings.agent.conventions_digest = False
    try:
        return project_notes_with_files(root)
    finally:
        isolated_settings.agent.conventions_digest = True


# --------------------------------------------------------------------------- #
# Project notes
# --------------------------------------------------------------------------- #

def test_block_follows_the_notes_when_they_document_no_conventions(tmp_path, isolated_settings):
    cd.clear_cache()
    root = python_repo(tmp_path / "py")
    section, files = project_notes_with_files(root)
    assert files == [] and cd.DIGEST_TITLE in section and section == project_notes_section(root)
    assert section.index("There is no CarlEgid.md file yet") < section.index(cd.DIGEST_TITLE)
    assert "- Python indentation: 4 spaces" in section
    # CarlEgid.md without a word on conventions: notes first, then the digest, then the instruction-check line
    (root / "CarlEgid.md").write_text("# Demo\nRun `make test` before answering. See `docs/missing.md`.\n", encoding="utf-8")
    section, files = project_notes_with_files(root)
    assert files == ["CarlEgid.md"]
    assert section.index("### Project notes (CarlEgid.md)") < section.index(cd.DIGEST_TITLE) < section.index("[Instruction check]")


def test_documented_conventions_leave_the_notes_as_before(tmp_path, isolated_settings):
    cd.clear_cache()
    root = python_repo(tmp_path / "py")
    (root / "CarlEgid.md").write_text("# Demo\n\n## Conventions\n- snake_case, 4 spaces, double quotes\n", encoding="utf-8")
    on = project_notes_with_files(root)
    assert cd.DIGEST_TITLE not in on[0] and on == digest_off(isolated_settings, root)
    # A knowledge file with a confirmed Conventions section documents them too
    (root / "CarlEgid.md").write_text("# Demo\nRun `make test`.\n", encoding="utf-8")
    assert cd.DIGEST_TITLE in project_notes_section(root)
    (root / ".carlegid").mkdir()
    (root / ".carlegid" / "knowledge.md").write_text(KNOWLEDGE, encoding="utf-8")
    on = project_notes_with_files(root)
    assert "#### Conventions" in on[0] and cd.DIGEST_TITLE not in on[0] and on == digest_off(isolated_settings, root)
    # ...but an empty one ("- (none yet)") does not
    (root / ".carlegid" / "knowledge.md").write_text(KNOWLEDGE.replace("- snake_case functions, 4 spaces", "- (none yet)"),
                                                     encoding="utf-8")
    assert cd.DIGEST_TITLE in project_notes_section(root)


def test_setting_off_gives_the_bytes_of_before(tmp_path, isolated_settings):
    cd.clear_cache()
    root = python_repo(tmp_path / "py")
    (root / "AGENTS.md").write_text("Agents rules that are long enough to be kept as an extra source.\n", encoding="utf-8")
    on, on_files = project_notes_with_files(root)
    off, off_files = digest_off(isolated_settings, root)
    assert cd.DIGEST_TITLE in on and cd.DIGEST_TITLE not in off
    assert off == without_digest(on) and on_files == off_files == ["AGENTS.md"]
    # Nothing detectable (no source files): identical on and off, no block
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "notes.txt").write_text("hello\n", encoding="utf-8")
    on_bare = project_notes_with_files(bare)
    assert cd.DIGEST_TITLE not in on_bare[0] and on_bare == digest_off(isolated_settings, bare)


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def digest_block(system: str) -> str:
    start = system.index(cd.DIGEST_TITLE)
    end = system.find("\n\n", start)
    return system[start:end if end >= 0 else None]


def test_coding_conversation_coding_turns_carry_the_same_block(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import FIXED, call

    cd.clear_cache()
    project, runner, fake, selected = setup(services, tmp_path)
    conversation = chat(services, project)
    first = turn(runner, fake, conversation, CODE_MESSAGE, [call("read_file", path="calc.py"), ANSWER])
    systems = [system_of(r) for r in first if system_of(r)]
    assert len(systems) >= 2 and len(set(systems)) == 1 and cd.DIGEST_TITLE in systems[0]
    block = digest_block(systems[0])
    assert "- Python indentation: 4 spaces" in block and "- Tests: pytest functions in tests/ (test_*.py)" in block
    assert systems[0].index("[project profile, detected]") < systems[0].index(cd.DIGEST_TITLE)
    stamp_before = cd._cache[str(project)][0]
    # A conversation turn: no project notes, no digest
    second = turn(runner, fake, conversation, HARDWARE, [{"message": {"content": "Three laser printers."}, "done": True}])
    assert [kwargs.get("coding") for kwargs in selected] == [True, False]
    assert all(cd.DIGEST_TITLE not in str(m.get("content")) for request in second for m in request)
    # The user edits a sampled file between the turns: the stamp moves, the block keeps its bytes
    (project / "calc.py").write_text(FIXED, encoding="utf-8")
    third = turn(runner, fake, conversation, BACK_TO_CODE, [call("read_file", path="calc.py"), ANSWER])
    systems = [system_of(r) for r in third if system_of(r)]
    assert len(set(systems)) == 1 and digest_block(systems[0]) == block
    assert cd._cache[str(project)][0] != stamp_before


def test_setting_off_no_block_in_any_request(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    cd.clear_cache()
    project, runner, fake, _ = setup(services, tmp_path)
    services.settings.agent.conventions_digest = False
    conversation = chat(services, project)
    requests = turn(runner, fake, conversation, CODE_MESSAGE, [call("read_file", path="calc.py"), ANSWER])
    everything = "\n".join(str(m.get("content")) for request in requests for m in request)
    assert "Detected conventions" not in everything and "[project profile, detected]" in everything
    assert str(project) not in cd._cache
