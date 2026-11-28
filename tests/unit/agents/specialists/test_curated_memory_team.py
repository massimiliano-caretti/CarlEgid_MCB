"""
Curated engineering memory and minimal team mode:

  - explicit durable instructions saved automatically vs implicit corrections turned into PROPOSALS (confirm / dismiss /
    expiry, origin of the learned rules)
  - engineering knowledge base (.carlegid/knowledge.md): generation shown as a diff, written only on confirmation;
    conventions / commands / critical modules extracted from synthetic repositories; decisions and incidents
  - per-folder instructions (nearest first, caps, AGENTS.md / CLAUDE.md lower priority) and their turn note
  - knowledge-cutoff note trigger conditions
  - team mode: sequential roles on a tiny project (merge only on passing verification; ownership conflicts refused)
  - multi-turn chats through ChatRunner with a fake model (proposal card -> confirmation -> a new chat sees the rule;
    folder instructions arriving as a turn note; team / knowledge cards in the history)
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
import zlib
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.memory import correction_learner as cl
from engine.memory import proposals as pr

MODEL = "m-test"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def fake_vector(text: str) -> list[float]:
    vector = [0.0] * 128
    for word in re.findall(r"\w+", text.lower()):
        vector[zlib.crc32(word.encode()) % 128] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def offline_embeddings(services):
    async def embed(model, texts):
        return [fake_vector(t) for t in texts]

    services.ollama.embed = embed


def feedback(services, user_id=None):
    return [m for m in services.long_term_memory.list_all(user_id) if m["type"] == "feedback"]


def new_chat(services, user="Refactor the loader", answer="Done."):
    conversation = services.conversations.create_conversation(user_id=None)
    services.conversations.add_message(conversation["id"], "user", user)
    services.conversations.add_message(conversation["id"], "assistant", answer)
    return conversation["id"]


def close_jobs(jobs):
    for job in jobs:
        job.close()


def job_of(coroutine):
    return coroutine.cr_frame.f_locals["job"]


def write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# Explicit vs implicit corrections
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, kind, strong", [
    ("From now on, write code comments in English.", "explicit", True),
    ("D'ora in poi usa sempre pathlib.", "explicit", True),
    ("Never use tabs for indentation.", "explicit", True),
    ("Remember that I prefer short answers.", "explicit", False),        # durable, worded by the model, saved
    ("No, not like that. Use pathlib instead of os.path.", "implicit", False),
    ("No, non così. Usa pathlib invece di os.path", "implicit", False),
    ("That's wrong, the loader must stay lazy.", "implicit", False),
    ("Don't use regex for this parser.", "implicit", False),
    ("Please undo that change.", "implicit", False),
])
def test_explicit_and_implicit_detection(text, kind, strong):
    signal = cl.detect_correction(text)
    assert signal is not None and (signal.kind, signal.strong) == (kind, strong)


def test_proposal_text_keeps_only_the_rule():
    assert cl.proposal_text("No, not like that. Use pathlib instead of os.path.") == "Use pathlib instead of os.path."
    assert cl.proposal_text("Please undo that change.") == ""
    assert cl.proposal_text("No.") == ""


def test_explicit_saved_at_once_implicit_only_proposed(services):
    offline_embeddings(services)
    learner = cl.CorrectionLearner(services)
    events, jobs = [], []

    async def emit(event):
        events.append(event)

    async def scenario():
        chat = new_chat(services, "From now on, write the docstrings in English.")
        explicit = await learner.after_turn(chat, "From now on, write the docstrings in English.", "OK.", emit, None,
                                            None, None, "", jobs.append)
        chat2 = new_chat(services, "No, not like that. Use pathlib instead of os.path.")
        implicit = await learner.after_turn(chat2, "No, not like that. Use pathlib instead of os.path.", "Fixed.", emit,
                                            None, None, None, "", jobs.append)
        return chat2, explicit, implicit

    chat2, explicit, implicit = asyncio.run(scenario())
    assert explicit and implicit
    rules = feedback(services)
    assert [r["description"] for r in rules] == ["Write the docstrings in English."]       # only the explicit one
    assert cl.rule_origin(rules[0]["content"]) == "explicit"
    (proposal,) = pr.proposal_store(services).list(None)
    assert proposal["kind"] == "rule" and proposal["text"] == "Use pathlib instead of os.path."
    cards = [e.data["file"] for e in events if e.type == "attachment"]
    assert cards and cards[-1]["kind"] == "proposal" and cards[-1]["proposal_id"] == proposal["id"]
    stored = services.conversations.list_messages(chat2)[-1]["attachments"]
    assert any(a.get("kind") == "proposal" for a in stored)                       # the card survives a reload
    assert job_of(jobs[1]).propose and job_of(jobs[1]).proposal_id == proposal["id"]
    close_jobs(jobs)


def test_proposal_model_rewording_withdrawal_and_background_card(services):
    offline_embeddings(services)
    learner = cl.CorrectionLearner(services)
    events, jobs = [], []

    async def emit(event):
        events.append(event)

    async def scenario():
        chat = new_chat(services, "No, not like that. Use pathlib instead of os.path.")
        await learner.after_turn(chat, "No, not like that. Use pathlib instead of os.path.", "Ok", emit, None, None,
                                 None, "", jobs.append)
        job = job_of(jobs[0])
        reworded = learner._apply_proposal(job, {"durable": True, "rule": "Use pathlib.Path for file paths.",
                                                  "why": "asked by the user", "how_to_apply": "always", "scope": "user"})
        # A bare "undo" has no words to propose: the model writes the proposal, shown with the next answer
        chat2 = new_chat(services, "Please undo that change.")
        await learner.after_turn(chat2, "Please undo that change.", "Reverted.", emit, None, None, None, "", jobs.append)
        undo_job = job_of(jobs[1])
        assert undo_job.proposal_id is None
        created = learner._apply_proposal(undo_job, {"durable": True, "rule": "Do not rename public functions."})
        before = len(events)
        await learner.after_turn(chat2, "Thanks.", "You're welcome.", emit, None, None, None, "", jobs.append)
        shown = [e.data["file"] for e in events[before:] if e.type == "attachment"]
        # A one-off request: the model withdraws the shown proposal
        chat3 = new_chat(services, "No, not like that. Put the button on the left side.")
        await learner.after_turn(chat3, "No, not like that. Put the button on the left side.", "Moved.", emit, None,
                                 None, None, "", jobs.append)
        withdrawn = learner._apply_proposal(job_of(jobs[-1]), {"durable": False})
        return reworded, created, shown, withdrawn

    reworded, created, shown, withdrawn = asyncio.run(scenario())
    assert reworded["text"] == "Use pathlib.Path for file paths." and reworded["why"] == "asked by the user"
    assert created["text"] == "Do not rename public functions."
    assert [c["proposal_id"] for c in shown] == [created["id"]]
    assert withdrawn is None
    texts = {p["text"]: p["status"] for p in pr.proposal_store(services).list(None, status=None)}
    assert texts["Put the button on the left side."] == "withdrawn"
    assert feedback(services) == []                                 # nothing became a rule without the user
    close_jobs(jobs)


def test_proposal_confirm_edit_dismiss_and_expiry(services, monkeypatch):
    offline_embeddings(services)
    store = pr.proposal_store(services)
    first = store.create("rule", None, "c1", "Use pathlib for paths.", why="corrected twice", how="", scope="")
    second = store.create("rule", None, "c1", "Prefer small commits.")
    third = store.create("rule", None, "c1", "Never print in library code.", expiry_days=1)
    other_user = store.create("rule", "u2", "c9", "Someone else's rule.")

    learned = asyncio.run(cl.confirm_rule_proposal(services, first["id"], None, "Use pathlib.Path, never os.path"))
    assert learned.memory["description"] == "Use pathlib.Path, never os.path."
    assert cl.rule_origin(learned.memory["content"]) == "confirmed" and "Why: corrected twice" in learned.memory["content"]
    assert store.get(first["id"])["status"] == "confirmed" and store.get(first["id"])["memory_id"] == learned.memory["id"]
    with pytest.raises(cl.ProposalError):
        asyncio.run(cl.confirm_rule_proposal(services, first["id"], None))          # only once
    with pytest.raises(cl.ProposalError):
        asyncio.run(cl.confirm_rule_proposal(services, other_user["id"], None))     # not the owner

    assert cl.dismiss_proposal(services, second["id"], None)["status"] == "dismissed"
    with pytest.raises(cl.ProposalError):
        asyncio.run(cl.confirm_rule_proposal(services, second["id"], None))

    real_time = time.time
    monkeypatch.setattr(pr.time, "time", lambda: real_time() + 2 * 86400)
    assert store.get(third["id"])["status"] == "expired"
    assert [p["id"] for p in store.list(None)] == []
    with pytest.raises(cl.ProposalError):
        asyncio.run(cl.confirm_rule_proposal(services, third["id"], None))
    assert [m["description"] for m in feedback(services)] == ["Use pathlib.Path, never os.path."]


def test_implicit_corrections_off(services):
    services.settings.memory.implicit_corrections = "off"
    learner = cl.CorrectionLearner(services)
    jobs = []

    async def emit(event):
        pass

    chat = new_chat(services, "No, not like that. Use pathlib instead of os.path.")
    assert asyncio.run(learner.after_turn(chat, "No, not like that. Use pathlib instead of os.path.", "Ok", emit, None,
                                          None, None, "", jobs.append))
    assert jobs == [] and pr.proposal_store(services).list(None) == []


# --------------------------------------------------------------------------- #
# Engineering knowledge base
# --------------------------------------------------------------------------- #

PY_MODULE = '''"""Core helpers."""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


class LoaderError(Exception):
    """Raised when a file cannot be loaded."""


class ConfigLoader:
    """Loads the configuration."""

    def load_file(self, path: Path) -> str:
        """Reads the file."""
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("cannot read %s", path)
            raise LoaderError(f"cannot read {path}") from exc


def parse_value(text: str) -> int:
    """Parses one value."""
    name = "value"
    logger.info(f"parsing {name}")
    return int(text.strip())


def join_values(values: list[str]) -> str:
    """Joins the values."""
    return ", ".join(f"{value}" for value in values)
'''


def python_repo(root: Path) -> Path:
    write(root, "pyproject.toml", '[project]\nname = "demo"\n\n[tool.ruff]\nline-length = 110\n\n[tool.pytest.ini_options]\n'
                                  'testpaths = ["tests"]\n')
    write(root, "README.md", "# Demo\n\nA small configuration loader used by the demo services.\n")
    write(root, "demo/__init__.py", '"""Demo package: loaders and parsers."""\n')
    write(root, "demo/core.py", PY_MODULE)
    for name in ("alpha", "beta", "gamma"):
        write(root, f"demo/{name}.py", f'"""{name}."""\n\nfrom demo.core import parse_value\n\n\n'
                                       f'def {name}_value(text: str) -> int:\n    """Value."""\n    return parse_value(text)\n')
    write(root, "tests/test_core.py", "import pytest\n\nfrom demo.core import parse_value\n\n\n@pytest.fixture()\n"
                                      "def text():\n    return ' 3 '\n\n\n@pytest.mark.parametrize('raw', ['1', '2'])\n"
                                      "def test_parse(raw):\n    assert parse_value(raw) == int(raw)\n\n\n"
                                      "def test_fixture(text):\n    assert parse_value(text) == 3\n")
    write(root, "demo/messages.py", '"""Messages."""\n\nimport logging\nfrom pathlib import Path\n\n'
          'logger = logging.getLogger("demo")\nHOME = Path.home()\nDATA = Path("data")\nLOGS = Path("logs")\n\n'
          'GREETINGS = ["hello", "ciao", "hola", "salut", "hallo", "ola", "privet", "nihao"]\n\n\n'
          'def greet(name: str) -> str:\n    """Greets."""\n    logger.info("greeting %s", name)\n'
          '    logger.debug("done")\n    logger.info("ok")\n    return f"hello {name}"\n')
    write(root, "Makefile", "test:\n\tpython -m pytest\n\nlint:\n\truff check .\n")
    return root


def test_conventions_commands_and_critical_modules_on_a_python_repo(tmp_path):
    from engine.coding.turn import project_knowledge as pk

    root = python_repo(tmp_path / "py")
    conventions = "\n".join(pk.extract_conventions(root))
    assert "ruff: line length 110" in conventions
    assert "Python indentation: 4 spaces" in conventions
    assert "Strings: double quotes" in conventions
    assert "snake_case functions" in conventions and "PascalCase classes" in conventions
    assert "Type hints on functions (100%)" in conventions
    assert "Paths: pathlib.Path" in conventions
    assert "custom exception classes" in conventions and "raise ... from" in conventions and "logging module" in conventions
    assert "Tests: pytest functions in tests/ (test_*.py); uses fixtures, parametrize" in conventions
    commands = pk.detect_commands(root)
    assert commands["test"] == "make test" and commands["lint"] == "make lint"
    modules = pk.critical_modules(root)
    assert modules[0].startswith("demo/core.py - imported by")
    architecture = "\n".join(pk.describe_architecture(root, pk.walk_sources(root)))
    assert "Purpose (README): A small configuration loader" in architecture and "demo/ - 6 Python files: Demo package" in architecture


def test_conventions_on_a_javascript_repo(tmp_path):
    from engine.coding.turn import project_knowledge as pk

    root = tmp_path / "js"
    write(root, "package.json", json.dumps({"name": "web", "scripts": {"build": "vite build", "test": "jest", "dev": "vite"},
                                            "devDependencies": {"jest": "29"}, "prettier": {"semi": True, "singleQuote": True}}))
    body = "".join(f"export const value{i} = (input) => {{\n  const text = 'item {i}';\n  return text + input;\n}};\n\n"
                   for i in range(12))
    write(root, "src/values.js", "import { join } from 'node:path';\nimport fs from 'node:fs';\n"
                                 "import { z } from 'zod';\n\n" + body)
    write(root, "src/values.test.js", "import { value1 } from './values.js';\n\ntest('v', () => {\n  expect(value1('a')).toBe('item 1a');\n});\n")
    conventions = "\n".join(pk.extract_conventions(root))
    assert "prettier: semi=True, singleQuote=True" in conventions
    assert "JS/TS indentation: 2 spaces" in conventions and "JS/TS: semicolons" in conventions
    assert "JS/TS strings: single quotes" in conventions and "ES modules" in conventions
    assert "JS/TS tests: jest (*.test.js)" in conventions
    commands = pk.detect_commands(root)
    assert commands["build"] == "npm run build" and commands["test"] == "npm test" and commands["run"] == "npm run dev"


def test_knowledge_generation_is_a_diff_written_only_on_confirm(services, tmp_path):
    from engine.coding.turn import project_knowledge as pk

    root = python_repo(tmp_path / "kb")
    target = root / ".carlegid" / "knowledge.md"
    proposal = asyncio.run(pk.propose_generation(services, root, None, None))
    assert proposal["kind"] == "knowledge" and proposal["target_label"] == ".carlegid/knowledge.md"
    assert "+## Commands" in proposal["diff"] and "+- test: `make test`" in proposal["diff"]
    assert not target.exists()                                            # never written silently
    applied = pk.apply_knowledge_proposal(services, proposal["id"], None)
    assert applied["status"] == "confirmed" and target.is_file()
    text = target.read_text()
    assert all(f"## {name}" in text for name in pk.SECTIONS) and "demo/core.py - imported by" in text
    assert asyncio.run(pk.propose_generation(services, root, None, None)) is None          # nothing new
    # Decisions / incidents: proposals too, appended on confirmation; regeneration keeps them
    entry = asyncio.run(pk.propose_entry(services, root, "Decisions", "2026-10-01: config stays YAML (users edit it).",
                                         None, None))
    assert entry["diff"].count("\n+") >= 1 and "config stays YAML" not in target.read_text()
    assert asyncio.run(pk.propose_entry(services, root, "Decisions", "2026-10-01: config stays YAML (users edit it).",
                                        None, None)) is None                                # already proposed
    pk.apply_knowledge_proposal(services, entry["id"], None, "2026-10-01: config stays YAML (edited by users).")
    assert "- 2026-10-01: config stays YAML (edited by users)." in target.read_text()
    write(root, "demo/delta.py", "from demo.core import parse_value\n")
    refreshed = asyncio.run(pk.propose_generation(services, root, None, None))
    assert refreshed is not None and "+- demo/delta.py" not in refreshed["diff"]
    assert "-- 2026-10-01: config stays YAML" not in refreshed["diff"]           # decisions are kept
    target.write_text(target.read_text() + "\nmanual edit\n")                  # changed after the proposal
    with pytest.raises(pk.KnowledgeError):
        pk.apply_knowledge_proposal(services, refreshed["id"], None)
    assert "config stays YAML (edited by users)" in target.read_text()


def test_knowledge_in_carlegid_md_section_and_in_the_prompt(services, tmp_path, monkeypatch):
    from engine.coding.turn import project_knowledge as pk
    from engine.coding.workspace.project import project_notes_section

    root = python_repo(tmp_path / "gm")
    write(root, "CarlEgid.md", "---\nknowledge: carlegid_md\n---\n# Notes\nRun the tests with make test.\n\n## Hooks\n- none\n")
    proposal = asyncio.run(pk.propose_generation(services, root, None, None))
    assert proposal["target_label"] == "CarlEgid.md"
    pk.apply_knowledge_proposal(services, proposal["id"], None)
    text = (root / "CarlEgid.md").read_text()
    assert text.startswith("---\nknowledge: carlegid_md") and "## Hooks\n- none" in text and "### Commands" in text
    assert pk.knowledge_prompt_section(root, 1800, "file") == ""          # already in the notes (CarlEgid.md)

    other = python_repo(tmp_path / "file")
    proposal = asyncio.run(pk.propose_generation(services, other, None, None))
    pk.apply_knowledge_proposal(services, proposal["id"], None)
    section = pk.knowledge_prompt_section(other, 600, "file")
    assert section.startswith("### Engineering knowledge (.carlegid/knowledge.md") and len(section) <= 650
    assert "#### Commands" in section and "(none yet)" not in section
    notes = project_notes_section(other)
    assert "### Engineering knowledge" in notes
    assert notes == project_notes_section(other)                         # stable prefix: same text every turn
    assert "Commands" in pk.explorer_digest(other)


# --------------------------------------------------------------------------- #
# Per-folder instructions
# --------------------------------------------------------------------------- #

def instruction_tree(root: Path) -> Path:
    write(root, "CarlEgid.md", "Root rule: type hints everywhere.")
    write(root, "pkg/CarlEgid.md", "---\nhooks: []\n---\nPkg rule: no network calls in pkg.")
    write(root, "pkg/CLAUDE.md", "Claude rule for pkg.")
    write(root, "pkg/sub/CarlEgid.md", "Sub rule: keep functions pure.")
    write(root, "pkg/sub/AGENTS.md", "Agents rule for sub.")
    write(root, "pkg/sub/.cursorrules", "Cursor rule for sub.")
    write(root, "pkg/sub/mod.py", "def f():\n    return 1\n")
    write(root, "other/x.py", "X = 1\n")
    return root


def test_folder_instructions_nearest_first_with_priorities_and_caps(tmp_path):
    from engine.coding.turn import project_knowledge as pk

    root = instruction_tree(tmp_path / "proj")
    sources = pk.resolve_folder_instructions(root, root / "pkg/sub/mod.py")
    assert [s.path for s in sources] == ["pkg/sub/CarlEgid.md", "pkg/CarlEgid.md", "CarlEgid.md",
                                         "pkg/sub/AGENTS.md", "pkg/sub/.cursorrules", "pkg/CLAUDE.md"]
    assert sources[1].text == "Pkg rule: no network calls in pkg."                       # front matter stripped
    no_root = pk.resolve_folder_instructions(root, root / "pkg/sub/mod.py", include_root=False)
    assert "CarlEgid.md" not in [s.path for s in no_root]
    write(root, "pkg/sub/CarlEgid.md", "Sub rule. " + "x" * 5000)
    capped = pk.resolve_folder_instructions(root, root / "pkg/sub/mod.py", max_chars=1700, per_file_chars=1500)
    assert capped[0].path == "pkg/sub/CarlEgid.md" and capped[0].truncated and len(capped[0].text) <= 1520
    write(root, "pkg/sub/CarlEgid.md", "Sub rule: keep functions pure.")
    write(root, "pkg/CLAUDE.md", "Claude rule. " + "y" * 3000)
    small = pk.resolve_folder_instructions(root, root / "pkg/sub/mod.py", max_chars=200)
    assert [s.path for s in small] == ["pkg/sub/CarlEgid.md", "pkg/CarlEgid.md", "CarlEgid.md", "pkg/sub/AGENTS.md",
                                       "pkg/sub/.cursorrules"]                 # the lower-priority source is dropped
    assert pk.resolve_folder_instructions(root, tmp_path / "elsewhere.py") == []


class FakeLoop:
    def __init__(self, services, root, model="m"):
        self._services = services
        self._ctx = SimpleNamespace(project_root=root, model_name=model)
        self.notes: list[str] = []

    def add_note(self, text):
        self.notes.append(text)


def test_folder_note_only_when_the_touched_folder_changes(services, tmp_path):
    from engine.coding.turn import project_knowledge as pk

    root = instruction_tree(tmp_path / "proj")
    loop = FakeLoop(services, root)
    ok = SimpleNamespace(ok=True)
    read = lambda path: {"name": "read_file", "arguments": {"path": path}}   # noqa: E731
    pk.observe_call(loop, read("pkg/sub/mod.py"), ok)
    assert len(loop.notes) == 1 and loop.notes[0].startswith("[Folder instructions for pkg/sub/]")
    assert "Sub rule" in loop.notes[0] and "Pkg rule" in loop.notes[0] and "Root rule" not in loop.notes[0]
    assert loop.notes[0].index("pkg/sub/CarlEgid.md") < loop.notes[0].index("pkg/sub/AGENTS.md")
    pk.observe_call(loop, read("pkg/sub/mod.py"), ok)                     # same folder: nothing new
    pk.observe_call(loop, read("other/x.py"), ok)                         # no folder instructions there
    pk.observe_call(loop, read(str(root / "pkg/sub/mod.py")), ok)         # back: already given in this turn
    pk.observe_call(loop, read("pkg/CLAUDE.md"), SimpleNamespace(ok=False))
    assert len(loop.notes) == 1
    pk.observe_call(loop, read("pkg/CLAUDE.md"), ok)                      # pkg only (another set of files)
    assert len(loop.notes) == 2 and "Sub rule" not in loop.notes[1]


# --------------------------------------------------------------------------- #
# Knowledge-cutoff rule
# --------------------------------------------------------------------------- #

def cutoff_project(root: Path) -> Path:
    site = root / ".venv/lib/python3.12/site-packages"
    new = write(site, "httpx-0.28.0.dist-info/METADATA", "Name: httpx\nVersion: 0.28.0\n")
    write(site, "httpx-0.28.0.dist-info/top_level.txt", "httpx\n")
    old = write(site, "requests-2.25.0.dist-info/METADATA", "Name: requests\nVersion: 2.25.0\n")
    write(site, "requests-2.25.0.dist-info/top_level.txt", "requests\n")
    os.utime(new, (time.mktime((2025, 3, 1, 0, 0, 0, 0, 0, -1)),) * 2)
    os.utime(old, (time.mktime((2022, 1, 1, 0, 0, 0, 0, 0, -1)),) * 2)
    write(root, "client.py", "import requests\n\n\ndef fetch(url):\n    return requests.get(url, timeout=5)\n")
    write(root, "helpers.py", "def local():\n    return 1\n")
    return root


def edit(path: str, new: str, old: str = "") -> dict:
    return {"name": "edit_file", "arguments": {"path": path, "old_string": old, "new_string": new}}


def test_cutoff_note_trigger_conditions(services, tmp_path):
    from engine.coding.turn import project_knowledge as pk

    root = cutoff_project(tmp_path / "api")
    cutoffs = {"default": "2024-06", "newmodel": "2025-06"}
    assert pk.model_cutoff(cutoffs, "newmodel:7b") == date(2025, 7, 1) and pk.model_cutoff(cutoffs, "x") == date(2024, 7, 1)
    full = ("import json\nimport httpx\nimport requests\nimport helpers\n\n\ndef go(url):\n"
            "    client = httpx.AsyncClient(http2=True)\n    data = requests.get(url)\n    json.dumps({})\n"
            "    requests.brand_new_call(url)\n    return helpers.local(), client, data\n")
    write(root, "service.py", full)
    seen: set[str] = set()
    note = pk.cutoff_note(root, "service.py", "client = httpx.AsyncClient(http2=True)", full, cutoffs=cutoffs, seen=seen)
    assert "httpx: installed 0.28.0 on 2025-03-01, after your training data (2024-07-01)" in note
    assert "httpx.AsyncClient is not used anywhere else" in note and "lookup_api" in note
    assert pk.cutoff_note(root, "service.py", "x = httpx.get(url)", full, cutoffs=cutoffs, seen=seen) == ""   # once per turn
    # Old package, call already used elsewhere in the project: nothing to say
    assert pk.cutoff_note(root, "service.py", "data = requests.get(url)", full, cutoffs=cutoffs, seen=set()) == ""
    # Old package but a call unknown to the project
    unknown = pk.cutoff_note(root, "service.py", "requests.brand_new_call(url)", full, cutoffs=cutoffs, seen=set())
    assert "requests: requests.brand_new_call is not used anywhere else" in unknown and "installed 2.25.0" not in unknown
    # Newer model: the httpx install date is inside its training era; the call is still new to the project
    later = pk.cutoff_note(root, "service.py", "client = httpx.AsyncClient()", full, cutoffs=cutoffs,
                           model_name="newmodel", seen=set())
    assert "after your training data" not in later and "httpx.AsyncClient is not used" in later
    # Standard library, local modules, calls already there before the edit: no note
    assert pk.cutoff_note(root, "service.py", "json.dumps({})\nhelpers.local()", full, cutoffs=cutoffs, seen=set()) == ""
    assert pk.cutoff_note(root, "service.py", "client = httpx.AsyncClient(http2=True)\n", full,
                          removed="client = httpx.AsyncClient()\n", cutoffs=cutoffs, seen=set()) == ""
    # Through the loop hook: only on edits, once per package per turn
    loop = FakeLoop(services, root, model="any")
    services.settings.agent.model_knowledge_cutoffs = cutoffs
    pk.observe_call(loop, {"name": "read_file", "arguments": {"path": "service.py"}}, SimpleNamespace(ok=True))
    pk.observe_call(loop, edit("service.py", "client = httpx.AsyncClient(http2=True)"), SimpleNamespace(ok=True))
    pk.observe_call(loop, edit("service.py", "client = httpx.AsyncClient(http2=True)"), SimpleNamespace(ok=True))
    assert [n for n in loop.notes if n.startswith("[Check the API")] and len(loop.notes) == 1


def test_cutoff_note_for_javascript(tmp_path):
    from engine.coding.turn import project_knowledge as pk

    root = tmp_path / "web"
    manifest = write(root, "node_modules/zod/package.json", json.dumps({"name": "zod", "version": "4.0.0"}))
    os.utime(manifest, (time.mktime((2025, 8, 1, 0, 0, 0, 0, 0, -1)),) * 2)
    full = "import { z } from 'zod';\nimport fs from 'node:fs';\n\nconst schema = z.object({});\nfs.readFileSync('a');\n"
    write(root, "src/schema.js", full)
    note = pk.cutoff_note(root, "src/schema.js", "const schema = z.object({});\nfs.readFileSync('a');", full,
                          cutoffs={"default": "2024-06"})
    assert "zod: installed 4.0.0 on 2025-08-01" in note and "fs" not in note.split("\n", 2)[1]


# --------------------------------------------------------------------------- #
# Team mode
# --------------------------------------------------------------------------- #

def tiny_project(root: Path) -> Path:
    write(root, "calc.py", "def add(a, b):\n    return a - b\n")
    write(root, "util.py", "def double(x):\n    return x * 3\n")
    write(root, "test_calc.py", "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    return root


def make_context(services, project_root, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    conversation = services.conversations.create_conversation()
    services.conversations.update_conversation(conversation["id"], code_folder=str(project_root))
    return ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                       project_root=project_root)


class FakeRoles:
    """Roles that act like the agents would (no model); verification is the real one (pytest in the worktree)."""

    def __init__(self, implement=None, findings=None):
        from engine.agents.specialists.team_mode import TeamRoles

        self.calls: list[str] = []
        self._implement = implement or {}
        self._findings = findings or []
        self._real = TeamRoles()

    async def explore(self, context, goal, parts):
        self.calls.append("explorer")
        return "## Answer\ncalc.add is wrong.\n## Plan\n1. fix add"

    async def implement(self, context, task, worktree, label):
        self.calls.append(label)
        assert worktree.path != context.project_root and "calc.add is wrong" in task
        for path, text in self._implement.get(label, {}).items():
            write(worktree.path, path, text)
        return f"{label} done"

    async def test(self, context, task, worktree):
        self.calls.append("tester")
        assert "Changed files" in task
        write(worktree.path, "test_extra.py", "from calc import add\n\n\ndef test_zero():\n    assert add(0, 0) == 0\n")
        return "added test_extra.py"

    async def verify(self, context, worktree, test_command, test_target):
        self.calls.append("verification")
        return await self._real.verify(context, worktree, test_command, test_target)

    async def review(self, context, goal, diff, tests, worktree):
        self.calls.append("reviewer")
        return self._findings


FIXED = {"implementer": {"calc.py": "def add(a, b):\n    return a + b\n"}}


def test_team_roles_run_in_order_and_merge_only_when_verification_passes(services, tmp_path):
    from engine.agents.specialists.team_mode import run_team

    project = tiny_project(tmp_path / "ok")
    roles = FakeRoles(FIXED)
    context = make_context(services, project)
    outcome = asyncio.run(run_team(context, "fix add", roles=roles))
    assert roles.calls == ["explorer", "implementer", "tester", "verification", "reviewer"]
    assert outcome.merged and outcome.verification == {"passed": 2, "failed": 0, "errors": 0}
    assert "a + b" in (project / "calc.py").read_text() and (project / "test_extra.py").is_file()
    assert outcome.record.status == "applied" and outcome.record.checkpoint_id is not None
    assert [r.status for r in outcome.roles] == ["done"] * 6
    card = outcome.card()
    assert card["kind"] == "team" and card["merged"] and card["arena_id"] == outcome.record.id
    assert services.worktrees.list() == []                                     # worktrees removed

    broken = tiny_project(tmp_path / "broken")
    outcome = asyncio.run(run_team(make_context(services, broken), "fix add",
                                   roles=FakeRoles({"implementer": {"calc.py": "def add(a, b):\n    return a * b\n"}})))
    assert not outcome.merged and "verification did not pass" in outcome.message
    assert "a - b" in (broken / "calc.py").read_text() and outcome.record.status == "ready"   # waits on the card

    reviewed = tiny_project(tmp_path / "reviewed")
    from engine.agents.review.findings import Finding
    high = Finding("high", "add overflows", "calc.py:2", verification="confirmed")
    unverified = Finding("high", "maybe wrong", "calc.py:1", verification="unverified")
    outcome = asyncio.run(run_team(make_context(services, reviewed), "fix add", roles=FakeRoles(FIXED, [high, unverified])))
    assert not outcome.merged and "1 confirmed high finding" in outcome.message
    outcome = asyncio.run(run_team(make_context(services, tiny_project(tmp_path / "unverified")), "fix add",
                                   roles=FakeRoles(FIXED, [unverified])))
    assert outcome.merged                                                     # an unconfirmed finding does not block


def test_team_file_ownership(services, tmp_path):
    from engine.agents.specialists.team_mode import TeamError, declared_overlaps, parse_parts, run_team

    parts = parse_parts([{"name": "math", "description": "fix add", "files": ["calc.py"]},
                         {"name": "utils", "description": "fix double", "files": ["util.py"]}])
    assert declared_overlaps(parts) == []
    assert declared_overlaps(parse_parts([{"name": "a", "files": ["src/"]}, {"name": "b", "files": ["src/x.py"]}]))
    with pytest.raises(TeamError):
        parse_parts([{"name": "a", "files": []}])
    with pytest.raises(TeamError):
        parse_parts([{"name": str(i), "files": [f"{i}.py"]} for i in range(5)], max_parts=3)

    project = tiny_project(tmp_path / "own")
    good = {"implementer: math": {"calc.py": "def add(a, b):\n    return a + b\n"},
            "implementer: utils": {"util.py": "def double(x):\n    return x * 2\n"}}
    roles = FakeRoles(good)
    outcome = asyncio.run(run_team(make_context(services, project), "fix both", parts, roles=roles))
    assert roles.calls[:3] == ["explorer", "implementer: math", "implementer: utils"] and outcome.merged
    assert "x * 2" in (project / "util.py").read_text()

    # utils also edits calc.py (owned by math): refused, nothing merged
    clash = tiny_project(tmp_path / "clash")
    bad = {**good, "implementer: utils": {"util.py": "def double(x):\n    return x * 2\n",
                                          "calc.py": "def add(a, b):\n    return b + a\n"}}
    roles = FakeRoles(bad)
    outcome = asyncio.run(run_team(make_context(services, clash), "fix both", parts, roles=roles))
    assert not outcome.merged and "tester" not in roles.calls
    assert "file ownership conflict" in outcome.message
    assert "outside ownership - utils: calc.py" in outcome.conflicts and "edited by two parts - calc.py (math, utils)" in outcome.conflicts
    assert "a - b" in (clash / "calc.py").read_text() and "x * 3" in (clash / "util.py").read_text()

    # Overlapping declared ownership: refused before anything runs
    roles = FakeRoles(good)
    overlapping = parse_parts([{"name": "a", "files": ["calc.py"]}, {"name": "b", "files": ["*.py"]}])
    outcome = asyncio.run(run_team(make_context(services, tiny_project(tmp_path / "decl")), "x", overlapping, roles=roles))
    assert roles.calls == [] and "overlapping files" in outcome.message and outcome.record is None


def fake_model_services(services, reviewer_json):
    """The resident model: answers the explorer with a conclusion and the reviewer with JSON findings."""
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    seen: list[str] = []

    def chat_stream(model_name, messages, tools=None, think=None, options=None):
        system = messages[0]["content"] if messages and isinstance(messages[0].get("content"), str) else ""
        is_reviewer = "independent code reviewer" in system
        seen.append("reviewer" if is_reviewer else "explorer")
        text = reviewer_json if is_reviewer else "## Answer\nadd() in calc.py subtracts.\n## References\n- calc.py:2"

        async def stream():
            yield {"message": {"content": text}, "done": True, "eval_count": 5, "prompt_eval_count": 50}
        return stream()

    async def get_model(name):
        return model if name == MODEL else None

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    services.models.get = get_model
    services.memory_planner.options_for = options_for
    services.ollama.chat_stream = chat_stream
    return seen


def test_team_default_roles_with_a_fake_model(services, tmp_path, monkeypatch):
    """Explorer and reviewer go through the real agent loop with a fake model; the coder agents are replaced."""
    from engine.agents.specialists.team_mode import run_team

    seen = fake_model_services(services, json.dumps({"summary": "fine", "findings": []}))
    labels = []

    async def run_specialist(agent, task, context, isolation=None):
        labels.append(isolation.label)
        assert agent == "coder" and isolation.services.checkpoints is None and "team_task" in isolation.excluded_tools
        if isolation.label == "tester":
            write(isolation.project_root, "test_more.py", "from calc import add\n\n\ndef test_neg():\n    assert add(-1, 1) == 0\n")
        else:
            assert "add() in calc.py subtracts" in task                        # the explorer's plan reached it
            write(isolation.project_root, "calc.py", "def add(a, b):\n    return a + b\n")
        return "done", []

    monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist", run_specialist)
    project = tiny_project(tmp_path / "real")
    events = []
    outcome = asyncio.run(run_team(make_context(services, project, events), "fix add"))
    assert seen[0] == "explorer" and "reviewer" in seen and labels == ["implementer", "tester"]
    assert outcome.merged, outcome.message
    statuses = [e.data.get("text") for e in events if e.type == "status"]
    assert any("Team: implementer at work (2/6)" in (s or "") for s in statuses)


def test_team_task_tool(services, tmp_path, monkeypatch):
    from engine.tools.orchestration.team import TeamTaskTool

    tool = TeamTaskTool()
    context = make_context(services, tiny_project(tmp_path / "t"))
    assert tool.requires_confirmation({"goal": "x"}, context)
    assert services.permissions.policy_for("team_task") == "ask"
    assert not asyncio.run(tool.run({"goal": "x", "parts": [{"name": "a"}]}, context)).ok          # no files
    no_project = make_context(services, tiny_project(tmp_path / "t2"))
    no_project.project_root = None
    assert "no project open" in asyncio.run(tool.run({"goal": "x"}, no_project)).output

    import engine.agents.specialists.team_mode as tm
    fake = FakeRoles(FIXED)
    monkeypatch.setattr(tm, "TeamRoles", lambda: fake)
    result = asyncio.run(tool.run({"goal": "fix add"}, context))
    assert result.ok and result.cards[0]["kind"] == "team" and "MERGED" in result.output


# --------------------------------------------------------------------------- #
# Multi-turn chats through ChatRunner with a fake model
# --------------------------------------------------------------------------- #

def offline_runner(services, learned_json, script=None):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    prompts: list[list[dict]] = []
    replies = list(script or [])

    def chat_stream(model_name, messages, tools=None, think=None, options=None):
        prompts.append(messages)
        reply = replies.pop(0) if replies else {"content": "Sure."}

        async def stream():
            if reply.get("tool_calls"):
                yield {"message": {"content": "", "tool_calls": reply["tool_calls"]}}
                yield {"message": {"content": ""}, "done": True}
            else:
                yield {"message": {"content": reply["content"]}, "done": True}
        return stream()

    async def chat(model_name, messages, tools=None, think=None, options=None):
        return {"content": json.dumps(learned_json)}

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def run_aux(aux_model, job, **kwargs):
        return await job(SimpleNamespace(model=aux_model, options={}, runnable=True))

    services.models.get = get_model
    services.models.list_models = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = chat_stream
    services.ollama.chat = chat
    services.residency.run_aux = run_aux
    offline_embeddings(services)
    return ChatRunner(services), prompts


async def drain(stream):
    return [json.loads(sse[6:]) for sse in [s async for s in stream]]


def system_text(messages) -> str:
    return "\n".join(m["content"] for m in messages if isinstance(m.get("content"), str))


def test_multi_turn_implicit_correction_proposal_confirmed_then_seen_by_a_new_chat(services):
    from engine.agents.chat.runner import ChatTurnRequest

    learned = {"durable": True, "rule": "Use pathlib.Path instead of os.path in Python code.",
               "why": "The user corrected os.path usage.", "how_to_apply": "Whenever handling file paths.",
               "scope": "user"}
    runner, prompts = offline_runner(services, learned)

    async def scenario():
        first = await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=None, message="No, not like that. Use pathlib instead of os.path.", model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        chat = first[0]["conversation"]["id"]
        proposal_ids = [e["file"]["proposal_id"] for e in first if e["type"] == "attachment"
                        and e["file"].get("kind") == "proposal"]
        rules_after_first = feedback(services)
        # The user presses Save on the card (same call as POST /api/proposals/{id}/confirm)
        await cl.confirm_rule_proposal(services, proposal_ids[0], None)
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat, message="Thanks, go on.",
                                                                model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        prompts.clear()
        third = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=None,
                                                               message="Write a function that lists the files of a folder.",
                                                               model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        return chat, first, second, third, proposal_ids, rules_after_first

    chat, first, second, third, proposal_ids, rules_after_first = asyncio.run(scenario())
    assert len(proposal_ids) == 1 and rules_after_first == []               # turn 1: a card, no rule
    assert not [e for e in first if e["type"] == "memory_learned"]
    assert first[-1]["type"] == second[-1]["type"] == third[-1]["type"] == "done"
    assert not [e for e in first + second + third if e["type"] == "error"]
    stored = [a for m in services.conversations.list_messages(chat) for a in (m.get("attachments") or [])]
    assert [a["kind"] for a in stored if a.get("kind") == "proposal"] == ["proposal"]
    (rule,) = feedback(services)
    assert rule["description"] == "Use pathlib.Path instead of os.path in Python code."      # the model's wording
    assert cl.rule_origin(rule["content"]) == "confirmed"
    assert "Use pathlib.Path instead of os.path in Python code." in system_text(prompts[0])   # new chat, first turn


def test_multi_turn_folder_instructions_note_and_cards_in_history(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest

    root = instruction_tree(tmp_path / "proj")
    script = [{"tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "pkg/sub/mod.py"}}}]},
              {"content": "f returns 1."}, {"content": "Still 1."}]
    runner, prompts = offline_runner(services, {"durable": False}, script)
    conversation = services.conversations.create_conversation(user_id=None)
    services.conversations.update_conversation(conversation["id"], code_folder=str(root))

    async def scenario():
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                               message="What does f in pkg/sub/mod.py return?",
                                                               model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        # Team and knowledge cards stored with the answer (file-less attachments) must not break the next turn
        messages = services.conversations.list_messages(conversation["id"])
        last = next(m for m in reversed(messages) if m["role"] == "assistant")
        services.conversations.append_attachment(last["id"], {"id": "t1", "kind": "team", "name": "team", "arena_id": "x",
                                                              "roles": [], "merged": False, "message": "m"})
        services.conversations.append_attachment(last["id"], {"id": "p1", "kind": "proposal", "name": "proposal",
                                                              "proposal_id": "nope", "proposal_kind": "knowledge",
                                                              "text": "t", "diff": "+x"})
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                                message="And now?", model=MODEL)))
        await asyncio.gather(*list(runner._background), return_exceptions=True)
        return first, second

    first, second = asyncio.run(scenario())
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    assert not [e for e in first + second if e["type"] == "error"]
    after_read = system_text(prompts[1])
    assert "[Folder instructions for pkg/sub/]" in after_read and "Sub rule: keep functions pure." in after_read
    stable = prompts[0][0]["content"]
    assert "Root rule: type hints everywhere." in stable and "Sub rule" not in stable          # prefix unchanged
    assert prompts[2][0]["content"] == stable                                                 # same prefix next turn


def test_proposal_routes(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        offline_embeddings(services)
        store = pr.proposal_store(services)
        rule = store.create("rule", None, None, "Prefer small functions.")
        other = store.create("rule", "someone", None, "Not yours.")
        assert [p["id"] for p in client.get("/api/proposals").json()] == [rule["id"]]
        assert client.get(f"/api/proposals/{other['id']}").status_code == 404
        saved = client.post(f"/api/proposals/{rule['id']}/confirm", json={"text": "Prefer short functions"}).json()
        assert saved["status"] == "confirmed" and saved["memory"]["description"] == "Prefer short functions."
        assert client.post(f"/api/proposals/{rule['id']}/confirm", json={}).status_code == 409
        project = python_repo(tmp_path / "api")
        chat = client.post("/api/conversations", json={}).json()
        services.conversations.update_conversation(chat["id"], code_folder=str(project))
        proposed = client.post("/api/projects/knowledge/propose", json={"conversation_id": chat["id"]}).json()["proposal"]
        assert "new_content" not in proposed and "+## Commands" in proposed["diff"]
        assert client.get("/api/projects/knowledge", params={"conversation_id": chat["id"]}).json()["text"] == ""
        assert client.post(f"/api/proposals/{proposed['id']}/confirm", json={}).json()["status"] == "confirmed"
        assert "## Commands" in client.get("/api/projects/knowledge", params={"conversation_id": chat["id"]}).json()["text"]
        dismissed = store.create("rule", None, None, "Dismiss me.")
        assert client.post(f"/api/proposals/{dismissed['id']}/dismiss").json()["status"] == "dismissed"


def test_memory_extractor_saves_explicit_feedback_and_proposes_inferred_one(services):
    from engine.memory.memory_extractor import MemoryExtractor

    offline_embeddings(services)
    reply = {"memories": [{"name": "short-answers", "type": "feedback", "description": "Keep answers short.",
                           "content": "Keep answers short.\nWhy: the user skimmed.\nHow to apply: always."}]}

    async def chat(model, messages, **kwargs):
        return {"content": json.dumps(reply)}

    services.ollama.chat = chat
    extractor = MemoryExtractor(services.ollama, "aux", services.long_term_memory)
    extractor.proposals = pr.proposal_store(services)
    asyncio.run(extractor.consolidate("c1", "Thanks, that was a nice short answer.", "You're welcome."))
    assert feedback(services) == []                                          # only inferred: proposed
    (proposal,) = pr.proposal_store(services).list(None)
    assert proposal["text"] == "Keep answers short." and proposal["why"] == "the user skimmed."
    asyncio.run(extractor.consolidate("c1", "From now on keep the answers short.", "OK."))
    assert [m["description"] for m in feedback(services)] == ["Keep answers short."]   # explicit: saved
