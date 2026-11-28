"""
Claude Code's user-level instructions (~/.claude/CLAUDE.md, memory.claude_instructions_file) read next to
~/.carlegid/CarlEgid.md (engine/memory/user_instructions.py home_instruction_settings, engine/agents/chat/
turn_context.py): after it, with its @imports fenced inside ~/.claude, in the owner's chats only, and not at all with
agent.read_claude_home off. Every path lives in the test's fake home.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from engine.memory.user_instructions import home_instruction_settings


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_the_order_the_switch_and_no_repeats():
    settings = SimpleNamespace(memory=SimpleNamespace(user_instructions_file="~/.carlegid/CarlEgid.md",
                                                      claude_instructions_file="~/.claude/CLAUDE.md"),
                               agent=SimpleNamespace(read_claude_home=True))
    assert home_instruction_settings(settings) == ["~/.carlegid/CarlEgid.md", "~/.claude/CLAUDE.md"]
    settings.agent.read_claude_home = False
    assert home_instruction_settings(settings) == ["~/.carlegid/CarlEgid.md"]
    settings.agent.read_claude_home = True
    settings.memory.claude_instructions_file = "~/.carlegid/CarlEgid.md"
    assert home_instruction_settings(settings) == ["~/.carlegid/CarlEgid.md"]
    settings.memory.user_instructions_file = ""
    assert home_instruction_settings(settings) == ["~/.carlegid/CarlEgid.md"]


def test_the_claude_file_reaches_the_owner_after_carlegid_md_with_its_imports(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner

    home = tmp_path / "home"
    write(home / ".carlegid" / "CarlEgid.md", "CarlEgid HOME RULE")
    write(home / ".claude" / "style.md", "CLAUDE IMPORTED STYLE")
    write(tmp_path / "outside.md", "OUTSIDE")
    write(home / ".claude" / "CLAUDE.md", "CLAUDE HOME RULE @style.md @../../outside.md")
    services.settings.memory.user_instructions_file = str(home / ".carlegid" / "CarlEgid.md")
    services.settings.memory.claude_instructions_file = str(home / ".claude" / "CLAUDE.md")
    runner = ChatRunner(services)
    owner = runner._instructions_for(None, restricted=False)
    assert owner.index("CarlEgid HOME RULE") < owner.index("CLAUDE HOME RULE") < owner.index("CLAUDE IMPORTED STYLE")
    assert "OUTSIDE" not in owner
    assert f"### From {home / '.claude' / 'CLAUDE.md'} (instruction file on disk)" in owner
    assert "CLAUDE HOME RULE" not in runner._instructions_for(None, restricted=True)      # a network user
    member = services.users.register("member", "a-long-password-1")
    assert "CLAUDE HOME RULE" not in runner._instructions_for(member["id"], restricted=False)
    services.settings.agent.read_claude_home = False
    off = runner._instructions_for(None, restricted=False)
    assert "CLAUDE HOME RULE" not in off and "CarlEgid HOME RULE" in off


def test_the_isolated_settings_point_the_claude_file_into_the_fake_home(isolated_settings, tmp_path):
    assert Path(isolated_settings.memory.claude_instructions_file) == tmp_path / "home" / ".claude" / "CLAUDE.md"
    assert isolated_settings.agent.read_claude_home is True and isolated_settings.agent.project_mcp is True
