"""
Lint of the project's instruction files (To-do list 3, K1: engine/coding/knowledge/instruction_lint.py):

  - paths, npm scripts, make targets and script files the instructions mention are checked against the project;
    placeholders, URLs, plain words and example code are not (no false alarms on ordinary prose);
  - a subfolder's instructions resolve paths from their own folder too; ignored folders (.venv, node_modules) are
    not searched; a file longer than what the model is shown is reported as cut;
  - the project notes get one line only when something is found, and none when the check is off (byte-identical);
  - the project panel reads it from GET /api/projects/instructions-lint;
  - MULTI-TURN through the real ChatRunner: the line reaches the model in both turns, and disappears once the
    missing file exists.
"""

from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient

from engine.coding.knowledge import instruction_lint as il

LOCAL = ("127.0.0.1", 50000)

NOTES = """# Project notes

Run the tests with `npm test` and lint with:

```bash
npm run lint
make build
python scripts/release.py --dry-run
npm install
```

The entry point is `src/app.py`; the old launcher `scripts/old_start.sh` was removed in 2025.
See [the guide](docs/guide.md) and [the site](https://example.org/docs).
Placeholders are fine: `<module>.py`, `$HOME/.config/x`, `src/*.py`, `~/notes.txt`, `--verbose`, `pytest -q`.
Words in code are not paths: `True`, `asyncio`, `v1.2.3`.
"""


def make_project(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (root / "package.json").write_text(json.dumps({"scripts": {"test": "node --test"}}), encoding="utf-8")
    (root / "Makefile").write_text("test:\n\tpytest\nclean :\n\trm -rf build\nVAR := 1\n", encoding="utf-8")
    (root / "CarlEgid.md").write_text(NOTES, encoding="utf-8")
    sub = root / "services" / "api"
    sub.mkdir(parents=True)
    (sub / "handlers.py").write_text("", encoding="utf-8")
    (sub / "AGENTS.md").write_text("Handlers live in `handlers.py` and `routes.py`.\n", encoding="utf-8")
    hidden = root / ".venv" / "lib"
    hidden.mkdir(parents=True)
    (hidden / "AGENTS.md").write_text("`nowhere/at/all.py`", encoding="utf-8")
    return root


def test_findings_name_what_is_missing_and_nothing_else(tmp_path):
    root = make_project(tmp_path)
    findings = il.lint_project(root)
    found = {(f.kind, f.subject, f.file) for f in findings}
    assert found == {
        (il.MISSING_SCRIPT, "lint", "CarlEgid.md"),
        (il.MISSING_TARGET, "build", "CarlEgid.md"),
        (il.MISSING_PATH, "scripts/release.py", "CarlEgid.md"),
        (il.MISSING_PATH, "scripts/old_start.sh", "CarlEgid.md"),
        (il.MISSING_PATH, "docs/guide.md", "CarlEgid.md"),
        (il.MISSING_PATH, "routes.py", "services/api/AGENTS.md"),      # handlers.py exists next to the file
    }, found
    line_of = {f.subject: f.line for f in findings}
    assert line_of["scripts/old_start.sh"] == NOTES[:NOTES.index("scripts/old_start.sh")].count("\n") + 1
    assert [p.relative_to(root).as_posix() for p in il.instruction_files(root)] == ["CarlEgid.md", "services/api/AGENTS.md"]


def test_a_file_longer_than_its_cap_is_reported_cut(tmp_path):
    from engine.coding.workspace.project import MAX_NOTES_CHARS

    root = tmp_path / "p"
    root.mkdir()
    (root / "CLAUDE.md").write_text("x" * (MAX_NOTES_CHARS + 50), encoding="utf-8")
    [finding] = il.lint_project(root)
    assert finding.kind == il.TRUNCATED and finding.subject == "CLAUDE.md" and str(MAX_NOTES_CHARS) in finding.detail
    (root / "CLAUDE.md").write_text("short", encoding="utf-8")
    assert il.lint_project(root) == []


def test_project_notes_get_one_line_only_with_findings_and_never_when_off(tmp_path, isolated_settings):
    from engine.coding.workspace.project import project_notes_section

    root = make_project(tmp_path)
    il._CACHE.clear()
    with_findings = project_notes_section(root)
    assert with_findings.count("[Instruction check]") == 1
    line = with_findings[with_findings.index("[Instruction check]"):]
    assert "scripts/old_start.sh" in line and "and 2 more" in line and "\n" not in line   # one line, at the end
    isolated_settings.agent.instruction_lint = False
    off = project_notes_section(root)
    assert with_findings == off + "\n\n" + line                                # the notes unchanged, plus the line
    isolated_settings.agent.instruction_lint = True
    (root / "CarlEgid.md").write_text("Run `src/app.py`.\n", encoding="utf-8")
    (root / "services" / "api" / "AGENTS.md").unlink()
    clean = project_notes_section(root)
    isolated_settings.agent.instruction_lint = False
    assert "[Instruction check]" not in clean and clean == project_notes_section(root)


def test_the_panel_route_lists_files_and_findings(isolated_settings, tmp_path):
    from engine.main import create_app

    root = make_project(tmp_path)
    application = create_app()
    with TestClient(application, client=LOCAL) as api:
        services = application.state.services
        chat = services.conversations.create_conversation()
        assert api.get(f"/api/projects/instructions-lint?conversation_id={chat['id']}").status_code == 404   # no project
        services.conversations.update_conversation(chat["id"], code_folder=str(root))
        data = api.get(f"/api/projects/instructions-lint?conversation_id={chat['id']}").json()
        assert data["files"] == ["CarlEgid.md", "services/api/AGENTS.md"] and data["enabled"] is True
        assert {f["subject"] for f in data["findings"]} >= {"lint", "build", "routes.py"}
        assert all({"kind", "file", "line", "subject", "detail"} <= set(f) for f in data["findings"])


def test_two_turns_the_model_is_warned_until_the_file_exists(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, runner_with_small_model

    root = make_project(tmp_path)
    il._CACHE.clear()
    runner, fake, _ = runner_with_small_model(services, root, enabled=False)

    def system_of(messages):
        return "\n".join(str(m.get("content")) for m in messages if m.get("role") == "system")

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(root))
        for text in ("Where is the launcher?", "And the guide?"):
            fake.scripts = [{"message": {"content": "It is described in the notes."}, "done": True}]
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=text,
                                                           model=MODEL, language="en")))
        first_two = list(fake.calls)
        (root / "scripts").mkdir()
        for name in ("old_start.sh", "release.py"):
            (root / "scripts" / name).write_text("", encoding="utf-8")
        (root / "docs").mkdir()
        (root / "docs" / "guide.md").write_text("", encoding="utf-8")
        (root / "services" / "api" / "routes.py").write_text("", encoding="utf-8")
        package = json.loads((root / "package.json").read_text(encoding="utf-8"))
        package["scripts"]["lint"] = "eslint ."
        (root / "package.json").write_text(json.dumps(package), encoding="utf-8")
        (root / "Makefile").write_text("test:\n\tpytest\nbuild:\n\tpython -m build\n", encoding="utf-8")
        fake.scripts = [{"message": {"content": "All there now."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Check again",
                                                       model=MODEL, language="en")))
        return first_two, fake.calls[len(first_two):]

    first_two, third = asyncio.run(scenario())
    warned = [system_of(call) for call in first_two if call and call[0].get("role") == "system"]
    assert warned and all("[Instruction check]" in text and "scripts/old_start.sh" in text for text in warned)
    assert third and all("[Instruction check]" not in system_of(call) for call in third)
