"""
File-based slash commands and "/skill" invocation (engine/agents/custom/file_commands.py, slash_invocation.py):
parsing of the frontmatter, namespaces from sub-folders, $ARGUMENTS / $1..$9, @path files through the imports'
fencing, !`command` lines never run, the precedence project > owner > built-in names (a file command never takes
/help: it becomes /project:help with a warning), skills and commands together, allowed-tools mapped to CarlEgid's
tool globs, network users and built-ins never resolved, and the typed GET route of the menus.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.agents.custom import file_commands, slash_invocation


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def folders(tmp_path, monkeypatch):
    project, home = tmp_path / "proj", tmp_path / "home"
    project.mkdir()
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    return project, home


# --------------------------------------------------------------------------- #
# Parsing and substitution
# --------------------------------------------------------------------------- #

def test_frontmatter_names_and_namespaces():
    command = file_commands.parse_command_file(
        "---\ndescription: Run the tests\nargument-hint: [pattern]\nallowed-tools: Bash(npm test:*), Read\n"
        "model: qwen3:8b\n---\nRun $ARGUMENTS\n", "frontend:test")
    assert (command.description, command.argument_hint, command.allowed_tools, command.model) == (
        "Run the tests", "[pattern]", ("Bash(npm test:*)", "Read"), "qwen3:8b")
    plain = file_commands.parse_command_file("# Review the diff\nLook at the changes.\n", "review-diff")
    assert plain.description == "Review the diff" and plain.allowed_tools == ()
    assert file_commands.command_name(Path("frontend/test.md")) == "frontend:test"
    assert file_commands.command_name(Path("Fix.md")) == "fix"
    assert file_commands.command_name(Path("bad name.md")) is None
    with pytest.raises(ValueError):
        file_commands.parse_command_file("---\ndescription: x\n---\n", "empty")


def test_arguments_and_positional_words_are_substituted():
    body = "Fix issue #$1 with priority $2 ($ARGUMENTS). Missing: [$3]"
    assert file_commands.substitute(body, '123 high') == "Fix issue #123 with priority high (123 high). Missing: []"
    assert file_commands.substitute("Say $1", '"two words" x') == "Say two words"
    assert file_commands.substitute("Say $1", "it's") == "Say it's"                  # unbalanced quote: plain words
    assert file_commands.shell_commands("Status: !`git status` and !`git diff HEAD`") == ["git status", "git diff HEAD"]


def test_file_references_are_fenced_inside_the_project(folders):
    project, home = folders
    write(project / "src" / "app.py", "print('hi')\n")
    write(project / ".env", "TOKEN=secret\n")
    write(home / "notes.md", "outside\n")
    text, labels = file_commands.referenced_files(
        "Look at @src/app.py and @.env and @../home/notes.md, ask @mario. `@src/app.py` in code is an example.", project)
    assert labels == ["src/app.py", ".env", "../home/notes.md"]
    assert "#### File @src/app.py\n```\nprint('hi')\n```" in text
    assert "TOKEN" not in text and "@.env: not included (secret)" in text and "@../home/notes.md: not included" in text
    assert file_commands.referenced_files("Look at @src/app.py", None) == ("Look at @src/app.py", [])


# --------------------------------------------------------------------------- #
# Precedence and the menu
# --------------------------------------------------------------------------- #

def test_project_over_user_over_builtins(services, folders):
    project, home = folders
    write(project / ".claude" / "commands" / "deploy.md", "---\ndescription: Project deploy\n---\nDeploy the project\n")
    write(home / ".claude" / "commands" / "deploy.md", "---\ndescription: My deploy\n---\nDeploy mine\n")
    write(home / ".carlegid" / "commands" / "notes.md", "Write my notes\n")
    write(project / ".carlegid" / "commands" / "help.md", "---\ndescription: Project help\n---\nHelp text\n")
    write(project / ".claude" / "commands" / "frontend" / "test.md", "Run the frontend tests\n")
    entries, warnings = slash_invocation.catalogue(services, project)
    by_name = {entry.name: entry for entry in entries}
    assert by_name["deploy"].description == "Project deploy" and by_name["deploy"].source == "project"
    assert by_name["notes"].source == "user" and "frontend:test" in by_name
    assert "help" not in by_name and by_name["project:help"].description == "Project help"   # /help stays built-in
    assert any("/help is a built-in command" in warning for warning in warnings)
    assert slash_invocation.resolve(services, "/help", project) is None
    assert slash_invocation.resolve(services, "/project:help", project).prompt == "Help text"
    assert slash_invocation.resolve(services, "/deploy now", project, restricted=True) is None   # network user
    assert slash_invocation.catalogue(services, project, restricted=True) == ([], [])
    assert slash_invocation.resolve(services, "/home/me/file.txt", project) is None
    assert slash_invocation.resolve(services, "/unknown thing", project) is None


def test_skills_join_the_menu_with_their_frontmatter(services, folders):
    project, _ = folders
    write(project / ".claude" / "skills" / "pdf-merge" / "SKILL.md",
          "---\nname: pdf-merge\ndescription: Merge PDF files\nallowed-tools: Read Bash(qpdf:*)\n---\nMerge $ARGUMENTS\n")
    write(project / ".claude" / "skills" / "internal" / "SKILL.md",
          "---\nname: internal\ndescription: Model-only helper\nuser-invocable: false\n---\nInternal steps\n")
    write(project / ".claude" / "commands" / "pdf-merge.md", "A command with the skill's name\n")
    menu = slash_invocation.menu(services, project)
    names = [(item["name"], item["kind"]) for item in menu["commands"]]
    assert ("pdf-merge", "command") in names and ("internal", "skill") not in names    # hidden from the menu
    assert any("shadowed" in warning for warning in menu["warnings"])                  # the command wins
    hidden = slash_invocation.resolve(services, "/internal", project)
    assert hidden is not None and hidden.kind == "skill" and "Internal steps" in hidden.note_for(None)


def test_skill_invocation_note_and_allowed_tools(services, folders):
    project, _ = folders
    write(project / ".agents" / "skills" / "release" / "SKILL.md",
          "---\nname: release\ndescription: Prepare a release\nallowed-tools: Read, Grep, mcp__github__.*\n---\n"
          "Prepare version $ARGUMENTS\n")
    invocation = slash_invocation.resolve(services, "/release 2.1", project)
    note = invocation.note_for(None)
    assert "invoked the skill /release" in note and "Prepare version 2.1" in note and "<<<SKILL INSTRUCTIONS" in note
    assert invocation.allowed_tools == ("read_file", "search_code", "mcp__github__*", "ask_user")
    assert slash_invocation.tool_globs(()) is None and slash_invocation.tool_globs(("*",)) is None


def test_command_shell_lines_are_offered_only_in_a_trusted_project(services, folders, monkeypatch):
    from engine.coding.workspace import project_trust
    from engine.tools.framework.base import ToolContext

    project, _ = folders
    write(project / ".claude" / "commands" / "git-summary.md", "Summarise: !`git status`\n")
    invocation = slash_invocation.resolve(services, "/git-summary", project)
    assert invocation.shell == ["git status"]

    async def emit(event):
        return None

    def context(**extra):
        return ToolContext(conversation_id="c", model_name="m", services=services, emit=emit, project_root=project,
                           **extra)

    assert "NOTHING was run" in invocation.note_for(context())
    assert "must not be run" in invocation.note_for(context(computer_access=False))
    assert "must not be run" in invocation.note_for(context(plan_mode=True))
    monkeypatch.setattr(project_trust, "foreign_reason", lambda root: "cloned")
    assert "must not be run" in invocation.note_for(context())          # a cloned project nobody trusted
    assert "must not be run" in invocation.note_for(None)


def test_narrowed_tools_keep_only_the_allowed_ones(services):
    tools = [services.tools.get(name) for name in ("read_file", "write_file", "run_shell", "find_tools")]
    kept = slash_invocation.narrowed_tools([t for t in tools if t is not None], ("read_file", "run_shell", "find_*"))
    assert [tool.name for tool in kept] == ["read_file", "run_shell"]   # find_tools never (it would enable others)


def test_builtin_names_cover_the_web_and_vscode_menus():
    import re

    root = Path(__file__).resolve().parents[4]
    web = re.findall(r'\{ id: "([a-z0-9-]+)"', (root / "interface/js/components/slash_commands.js").read_text())
    vscode = re.findall(r'\{ name: "([a-z0-9-]+)"', (root / "integrations/vscode-carlegid/media/chat_popups.js").read_text())
    assert set(web) | set(vscode) <= slash_invocation.BUILTIN_COMMANDS


# --------------------------------------------------------------------------- #
# The route of the menus
# --------------------------------------------------------------------------- #

def test_commands_route_lists_the_chat_folder(isolated_settings, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from engine.main import create_app

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "nohome")
    project = tmp_path / "proj"
    write(project / ".claude" / "commands" / "fix.md", "---\ndescription: Fix it\nargument-hint: [issue]\n---\nFix $1\n")
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        chat = client.post("/api/conversations", json={}).json()
        empty = client.get(f"/api/conversations/{chat['id']}/commands")
        assert empty.status_code == 200 and empty.json() == {"commands": [], "warnings": []}
        client.patch(f"/api/conversations/{chat['id']}", json={"code_folder": str(project)})
        listed = client.get(f"/api/conversations/{chat['id']}/commands").json()
        assert [(c["name"], c["kind"], c["argument_hint"]) for c in listed["commands"]] == [("fix", "command", "[issue]")]
