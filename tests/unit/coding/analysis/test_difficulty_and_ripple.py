"""
Automatic effort (engine/agents/strategy/difficulty.py) and the ripple checklist (engine/coding/analysis/ripple.py), with their wiring
in the chat runner (effort "auto", decision in the turn statistics) and in the review coordinator (ripple items given
to the agent once, within the shared fix-round budget, and listed in the verification card).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.strategy.difficulty import (AUTO_EFFORT, auto_verification_level, estimate_difficulty, history_features,
                                      resolve_effort)
from engine.coding.analysis.ripple import (CHANGELOG, CONFIG, DEPENDENCIES, DOCS, I18N, SCHEMA, TESTS, FileChange, RippleItem,
                                  RippleReport, detect_ripple, judge_ambiguous, ripple_enabled, ripple_for_turn)


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Difficulty: table-driven (Italian and English, trivial -> large refactor)
# --------------------------------------------------------------------------- #

RANK = {"fast": 0, "normal": 1, "deep": 2, "heavy": 3}

CASES = [
    # (request, lowest effort, highest effort, plan suggested)
    ("ciao", "fast", "fast", False),
    ("grazie mille!", "fast", "fast", False),
    ("hi", "fast", "fast", False),
    ("thanks", "fast", "fast", False),
    ("Che ore sono?", "fast", "fast", False),
    ("What is the capital of France?", "fast", "fast", False),
    ("Chi ha scritto I promessi sposi?", "fast", "fast", False),
    ("Scrivi una poesia sul mare", "fast", "normal", False),
    ("Explain how photosynthesis works in plants", "fast", "normal", False),
    ("What does `functools.lru_cache` do in Python?", "normal", "normal", False),
    ("Fix the typo in README.md", "normal", "normal", False),
    ("add() in calc.py returns the wrong result: fix the bug", "normal", "normal", False),
    ("Traceback (most recent call last):\n  File \"app.py\", line 3, in <module>\nKeyError: 'x'\nperché?",
     "normal", "deep", False),
    ("Aggiungi un flag --verbose a cli.py", "normal", "normal", False),
    ("Write a Python script that downloads a CSV and plots the data", "normal", "deep", False),
    ("Crea una presentazione di 10 slide sul cambiamento climatico", "normal", "deep", False),
    ("Implement a function to parse ISO dates in utils.py", "normal", "normal", False),
    ("Fai una ricerca approfondita sullo stato dell'arte dei modelli di diffusione", "deep", "deep", False),
    ("Rename get_user to fetch_user in models.py, views.py, api.py, tests/test_api.py and README.md",
     "normal", "deep", True),
    ("Refactor the storage layer across all modules: store.py, db.py, cache.py and api.py must use one helper",
     "deep", "deep", True),
    ("Migra tutto il progetto da Flask a FastAPI, aggiornando tutti i file e i test", "deep", "deep", True),
    ("Rewrite the architecture of the app: split main.py into modules, then update the imports, then fix the tests, "
     "then update the docs", "deep", "deep", True),
    ("Ristruttura l'architettura del backend: sposta la logica da server.py, routes.py e models.py in servizi separati",
     "deep", "deep", True),
]


@pytest.mark.parametrize("text,low,high,plan", CASES)
def test_difficulty_table(text, low, high, plan):
    decision = estimate_difficulty(text)
    assert RANK[low] <= RANK[decision.effort] <= RANK[high], (decision.effort, decision.reason, decision.features)
    assert decision.suggest_plan is plan, (decision.reason, decision.features)
    assert decision.effort != "heavy"                          # never chosen automatically
    assert str(decision.status).startswith(f"Auto: {decision.effort} effort")
    if decision.coding:
        assert decision.effort != "fast"                       # anything touching code: at least normal


def test_explicit_effort_is_untouched_and_unknown_falls_back():
    for effort in ("fast", "normal", "deep", "heavy"):
        assert resolve_effort(effort, "Refactor the whole project across all modules") == (effort, None)
    assert resolve_effort("bogus", "ciao") == ("normal", None)
    effort, decision = resolve_effort(AUTO_EFFORT, "ciao")
    assert effort == "fast" and decision is not None and decision.as_stats()["requested"] == "auto"


def test_project_open_and_history_raise_the_effort():
    # With a project open a question is about the code (normal), but a greeting stays fast
    assert estimate_difficulty("ciao", project_files=10).effort == "fast"
    assert estimate_difficulty("Where is the configuration loaded?", project_files=10).effort == "normal"
    # Repeated failures in the chat: deep, with a thorough verification
    history = [
        {"role": "user", "content": "fix the crash in parser.py"},
        {"role": "assistant", "content": "done", "attachments": [{"kind": "verification", "status": "issues"}]},
        {"role": "user", "content": "non funziona ancora, stesso errore"},
        {"role": "assistant", "content": "fixed", "attachments": [{"kind": "verification", "status": "issues"}]},
    ]
    assert history_features(history)["failures"] >= 3
    decision = estimate_difficulty("still doesn't work: the parser crashes on empty input", history=history)
    assert decision.effort == "deep" and decision.reason == "repeated_failures" and decision.verification == "thorough"
    # A big project amplifies a wide change; the plan is suggested, never when plan mode is already on
    wide = "Refactor the logging across the codebase"
    assert estimate_difficulty(wide, project_files=1000).suggest_plan
    assert not estimate_difficulty(wide, project_files=1000, plan_mode=True).suggest_plan


def test_follow_up_keeps_the_effort_of_the_task_in_progress():
    previous = {"role": "assistant", "content": "plan ready",
                "stats": {"turn": {"effort": {"requested": "auto", "effort": "deep", "coding": True,
                                              "verification": "thorough"}}}}
    decision = estimate_difficulty("ok procedi", history=[{"role": "user", "content": "refactor"}, previous])
    assert decision.effort == "deep" and decision.reason == "follow_up_deep"
    chat = {"role": "assistant", "content": "Paris", "stats": {"turn": {"effort": {"effort": "fast", "coding": False}}}}
    assert estimate_difficulty("ok thanks", history=[chat]).effort == "fast"


def test_auto_verification_only_raises_and_respects_off():
    deep = estimate_difficulty("Refactor the storage layer across all modules: store.py, db.py, cache.py and api.py")
    assert auto_verification_level(deep, "standard") == "thorough"
    assert auto_verification_level(deep, "thorough") is None
    assert auto_verification_level(deep, "off") is None             # the user turned verification off: kept off
    assert auto_verification_level(deep, False) is None             # an unquoted YAML `off` is off too
    assert auto_verification_level(deep, "Standard") == "thorough"
    assert auto_verification_level(estimate_difficulty("ciao"), "standard") is None


# --------------------------------------------------------------------------- #
# Ripple: synthetic repositories
# --------------------------------------------------------------------------- #

def make_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def change(root: Path, rel: str, before: str | None, after: str | None) -> FileChange:
    """Writes the after-state on disk (like the agent did) and returns the change of the turn."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if after is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(after, encoding="utf-8")
    return FileChange(rel, before, after)


def kinds(report: RippleReport) -> dict[str, list[RippleItem]]:
    result: dict[str, list[RippleItem]] = {}
    for item in report.items:
        result.setdefault(item.kind, []).append(item)
    return result


CLI_BEFORE = ('import argparse\n\n\ndef main():\n    parser = argparse.ArgumentParser()\n'
              '    parser.add_argument("--verbose", action="store_true")\n'
              '    parser.add_argument("--output", default="out.txt")\n    return parser\n')
CLI_AFTER = CLI_BEFORE.replace('"--verbose"', '"--loud"')
README_OLD = "# Tool\n\nUsage: `tool --verbose --output out.txt`\n\n- `--verbose`: more output\n- `--output`: file\n"


def test_renamed_cli_flag_still_in_readme(tmp_path):
    root = make_repo(tmp_path, {"cli.py": CLI_BEFORE, "README.md": README_OLD})
    report = detect_ripple(root, [change(root, "cli.py", CLI_BEFORE, CLI_AFTER)])
    docs = kinds(report)[DOCS]
    assert any(item.subject == "--verbose" and item.files == ["README.md"] for item in docs)
    assert any(item.subject == "--loud" for item in docs)                     # README lists --output but not --loud
    assert not any(item.blocking for item in docs)


def test_no_false_positive_when_docs_already_updated(tmp_path):
    readme_new = README_OLD.replace("--verbose", "--loud")
    root = make_repo(tmp_path, {"cli.py": CLI_BEFORE, "README.md": README_OLD})
    report = detect_ripple(root, [change(root, "cli.py", CLI_BEFORE, CLI_AFTER),
                                  change(root, "README.md", README_OLD, readme_new)])
    assert DOCS not in kinds(report)


SETTINGS_BEFORE = ("from dataclasses import dataclass\n\n\n@dataclass\nclass AppSettings:\n    host: str = 'localhost'\n"
                   "    port: int = 8000\n    debug: bool = False\n")
SETTINGS_AFTER = SETTINGS_BEFORE + "    request_timeout: float = 30\n"


def test_new_setting_missing_in_example_config(tmp_path):
    example = "host: localhost\nport: 8000\ndebug: false\n"
    root = make_repo(tmp_path, {"app/settings.py": SETTINGS_BEFORE, "config.example.yaml": example})
    report = detect_ripple(root, [change(root, "app/settings.py", SETTINGS_BEFORE, SETTINGS_AFTER)])
    config = kinds(report)[CONFIG]
    assert [(item.subject, item.files) for item in config] == [("request_timeout", ["config.example.yaml"])]
    # The example already has it: nothing to report
    (root / "config.example.yaml").write_text(example + "request_timeout: 30\n", encoding="utf-8")
    report = detect_ripple(root, [FileChange("app/settings.py", SETTINGS_BEFORE, SETTINGS_AFTER)])
    assert CONFIG not in kinds(report)


def test_new_env_var_missing_in_env_example(tmp_path):
    before = "import os\n\nTOKEN = os.environ.get('API_TOKEN')\n"
    after = before + "REGION = os.getenv('API_REGION', 'eu')\n"
    root = make_repo(tmp_path, {"main.py": before, ".env.example": "API_TOKEN=\n"})
    report = detect_ripple(root, [change(root, "main.py", before, after)])
    assert [item.subject for item in kinds(report)[CONFIG]] == ["API_REGION"]


def test_new_import_missing_in_requirements_is_blocking(tmp_path):
    before = "import json\n\nimport yaml\n\n\ndef load(path):\n    return yaml.safe_load(open(path))\n"
    after = ("import json\nimport os\n\nimport requests\nimport yaml\nfrom PIL import Image\n\nfrom mypkg import helpers\n"
             "\ntry:\n    import ujson\nexcept ImportError:\n    ujson = None\n\n\n"
             "def load(path):\n    return yaml.safe_load(open(path))\n")
    root = make_repo(tmp_path, {"mypkg/__init__.py": "", "mypkg/helpers.py": "X = 1\n", "app.py": before,
                                "requirements.txt": "pyyaml>=6\nPillow==10.0  # images\n"})
    report = detect_ripple(root, [change(root, "app.py", before, after)])
    deps = {item.subject: item for item in kinds(report)[DEPENDENCIES]}
    assert set(deps) == {"requests", "ujson"}                  # stdlib, declared aliases and local packages are fine
    assert deps["requests"].blocking and not deps["ujson"].blocking      # optional import: reported, not blocking
    assert report.blocking == [deps["requests"]]
    assert deps["requests"].files[0] == "requirements.txt"
    # Declared in pyproject instead: nothing missing
    (root / "requirements.txt").unlink()
    (root / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["requests>=2", "pyyaml", "pillow", '
                                         '"ujson"]\n', encoding="utf-8")
    assert DEPENDENCIES not in kinds(detect_ripple(root, [FileChange("app.py", before, after)]))


def test_new_js_import_missing_in_package_json(tmp_path):
    before = "import fs from 'fs';\nimport React from 'react';\n"
    after = before + "import dayjs from 'dayjs';\nimport { x } from './local.js';\nconst p = require('node:path');\n"
    root = make_repo(tmp_path, {"src/app.js": before, "package.json": json.dumps({"dependencies": {"react": "18"}})})
    report = detect_ripple(root, [change(root, "src/app.js", before, after)])
    assert [item.subject for item in kinds(report)[DEPENDENCIES]] == ["dayjs"]


def test_new_i18n_string_missing_in_json_locale(tmp_path):
    before = "export function greet() {\n  return t(\"Hello\");\n}\n"
    after = "export function greet() {\n  return t(\"Hello\") + t(\"Goodbye\");\n}\n"
    catalog = json.dumps({"Hello": "Ciao"})
    root = make_repo(tmp_path, {"src/greet.js": before, "locales/it.json": catalog, "locales/fr.json": json.dumps({"Hello": "Salut"})})
    report = detect_ripple(root, [change(root, "src/greet.js", before, after)])
    item = kinds(report)[I18N][0]
    assert item.subject == "Goodbye" and sorted(item.files) == ["locales/fr.json", "locales/it.json"]
    assert not item.blocking                                   # the project has no check of its catalogs
    # The project checks its catalogs (a test of the translations): a missing key is blocking
    (root / "tests").mkdir()
    (root / "tests" / "test_i18n.py").write_text("def test_catalogs_complete():\n    pass\n", encoding="utf-8")
    report = detect_ripple(root, [FileChange("src/greet.js", before, after)])
    assert kinds(report)[I18N][0].blocking
    # Key-style catalogs (nested): the new key is looked up by its dotted path
    root2 = tmp_path / "keyed"
    make_repo(root2, {"app/i18n/en.json": json.dumps({"home": {"title": "Home", "logout": "Log out"}}),
                      "app/view.js": "const a = t('home.title');\n"})
    report = detect_ripple(root2, [change(root2, "app/view.js", "const a = t('home.title');\n",
                                          "const a = t('home.title');\nconst b = t('home.logout');\nconst c = t('home.help');\n")])
    assert [item.subject for item in kinds(report)[I18N]] == ["home.help"]


def test_gettext_po_catalog(tmp_path):
    before = "from gettext import gettext as _\n\nprint(_('Welcome'))\n"
    after = before + "print(_('Bye now'))\n"
    root = make_repo(tmp_path, {"app.py": before, "locale/it/LC_MESSAGES/app.po": 'msgid "Welcome"\nmsgstr "Benvenuto"\n'})
    report = detect_ripple(root, [change(root, "app.py", before, after)])
    assert [item.subject for item in kinds(report)[I18N]] == ["Bye now"]


CALC_BEFORE = "def add(a, b):\n    return a + b\n\n\ndef _private(x):\n    return x\n"
TEST_CALC = "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"


def test_changed_public_function_without_test_changes(tmp_path):
    root = make_repo(tmp_path, {"calc.py": CALC_BEFORE, "tests/test_calc.py": TEST_CALC})
    body_change = CALC_BEFORE.replace("return a + b", "return int(a) + int(b)")
    report = detect_ripple(root, [change(root, "calc.py", CALC_BEFORE, body_change)])
    assert [(item.subject, item.files) for item in kinds(report)[TESTS]] == [("add", ["tests/test_calc.py"])]
    # Signature change, and a new public function nobody tests
    new = "def add(a, b, c=0):\n    return a + b + c\n\n\ndef sub(a, b):\n    return a - b\n"
    report = detect_ripple(root, [change(root, "calc.py", CALC_BEFORE, new)])
    texts = {item.subject: str(item.text) for item in kinds(report)[TESTS]}
    assert "signature of add changed" in texts["add"] and "sub" in texts
    # The turn updated the tests too: nothing pending
    report = detect_ripple(root, [FileChange("calc.py", CALC_BEFORE, new),
                                  change(root, "tests/test_calc.py", TEST_CALC,
                                         TEST_CALC + "\n\ndef test_sub():\n    from calc import sub\n    assert add(1, 2, 3) == 6 and sub(2, 1) == 1\n")])
    assert TESTS not in kinds(report)
    # Private helpers never count
    report = detect_ripple(root, [change(root, "calc.py", new, new.replace("def sub", "def _sub"))])
    assert not [item for item in report.items if item.subject in ("_private", "_sub")]


def _no_test_items(tmp_path, changes):
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests" / "test_other.py").write_text("def test_x():\n    assert 1\n", encoding="utf-8")
    return [i.subject for i in detect_ripple(tmp_path, changes).items if "has no test" in str(i.text)]


def test_moved_or_renamed_function_is_not_new(tmp_path):
    # Real cases: utils.py split into textkit/ (217 s of fix rounds), a function turned into Client.display_name (175 s)
    moved = [FileChange("utils.py", "def truncate(s, n):\n    return s[:n]\n\ndef chunked(x):\n    return [x]\n", None),
             FileChange("textkit/strings.py", None, "def truncate(s, n):\n    return s[:n].strip()\n"),
             FileChange("textkit/misc.py", None, "def chunked(x):\n    return [x]\n")]
    assert _no_test_items(tmp_path, moved) == []
    method = [FileChange("crm/card.py", "def display_name(c):\n    return c.name\n\ndef keep():\n    pass\n",
                         "def keep():\n    pass\n"),
              FileChange("crm/client.py", None, "class Client:\n    def display_name(self):\n        return self.name\n")]
    assert _no_test_items(tmp_path, method) == []
    renamed = [FileChange("geo.py", "def dist_km(a, b):\n    return abs(a - b)\n",
                          "def far_apart(a, b):\n    return abs(a - b)\n")]
    assert _no_test_items(tmp_path, renamed) == []


def test_a_really_new_function_still_needs_a_test(tmp_path):
    changes = [FileChange("geo.py", "def dist_km(a, b):\n    return abs(a - b)\n",
                          "def dist_km(a, b):\n    return abs(a - b)\n\ndef bearing(a, b):\n    return a / b\n"),
               FileChange("old.py", "def alpha():\n    return 1\n", "x = 1\n")]
    assert _no_test_items(tmp_path, changes) == ["bearing"]


def test_changelog_stubs_and_openapi(tmp_path):
    api_before = "from fastapi import APIRouter\nrouter = APIRouter()\n\n\n@router.get('/items')\ndef items():\n    return []\n"
    api_after = api_before + "\n\n@router.post('/items/import')\ndef import_items():\n    return []\n"
    root = make_repo(tmp_path, {"api.py": api_before, "api.pyi": "def items() -> list: ...\n",
                                "CHANGELOG.md": "# Changelog\n\n## Unreleased\n",
                                "openapi.json": json.dumps({"paths": {"/items": {"get": {}}}})})
    report = detect_ripple(root, [change(root, "api.py", api_before, api_after)])
    found = kinds(report)
    assert found[CHANGELOG][0].files == ["CHANGELOG.md"]
    assert found[SCHEMA] and {item.files[0] for item in found[SCHEMA]} == {"api.pyi", "openapi.json"}
    # Changelog updated in the turn: not reported
    report = detect_ripple(root, [FileChange("api.py", api_before, api_after),
                                  change(root, "CHANGELOG.md", "# Changelog\n\n## Unreleased\n",
                                         "# Changelog\n\n## Unreleased\n- import endpoint\n")])
    assert CHANGELOG not in kinds(report)


def test_ambiguous_doc_mentions_go_to_one_batched_judge(tmp_path):
    before = "def load(path):\n    return open(path).read()\n\n\ndef parse_config(text):\n    return text\n"
    after = "def read_text(path):\n    return open(path).read()\n\n\ndef parse_settings(text):\n    return text\n"
    root = make_repo(tmp_path, {"io_utils.py": before,
                                "docs/guide.md": "Call parse_config on the text.\n\nThe app will load your files at start.\n"})
    ambiguous = []
    report = detect_ripple(root, [change(root, "io_utils.py", before, after)], ambiguous)
    assert [item.subject for item in kinds(report)[DOCS]] == ["parse_config"]    # distinctive name: deterministic
    assert [item.subject for item, _ in ambiguous] == ["load"]                   # plain word: left to the judge
    questions = []

    async def ask(prompt):
        questions.append(prompt)
        return "1: NO"
    assert run(judge_ambiguous(ambiguous, ask)) == [] and len(questions) == 1
    assert "load" in questions[0] and "load your files" in questions[0]

    async def yes(prompt):
        return "1: YES"
    assert [item.subject for item in run(judge_ambiguous(ambiguous, yes))] == ["load"]
    assert run(judge_ambiguous(ambiguous, None)) == []                            # no judge: no false positive


def test_ripple_can_be_disabled_per_project(tmp_path):
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(ripple_check=True,
                                                                              ripple_disabled_projects=[])))
    assert ripple_enabled(services, tmp_path)
    services.settings.agent.ripple_disabled_projects = [str(tmp_path)]
    assert not ripple_enabled(services, tmp_path)
    services.settings.agent.ripple_disabled_projects = []
    (tmp_path / "CarlEgid.md").write_text("---\nripple: false\n---\n# Notes\n", encoding="utf-8")
    assert not ripple_enabled(services, tmp_path)
    (tmp_path / "CarlEgid.md").unlink()
    services.settings.agent.ripple_check = False
    assert not ripple_enabled(services, tmp_path)


def test_ripple_for_turn_reads_the_restore_point(tmp_path):
    root = make_repo(tmp_path / "proj", {"cli.py": CLI_AFTER, "README.md": README_OLD})

    class Checkpoints:
        def turn_changes(self, conversation_id):
            return [(root / "cli.py", CLI_BEFORE)]

    services = SimpleNamespace(checkpoints=Checkpoints(), settings=SimpleNamespace(agent=SimpleNamespace()),
                               conversations=SimpleNamespace(get_conversation=lambda cid: None))
    context = SimpleNamespace(services=services, project_root=root, code_root=root, conversation_id="c1")
    report = run(ripple_for_turn(context))
    assert report is not None and any(item.subject == "--verbose" for item in report.items)
    assert run(ripple_for_turn(SimpleNamespace(services=SimpleNamespace(), project_root=None, conversation_id="x"))) is None


# --------------------------------------------------------------------------- #
# Coordinator: ripple items sent once within the shared budget, listed in the card
# --------------------------------------------------------------------------- #

def test_ripple_items_are_sent_once_and_shown_in_the_card(tmp_path):
    from engine.agents.review.coordinator import finish_coding_turn, review_coding_turn
    from tests.unit.agents.review.test_review_layer import FakeLoop, FakeTranscript, fake_context

    pending = RippleReport([RippleItem(DEPENDENCIES, "requests", "New import requests is not declared in requirements.txt",
                                       ["requirements.txt"], blocking=True),
                            RippleItem(DOCS, "--verbose", "README.md still mentions --verbose", ["README.md"])])
    calls = []

    async def ripple_fn(context, ask=None):
        calls.append(1)
        return pending if len(calls) == 1 else RippleReport([pending.items[1]])   # the agent fixed the dependency

    async def clean_verify(*args, **kwargs):
        return []

    events = []

    async def emit(event):
        events.append(event)

    loop = FakeLoop()
    outcome = run(review_coding_turn(loop, fake_context(tmp_path), user_text="x", final_text="f", model_name="m",
                                     level="light", emit=emit, verify=clean_verify, diff_fn=lambda ctx: "+x",
                                     ripple_fn=ripple_fn))
    assert loop.runs == 1 and outcome.rounds == 1 and outcome.ripple_sent
    assert sum("These may need updating too" in note for note in loop.notes) == 1
    assert "(required) New import requests" in loop.notes[0]
    assert [item.subject for item in outcome.ripple.items] == ["--verbose"]      # checked again after the round

    # Through finish_coding_turn: the card lists the pending items (non-blocking: status not forced to issues)
    context = fake_context(tmp_path)
    calls.clear()
    loop = FakeLoop()
    loop.modified_files = [tmp_path / "cli.py"]
    outcome = run(finish_coding_turn(loop, context, transcript=FakeTranscript(context.services.conversations),
                                     user_text="x", final_text="f", model_name="m", level="light", emit=emit,
                                     modified=True, verify=clean_verify, diff_fn=lambda ctx: "+x", ripple_fn=ripple_fn))
    card = outcome.card
    assert card["ripple"] == [{**pending.items[1].to_dict(True)}]
    assert card["ripple"][0]["sent_to_agent"] is True and card["ripple"][0]["kind"] == DOCS

    # A blocking item still open at the end (no budget left): the card says "issues"
    async def always_blocking(context, ask=None):
        return RippleReport([pending.items[0]])
    loop = FakeLoop()
    loop.modified_files = [tmp_path / "app.py"]
    outcome = run(finish_coding_turn(loop, context, transcript=FakeTranscript(context.services.conversations),
                                     user_text="x", final_text="f", model_name="m", level="light", emit=emit,
                                     modified=False, ripple_fn=always_blocking))
    assert loop.runs == 0 and outcome.card["status"] == "issues" and outcome.card["ripple"][0]["blocking"]


# --------------------------------------------------------------------------- #
# MULTI-TURN: effort "auto" through the real chat runner (fake model)
# --------------------------------------------------------------------------- #

def test_multi_turn_auto_effort_through_the_chat_runner(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, offline_runner, write_call

    runner, fake = offline_runner(services)
    usage = []
    services.usage = SimpleNamespace(record_turn=lambda *args: usage.append(args))

    async def scenario():
        # Turn 1: a trivial question -> fast
        fake.scripts = [{"message": {"content": "Ciao! Come posso aiutarti?"}, "done": True}]
        first = ChatTurnRequest(conversation_id=None, message="ciao", model=MODEL, language="it", effort="auto")
        events1 = await drain(runner.stream_turn(first))
        conversation_id = events1[0]["conversation"]["id"]
        # Turn 2: a coding request in the same chat -> at least normal, files changed, verification card
        fake.scripts = [write_call("calc.py", "def safe_div(a, b):\n    return None if b == 0 else a / b\n"),
                        {"message": {"content": "Done: safe_div added to calc.py."}, "done": True}]
        second = ChatTurnRequest(conversation_id=conversation_id, message="Add a safe_div function to calc.py that "
                                 "returns None when the divisor is zero", model=MODEL, language="it", effort="auto",
                                 verification="light")
        events2 = await drain(runner.stream_turn(second))
        # Turn 3: explicit effort in the same chat: untouched
        fake.scripts = [{"message": {"content": "Yes."}, "done": True}]
        third = ChatTurnRequest(conversation_id=conversation_id, message="Is it done?", model=MODEL, language="it",
                                effort="deep")
        events3 = await drain(runner.stream_turn(third))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id, (first, second, third), (events1, events2, events3)

    conversation_id, requests, all_events = asyncio.run(scenario())
    for events in all_events:
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    statuses = [[e.get("key") or e.get("text") for e in events if e["type"] == "status"] for events in all_events]
    assert "Auto: fast effort — greeting or short reply" in statuses[0]
    assert any(str(s).startswith("Auto: normal effort") for s in statuses[1])
    assert not any(str(s).startswith("Auto:") for s in statuses[2])
    assert [r.effort for r in requests] == ["fast", "normal", "deep"]
    assert [row[-1] for row in usage] == ["fast", "normal", "deep"]             # usage statistics: the resolved effort

    # The decisions are stored with the turn statistics of each answer (read back by the next turn)
    messages = services.conversations.list_messages(conversation_id)
    decisions = [((m.get("stats") or {}).get("turn") or {}).get("effort") for m in messages
                 if m["role"] == "assistant" and ((m.get("stats") or {}).get("turn"))]
    auto = [d for d in decisions if d]
    assert [d["effort"] for d in auto] == ["fast", "normal"] and auto[1]["coding"] is True
    assert history_features(messages)["previous"]["effort"] == "normal"
    cards = [a for m in messages for a in (m.get("attachments") or []) if a.get("kind") == "verification"]
    assert cards and isinstance(cards[0]["ripple"], list)                        # the card carries the ripple rows
    # The second turn saw the first one (history conversion with stats and cards works)
    user_texts = [m["content"] for m in fake.calls[-1] if m["role"] == "user"]
    assert any("ciao" in str(text) for text in user_texts)


def test_a_new_multi_module_program_gets_deep_effort_a_plan_and_verification():
    """Live 2026-11-06 (FACE_TAG): building a whole modular program with a separate GUI scored 0 (normal effort)."""
    from engine.agents.strategy.difficulty import estimate_difficulty

    text = ("INIZIA AD IMPLEMENTARE UN PROGRAMMA SCRITTO SECONDO LE BEST PRACTICIES MODULARE SCALABILE MANUTENIBILE "
            "deve poter taggare la faccia di una persona da una webcam crea anche l'intefaccia grafica")
    decision = estimate_difficulty(text, project_files=3)
    assert decision.effort == "deep" and decision.suggest_plan and decision.verification == "thorough"
    assert estimate_difficulty("build a modular app from scratch with a web GUI", project_files=3).effort == "deep"
    for small in ("crea uno script che rinomina i file", "implementa la funzione parse_date",
                  "scrivi un programma che stampa ciao", "rendi il codice più modulare", "aggiungi un test modulare"):
        decision = estimate_difficulty(small, project_files=3)
        assert decision.effort == "normal" and not decision.suggest_plan, small
