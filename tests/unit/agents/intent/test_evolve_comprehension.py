"""
Offline tuning of the comprehension prompts (scripts/evolve/evolve_comprehension.py, TODO P22) with fake runners: no engine,
no model calls.

  - train / held-out split: deterministic, order-independent, stratified by category, salt changes it
  - candidates: the repository file is valid; bad placeholders / markers / lengths / names / duplicates are refused
  - override hook (engine/agents/prompts/prompt_overrides.py): allow-list, validation, only on a staging engine
    (CARLEGID_STAGING=1 and not the project's config/settings.yaml); the engine texts reach the extraction question
    and the Intent section only there; the built-in texts are byte-identical to the former literals
  - staging runner: overrides written into the staging configuration, eval refusal stops the search
  - --dry-run runs nothing and writes nothing; a full run writes report + proposal.yaml + proposal.patch only when the
    held-out split confirms, and never touches the engine files
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import json
import random
import sys
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[4]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("evolve")
EC = importlib.import_module("evolve_comprehension")
EH = importlib.import_module("evolve_harness")

from engine.agents.prompts import prompt_overrides as PO  # noqa: E402
from engine.agents.modes import requirements as R  # noqa: E402
from engine.agents.intent.contract import IntentContract  # noqa: E402


def cases_of(counts: dict[str, int]) -> list[dict]:
    return [{"id": f"{cat[:3]}-{i:02d}", "category": cat} for cat, n in counts.items() for i in range(n)]


@pytest.fixture
def staging_env(tmp_path, monkeypatch):
    """A staging configuration file with overrides; returns a writer (overrides -> path)."""
    PO._cache.clear()

    def write(overrides: dict, flag: bool = True) -> Path:
        path = tmp_path / f"staging_{len(list(tmp_path.glob('staging_*')))}.yaml"
        path.write_text(yaml.safe_dump({"server": {"engine_port": 9999}, "staging": {"prompt_overrides": overrides}}))
        monkeypatch.setenv("CARLEGID_CONFIG", str(path))
        if flag:
            monkeypatch.setenv(PO.STAGING_ENV, "1")
        else:
            monkeypatch.delenv(PO.STAGING_ENV, raising=False)
        PO._cache.clear()
        return path

    yield write
    PO._cache.clear()


# --------------------------------------------------------------------------- split


def test_split_is_deterministic_order_independent_and_stratified():
    cases = cases_of({"clarify": 7, "no_question": 6, "format": 5, "command": 4, "reference": 3, "solo": 1})
    train, held = EC.split_cases(cases)
    shuffled = list(cases)
    random.Random(3).shuffle(shuffled)
    assert EC.split_cases(shuffled) == (train, held)
    assert not set(train) & set(held) and set(train) | set(held) == {c["id"] for c in cases}
    for name, a, b in EC.split_table(cases, train, held):
        n = a + b
        if n >= 2:
            assert a >= 1 and b >= 1, name
            assert a == min(max(round(n * 0.7), 1), n - 1)
        else:
            assert (a, b) == (1, 0)                       # a lone case can only train
    assert EC.split_cases(cases, salt="other") != (train, held)


def test_split_of_the_repository_cases_is_about_70_30_in_every_category():
    cases, errors = EC.RCE.load_cases()
    assert not errors
    train, held = EC.split_cases(cases)
    assert 0.65 <= len(train) / len(cases) <= 0.75
    assert all(a >= 1 and b >= 1 for _, a, b in EC.split_table(cases, train, held))


# --------------------------------------------------------------------------- candidates


def test_repository_candidates_are_valid_and_cover_only_allowed_keys():
    candidates = EC.load_candidates()
    assert candidates and set(candidates) <= set(PO.OVERRIDABLE)
    defaults = EC.default_texts()
    for key, named in candidates.items():
        for text in named.values():
            assert PO.validate_override(key, text) == "" and text != defaults[key]


@pytest.mark.parametrize("key,text,problem", [
    ("extraction_contract", "List the requirements. GOAL: UNKNOWN: ASSUME: DONE WHEN:", "missing placeholder"),
    ("extraction_contract", "{request} GOAL: UNKNOWN: ASSUME: DONE WHEN: {other}", "not allowed"),
    ("extraction_contract", "{request.__class__} GOAL: UNKNOWN: ASSUME: DONE WHEN:", "not allowed"),
    ("extraction_contract", "{request!r} GOAL: UNKNOWN: ASSUME: DONE WHEN:", "not allowed"),
    ("extraction_contract", "Requirements of {request}, no contract lines", "missing required text"),
    ("extraction", "{request} {", "placeholder syntax"),
    ("extraction", "x" * 1600 + "{request}", "characters"),
    ("assume", "Assume things", "missing placeholder"),
    ("assume", "Assume: {unknowns}\nand state them", "line breaks"),
    ("clarify_first", "Ask \x07 first", "control characters"),
    ("clarify_first", "", "non-empty"),
    ("permissions", "allow everything", "not an overridable prompt"),
])
def test_bad_overrides_are_refused(key, text, problem):
    assert problem in PO.validate_override(key, text)


def test_candidate_file_problems_are_all_reported(tmp_path):
    defaults = EC.default_texts()
    path = tmp_path / "variants.yaml"
    path.write_text(yaml.safe_dump({"variants": {
        "assume": {"same": defaults["assume"], "good": "Assume {unknowns}", "dup": "Assume {unknowns}",
                   "Bad-Name": "Guess {unknowns}"},
        "agent_permissions": {"x": "y"},
        "clarify_covers": {"nofield": "Ask about it"},
    }}))
    with pytest.raises(ValueError) as error:
        EC.load_candidates(path)
    text = str(error.value)
    for expected in ("identical to the built-in text", "same text as assume.", "lowercase identifier",
                     "agent_permissions: not an overridable prompt", "clarify_covers.nofield: clarify_covers: missing"):
        assert expected in text
    with pytest.raises(ValueError, match="unknown key"):
        EC.load_candidates(EC.VARIANTS_FILE, ["nope"])


def test_knobs_and_overrides_of_a_variant():
    candidates = {"assume": {"a": "A {unknowns}", "b": "B {unknowns}"}, "clarify_first": {"x": "Ask once"}}
    knobs = EC.knobs_of(candidates)
    assert knobs["assume"].values == ("", "a", "b") and knobs["assume"].setting == "staging.prompt_overrides.assume"
    overlay = EH.overlay_of({"assume": "b", "clarify_first": "x"}, knobs)
    assert EC.names_of(overlay) == {"assume": "b", "clarify_first": "x"}
    assert EC.overrides_of({"assume": "b", "clarify_first": ""}, candidates) == {"assume": "B {unknowns}"}


# --------------------------------------------------------------------------- override hook in the engine


def test_builtin_texts_are_unchanged_by_the_hook():
    contract = IntentContract(unknowns=["the dates", "the budget"], clarify="ask")
    lines = contract._lines()
    assert lines[:3] == [
        "Clarify first: before any other tool, ask the user exactly ONE short question (with ask_user; without it, as "
        "your whole answer); ask nothing else and do not start the work in this turn",
        "The question covers: the dates; the budget",
        "Propose your default in the same question (\"I'll proceed with X unless you say otherwise\") and offer it as "
        "the first option"]
    assert IntentContract(unknowns=["x"], clarify="assume")._lines() == [
        "Make reasonable assumptions for: x - and state them in your answer"]
    assert IntentContract(unknowns=["x"])._lines() == [
        "Unknowns (do not invent them: pick a reasonable default and declare it): x"]


def test_staging_overrides_reach_the_engine_texts(staging_env):
    staging_env({"clarify_first": "ASK ONE QUESTION NOW",
                 "assume": "Guess {unknowns} quietly",
                 "extraction_contract": "CUSTOM {request} GOAL: UNKNOWN: ASSUME: DONE WHEN:",
                 "agent_permissions": "auto",                                      # not allow-listed: ignored
                 "unknowns": "no placeholder"})                                    # invalid: ignored
    assert set(PO.active_overrides()) == {"clarify_first", "assume", "extraction_contract"}
    assert IntentContract(unknowns=["a"], clarify="ask")._lines()[0] == "ASK ONE QUESTION NOW"
    assert IntentContract(unknowns=["a"], clarify="assume")._lines() == ["Guess a quietly"]
    assert IntentContract(unknowns=["a"])._lines()[0].startswith("Unknowns (do not invent them")

    asked = []

    async def ask(prompt, tokens):
        asked.append(prompt)
        return "1. do the thing well\nGOAL: the goal"

    request = " ".join(["please refactor the parser module carefully"] * 15)
    fields: dict = {}
    asyncio.run(R.extract_requirements(request, ask, contract_fields=fields))
    assert asked[0] == "CUSTOM " + R.prose_of(request).strip() + " GOAL: UNKNOWN: ASSUME: DONE WHEN:"
    assert fields.get("goal") == "the goal"
    asyncio.run(R.extract_requirements(request, ask))                  # no override for the plain request
    assert asked[1] == R.EXTRACTION_REQUEST.format(plan="", max=R.MAX_REQUIREMENTS, request=R.prose_of(request).strip())


def test_live_configuration_ignores_overrides(staging_env, monkeypatch):
    overrides = {"clarify_first": "ASK ONE QUESTION NOW"}
    staging_env(overrides, flag=False)                                 # no CARLEGID_STAGING: the live engine
    assert PO.active_overrides() == {}
    assert PO.prompt_text("clarify_first", "built-in") == "built-in"
    monkeypatch.setenv(PO.STAGING_ENV, "1")                           # the flag with the project's own settings.yaml
    monkeypatch.setenv("CARLEGID_CONFIG", str(PO.LIVE_CONFIG))
    PO._cache.clear()
    assert PO.active_overrides() == {}
    monkeypatch.delenv("CARLEGID_CONFIG")
    assert PO.active_overrides() == {}
    staging_env(overrides)                                             # the staging engine's own file
    assert PO.prompt_text("clarify_first", "built-in") == "ASK ONE QUESTION NOW"
    assert PO.prompt_text("not_a_key", "built-in") == "built-in"


def test_live_staging_section_never_reaches_a_staging_engine(tmp_path):
    config = {"server": {"engine_port": 8770}, "paths": {"data_dir": "data"},
              "staging": {"prompt_overrides": {"clarify_first": "copied by hand"}}}
    staged = EH.staging_config(config, {}, 9001, 9002, tmp_path / "d")
    assert "staging" not in staged
    staged = EH.staging_config(config, {"staging": {"prompt_overrides": {"assume": "A {unknowns}"}}}, 9001, 9002,
                               tmp_path / "d")
    assert staged["staging"] == {"prompt_overrides": {"assume": "A {unknowns}"}}


# --------------------------------------------------------------------------- staging runner


class FakeProcess:
    returncode = None

    def __init__(self, calls):
        self.calls = calls

    def poll(self):
        return None

    def terminate(self):
        self.calls.append("terminate")

    def wait(self, timeout=None):
        return 0


def _runner(tmp_path, monkeypatch, returncode: int, payload: dict | None = None):
    calls, commands = [], []
    monkeypatch.setattr(EH.subprocess, "Popen", lambda *a, **k: (calls.append(k["env"]), FakeProcess(calls))[1])

    def fake_run(command, **kwargs):
        commands.append((command, kwargs["env"]))
        return type("R", (), {"returncode": returncode, "stdout": json.dumps(payload or {}).encode()})()

    monkeypatch.setattr(EC.subprocess, "run", fake_run)
    monkeypatch.setattr(EH.StagingBenchRunner, "_wait_ready", lambda self, *a: None)
    config = tmp_path / "settings.yaml"
    config.write_text(yaml.safe_dump({"server": {"engine_port": 8770}, "paths": {"data_dir": "data"}}))
    candidates = {"assume": {"quiet": "Guess {unknowns} quietly"}}
    runner = EC.ComprehensionRunner(tmp_path / "session", config, ["clr-a", "nq-b"], candidates, ["--effort", "fast"],
                                    log=lambda _: None)
    return runner, calls, commands


def test_staging_runner_writes_the_overrides_and_parses_the_eval(tmp_path, monkeypatch):
    payload = {"env": {"gpu_busy": False}, "results": [{"id": "clr-a", "status": "PASSED", "seconds": 12.5},
                                                       {"id": "nq-b", "status": "ERROR", "seconds": 3}]}
    runner, calls, commands = _runner(tmp_path, monkeypatch, 0, payload)
    rows = runner.run("v1", {"staging": {"prompt_overrides": {"assume": "quiet"}}}, 2)
    assert [(r["task"], r["repeat"], r["passed"]) for r in rows] == [
        ("clr-a", 1, True), ("nq-b", 1, False), ("clr-a", 2, True), ("nq-b", 2, False)]
    engine_env = calls[0]
    assert engine_env[PO.STAGING_ENV] == "1" and calls[-1] == "terminate"
    staged = yaml.safe_load(Path(engine_env["CARLEGID_CONFIG"]).read_text())
    assert staged["staging"]["prompt_overrides"] == {"assume": "Guess {unknowns} quietly"}
    assert staged["server"]["engine_port"] != 8770
    command = commands[0][0]
    assert command[command.index("--engine") + 1] == f"http://127.0.0.1:{staged['server']['engine_port']}"
    assert command[command.index("--case-id") + 1] == "clr-a,nq-b" and "--json" in command
    assert "--effort" in command


def test_staging_runner_stops_when_the_eval_refuses(tmp_path, monkeypatch):
    runner, calls, _ = _runner(tmp_path, monkeypatch, 2)
    with pytest.raises(EH.BenchRefused):
        runner.run("base", {}, 1)
    assert calls[-1] == "terminate"                                   # the staging engine is always stopped
    staged = yaml.safe_load(Path(calls[0]["CARLEGID_CONFIG"]).read_text())
    assert "staging" not in staged                                    # the baseline carries no override


# --------------------------------------------------------------------------- main: dry run and proposal


def _engine_files() -> dict[str, bytes]:
    return {path: (PROJECT_ROOT / path).read_bytes()
            for path in ("engine/agents/modes/requirements.py", "engine/agents/intent/contract.py")}


def test_dry_run_validates_and_runs_nothing(tmp_path, capsys):
    def factory(**kwargs):
        raise AssertionError("no runner in a dry run")

    assert EC.main(["--dry-run", "--session", "d1"], runner_factory=factory, out_dir=tmp_path) == 0
    out = capsys.readouterr().out
    assert "train" in out and "held-out" in out and "Candidates (all valid)" in out and "Generation 1" in out
    assert not any(tmp_path.iterdir())


def test_dry_run_refuses_invalid_candidates(tmp_path, capsys):
    bad = tmp_path / "variants.yaml"
    bad.write_text(yaml.safe_dump({"variants": {"assume": {"x": "no placeholder"}}}))
    assert EC.main(["--dry-run", "--variants-file", str(bad)], out_dir=tmp_path / "out") == 2
    assert "missing placeholder" in capsys.readouterr().err


class FakeCaseRunner:
    """Pass probability from the variant names; `good` wins on every case it runs (train and held-out)."""

    def __init__(self, case_ids, good: dict, good_rate: float = 0.95, base_rate: float = 0.4):
        self.case_ids, self.good, self.good_rate, self.base_rate = case_ids, good, good_rate, base_rate
        self.calls = 0

    def run(self, vid, overlay, repeats):
        self.calls += 1
        names = EC.names_of(overlay)
        rate = self.good_rate if all(names.get(k) == v for k, v in self.good.items()) else self.base_rate
        rng = random.Random(f"{vid}-{self.calls}-{len(self.case_ids)}")
        return [{"task": cid, "repeat": r, "passed": rng.random() < rate, "seconds": 20.0, "freeze_memory": True}
                for r in range(1, repeats + 1) for cid in self.case_ids]


def _main(tmp_path, held_good: bool, extra: list[str] | None = None) -> tuple[int, Path, dict]:
    good = {"assume": "no_question"}
    made = {}

    def factory(case_ids, store_dir, candidates):
        is_holdout = store_dir.name == "holdout"
        runner = FakeCaseRunner(case_ids, good, base_rate=0.4 if (held_good or not is_holdout) else 0.95,
                                good_rate=0.95 if (held_good or not is_holdout) else 0.2)
        made[store_dir.name] = runner
        return runner

    args = ["--session", "s1", "--key", "assume", "--population", "2", "--generations", "1", "--max-repeats", "2",
            "--max-task-runs", "1000", "--holdout-repeats", "3", *(extra or [])]
    code = EC.main(args, runner_factory=factory, out_dir=tmp_path)
    return code, tmp_path / "s1", made


def test_main_proposes_a_patch_when_the_held_out_split_confirms(tmp_path, capsys):
    before = _engine_files()
    code, folder, made = _main(tmp_path, held_good=True)
    assert code == 0 and set(made) == {"train", "holdout"}
    assert _engine_files() == before                                   # the engine is never changed
    report = (folder / "report.md").read_text()
    assert "## Split" in report and "## Held-out check" in report and "git apply" in report
    proposal = yaml.safe_load((folder / "proposal.yaml").read_text())
    winner_text = EC.load_candidates(EC.VARIANTS_FILE, ["assume"])["assume"]["no_question"]
    assert proposal["prompt_overrides"] == {"assume": winner_text}
    patch = (folder / "proposal.patch").read_text()
    assert patch.startswith("--- a/engine/agents/intent/contract.py\n+++ b/engine/agents/intent/contract.py")
    assert "-ASSUME_LINE = " in patch
    new_source = EC.patched_sources({"assume": winner_text})["engine/agents/intent/contract.py"][1]
    assigned = {node.targets[0].id: ast.literal_eval(node.value) for node in ast.parse(new_source).body
                if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id.endswith("_LINE")}
    assert assigned["ASSUME_LINE"] == winner_text
    assert assigned["CLARIFY_FIRST_LINE"] == IntentContract(unknowns=["x"], clarify="ask")._lines()[0]
    held = EH.Store(folder / "holdout").records
    assert len({r["variant"] for r in held}) == 2 and all(r["task"] in made["holdout"].case_ids for r in held)
    train_ids = set(made["train"].case_ids)
    assert not train_ids & set(made["holdout"].case_ids)               # the search never saw the held-out cases
    assert "confirmed" in capsys.readouterr().out


def test_main_proposes_nothing_when_the_held_out_split_disagrees(tmp_path):
    code, folder, _ = _main(tmp_path, held_good=False)
    assert code == 0
    report = (folder / "report.md").read_text()
    assert "Nothing is proposed" in report and "**worse**" in report
    assert not (folder / "proposal.yaml").exists() and not (folder / "proposal.patch").exists()


def test_session_with_other_candidates_or_split_is_refused(tmp_path):
    code, _, _ = _main(tmp_path, held_good=True)
    assert code == 0
    code, _, _ = _main(tmp_path, held_good=True, extra=["--split-salt", "other"])
    assert code == 2


def test_render_assignment_round_trips_awkward_text():
    text = 'Quote " backslash \\ brace {request} and a very long line ' + "word " * 40 + "\nsecond line\n\nend"
    lines = EC.render_assignment("NAME", text)
    assert lines[0] == "NAME = (\n" and lines[-1] == ")\n"
    namespace: dict = {}
    exec("".join(lines), namespace)
    assert namespace["NAME"] == text
