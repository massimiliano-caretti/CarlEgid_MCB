"""
"@path" imports in instruction files and the owner's instruction file on disk (engine/coding/knowledge/imports.py,
engine/memory/user_instructions.py):

  - CarlEgid.md / AGENTS.md / CLAUDE.md (root and subfolders) import the files their "@path" lines name: nested,
    depth-limited, cycle-safe, capped; tokens inside code, e-mail addresses and "@scope/package" are left alone;
  - FENCED: no import outside the project (relative, absolute, "~/", or through a symbolic link), no hidden file, no
    name of a secret, nothing inside CarlEgid's data folder; the lint reports the refused and the missing ones;
  - without "@path" (or with the setting off) the project notes are byte-identical; without the file on disk the
    permanent instructions are too;
  - the file on disk reaches the owner's chats only (never a network user's), its imports stay inside its folder;
  - MULTI-TURN through the real ChatRunner: the imported file and the file on disk are in the stable prompt of both
    turns, byte-identical between the requests.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from engine.coding.knowledge import imports as im
from engine.coding.knowledge import instruction_lint as il


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    write(root / "src" / "app.py", "print('hi')\n")
    write(root / "docs" / "style.md", "Use snake_case. More: @deep/one.md")
    write(root / "docs" / "deep" / "one.md", "ONE @two.md")
    write(root / "docs" / "deep" / "two.md", "TWO @three.md")
    write(root / "docs" / "deep" / "three.md", "THREE @four.md")
    write(root / "docs" / "deep" / "four.md", "FOUR (too deep)")
    return root


def test_find_imports_only_outside_code_and_only_document_paths():
    text = ("See @docs/style.md and @README.md.\nMail me at a@b.org, ping @alice, use @types/node.\n"
            "`@docs/inline.md` is code\n```\n@docs/fenced.md\n```\n(@./local.txt)")
    tokens = [token for _, token in im.find_imports(text)]
    assert tokens == ["docs/style.md", "README.md", "types/node", "./local.txt"]


def test_imports_are_nested_depth_limited_and_cycle_safe(project):
    write(project / "docs" / "loop_a.md", "A @loop_b.md")
    write(project / "docs" / "loop_b.md", "B @loop_a.md @style.md")
    notes = write(project / "CarlEgid.md", "Notes. @docs/style.md @docs/loop_a.md @docs/style.md")
    text = notes.read_text(encoding="utf-8")
    expanded = im.expand_imports(text, notes, project)
    assert expanded.startswith(text.rstrip())
    labels = [line.removeprefix("#### Imported from ") for line in expanded.splitlines() if line.startswith("#### Imported")]
    assert labels == ["docs/style.md", "docs/deep/one.md", "docs/deep/two.md", "docs/loop_a.md", "docs/loop_b.md"]
    assert "THREE" not in expanded                                   # depth 3: style -> one -> two
    assert expanded.count("Use snake_case") == 1                     # each file once, cycles stop


def test_imports_are_capped(project):
    write(project / "docs" / "big.md", "x" * 5000)
    notes = write(project / "CarlEgid.md", "@docs/big.md")
    expanded = im.expand_imports(notes.read_text(), notes, project)
    assert "[... cut]" in expanded and len(expanded) < im.PER_IMPORT_CHARS + 200


def test_imports_never_leave_the_project_or_read_secrets(project, tmp_path, monkeypatch):
    outside = write(tmp_path / "outside" / "private.md", "OUTSIDE SECRET")
    write(project / ".env.md", "API_KEY=1")
    write(project / ".git" / "notes.md", "GIT")
    write(project / "docs" / "credentials.md", "CREDS")
    write(project / "docs" / "id_rsa.txt", "KEY")
    data_dir = project / "data"
    write(data_dir / "chats.md", "OTHER USERS")
    os.symlink(outside, project / "docs" / "link.md")
    home = tmp_path / "home"
    write(home / "notes.md", "HOME")
    monkeypatch.setenv("HOME", str(home))
    notes = write(project / "CarlEgid.md", "\n".join([
        "@../outside/private.md", f"@{outside}", "@~/notes.md", "@docs/link.md", "@.env.md", "@.git/notes.md",
        "@docs/credentials.md", "@docs/id_rsa.txt", "@data/chats.md", "@docs/missing.md"]))
    text = notes.read_text()
    assert im.expand_imports(text, notes, project, data_dir=data_dir.resolve()) == text      # nothing read
    walk = im.walk_imports(text, notes, project, data_dir=data_dir.resolve())
    kinds = {issue.token: issue.kind for issue in walk.issues}
    assert kinds == {"../outside/private.md": im.OUTSIDE, str(outside): im.OUTSIDE, "~/notes.md": im.OUTSIDE,
                     "docs/link.md": im.OUTSIDE, ".env.md": im.SECRET, ".git/notes.md": im.SECRET,
                     "docs/credentials.md": im.SECRET, "docs/id_rsa.txt": im.SECRET, "data/chats.md": im.PROTECTED,
                     "docs/missing.md": im.MISSING}
    # An imported file cannot escape either: its own imports are fenced the same way
    write(project / "docs" / "hop.md", "@../../outside/private.md")
    hop = write(project / "AGENTS.md", "@docs/hop.md")
    assert "OUTSIDE SECRET" not in im.expand_imports(hop.read_text(), hop, project)


def test_lint_reports_missing_and_refused_imports_but_not_prose(project, tmp_path):
    write(tmp_path / "outside.md", "x")
    write(project / "CarlEgid.md", "Style: @docs/style.md\nOld: @docs/gone.md\nLeak: @../outside.md\n"
                                   "Packages: @angular/core, @alice\n")
    findings = il.lint_project(project)
    found = {(f.kind, f.subject, f.detail) for f in findings}
    assert (il.MISSING_PATH, "docs/gone.md", "import") in found
    assert (il.BLOCKED_IMPORT, "../outside.md", im.REASONS[im.OUTSIDE]) in found
    assert all(f.subject not in ("docs/style.md", "angular/core", "alice") for f in findings)
    assert "import @../outside.md not read" in il.prompt_line(findings)


def test_project_notes_include_imports_and_are_byte_identical_without(project, isolated_settings):
    from engine.coding.workspace.project import project_notes_section

    isolated_settings.agent.instruction_lint = False
    write(project / "CarlEgid.md", "Notes without imports. Mail a@b.org.\n")
    write(project / "CLAUDE.md", "Claude notes, see @docs/style.md")
    isolated_settings.agent.instruction_imports = False
    off = project_notes_section(project)
    isolated_settings.agent.instruction_imports = True
    write(project / "CLAUDE.md", "Claude notes, see docs/style.md")
    plain_on = project_notes_section(project)
    isolated_settings.agent.instruction_imports = False
    assert plain_on == project_notes_section(project)                 # no "@path": byte-identical, on or off
    assert "Use snake_case" not in off
    isolated_settings.agent.instruction_imports = True
    write(project / "CarlEgid.md", "Notes. Style: @docs/style.md\n")
    write(project / "CLAUDE.md", "Claude notes, see @docs/deep/four.md")
    on = project_notes_section(project)
    assert "#### Imported from docs/style.md\nUse snake_case" in on    # the primary notes
    assert "FOUR (too deep)" in on                                    # the root extra sources (AGENTS/CLAUDE.md)


def test_folder_instructions_follow_imports_only_when_on(project):
    from engine.coding.turn.project_knowledge import folder_instructions_note

    write(project / "src" / "AGENTS.md", "Folder rules: @../docs/style.md")
    _, without = folder_instructions_note(project, project / "src" / "app.py")
    _, with_imports = folder_instructions_note(project, project / "src" / "app.py", imports=True)
    assert "Use snake_case" not in without and "Use snake_case" in with_imports


# --------------------------------------------------------------------------- #
# The owner's instruction file on disk
# --------------------------------------------------------------------------- #

def test_home_file_text_imports_inside_its_folder_only(tmp_path):
    from engine.memory.user_instructions import home_instructions_text, with_home_instructions

    folder = tmp_path / ".carlegid"
    write(folder / "style.md", "Short answers.")
    write(tmp_path / "elsewhere.md", "ELSEWHERE")
    home = write(folder / "CarlEgid.md", "Always British spelling. @style.md @../elsewhere.md")
    assert home_instructions_text("") == "" and home_instructions_text(str(folder / "none.md")) == ""
    write(folder / "token.md", "x")
    assert home_instructions_text(str(folder / "token.md")) == ""     # a secret's name is never read
    text = home_instructions_text(str(home))
    assert "Short answers." in text and "ELSEWHERE" not in text
    assert home_instructions_text(str(home), imports=False) == home.read_text().strip()
    assert with_home_instructions("Mine.", "", "x") == "Mine."        # no file: the instructions unchanged
    assert with_home_instructions("Mine.", text, "~/.carlegid/CarlEgid.md").startswith(
        "Mine.\n\n### From ~/.carlegid/CarlEgid.md (instruction file on disk)\n")


def test_home_file_reaches_the_owner_only(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner

    runner = ChatRunner(services)
    before_owner = runner._instructions_for(None, restricted=False)
    services.settings.memory.user_instructions_file = str(tmp_path / "missing.md")
    assert runner._instructions_for(None, restricted=False) == before_owner         # missing file: unchanged
    write(tmp_path / "CarlEgid.md", "HOME RULE")
    services.settings.memory.user_instructions_file = str(tmp_path / "CarlEgid.md")
    assert "HOME RULE" in runner._instructions_for(None, restricted=False)
    assert "HOME RULE" not in runner._instructions_for(None, restricted=True)        # a network user
    assert "HOME RULE" not in runner._instructions_for(None)                         # default: restricted
    member = services.users.register("member", "a-long-password-1")                   # an account that is not admin
    assert "HOME RULE" not in runner._instructions_for(member["id"], restricted=False)


def test_two_turns_the_imports_and_home_file_are_in_the_stable_prompt(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, runner_with_small_model

    root = tmp_path / "proj"
    write(root / "src" / "app.py", "print(1)\n")
    write(root / "docs" / "style.md", "IMPORTED STYLE RULE")
    write(root / "CarlEgid.md", "Project notes. @docs/style.md\n")
    write(tmp_path / "home" / "CarlEgid.md", "HOME FILE RULE")
    services.settings.memory.user_instructions_file = str(tmp_path / "home" / "CarlEgid.md")
    services.settings.agent.instruction_lint = False
    runner, fake, _ = runner_with_small_model(services, root, enabled=False)

    def system_of(messages):
        return "\n".join(str(m.get("content")) for m in messages if m.get("role") == "system")

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(root))
        for text in ("Which style?", "And again?"):
            fake.scripts = [{"message": {"content": "As the notes say."}, "done": True}]
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=text,
                                                           model=MODEL, language="en")))
        return list(fake.calls)

    calls = asyncio.run(scenario())
    systems = [system_of(call) for call in calls if call and call[0].get("role") == "system"]
    assert len(systems) >= 2
    for text in systems:
        assert "#### Imported from docs/style.md\nIMPORTED STYLE RULE" in text
        assert "(instruction file on disk)\nHOME FILE RULE" in text
