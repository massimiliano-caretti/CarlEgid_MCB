"""
LAB-3 property checks (engine/coding/verification/properties/): extraction rules, the zero-cost path, target
resolution, run_for_turn (gate, cache, evidence), the review coordinator's fix round, the claim check, the proof
block, the requirements checklist and the specs a turn reads. The probe runs in a plain subprocess of this Python (the
sandbox runner is replaced); no model, no network.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import intent_checks
from engine.coding.verification.properties import extract, results, run, sources, targets
from engine.coding.verification.properties.results import FAILED, NOT_RUN, PASSED, PropertyCheck

WRONG = ("from datetime import datetime, timezone\n\n\ndef to_utc(moments: list[datetime]) -> list[datetime]:\n"
         "    return [m if m.tzinfo else m.replace(tzinfo=timezone.utc) for m in moments]\n")
RIGHT = WRONG.replace("[m if m.tzinfo else m.replace(tzinfo=timezone.utc) for m in moments]",
                      "[m.astimezone(timezone.utc) if m.tzinfo else m.replace(tzinfo=timezone.utc) for m in moments]")
REQUEST = "Fix `to_utc`: every returned date must be in UTC."


def kinds(text: str) -> list[str]:
    return [r.kind for r in extract.requirements([("request", text)])]


async def local_runner(command: str, cwd: Path, timeout: float):
    process = await asyncio.create_subprocess_shell(command, cwd=cwd, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
    output, _ = await asyncio.wait_for(process.communicate(), timeout)
    return process.returncode, output.decode("utf-8", "replace"), ""


class CountingRunner:
    def __init__(self):
        self.calls = 0

    async def __call__(self, command, cwd, timeout):
        self.calls += 1
        return await local_runner(command, cwd, timeout)


def make_project(tmp_path: Path, text: str = WRONG) -> Path:
    root = tmp_path / "proj"
    (root / "app").mkdir(parents=True, exist_ok=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "dates.py").write_text(text)
    return root


def make_session(root: Path, original: str | None = WRONG):
    from engine.coding.verification.evidence import EvidenceLog
    return SimpleNamespace(originals=lambda: {root / "app" / "dates.py": original}, evidence=EvidenceLog(),
                           generation=1, fix_rounds=0, python=sys.executable)


def make_context(tmp_path: Path, root: Path, on: bool = True):
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    agent = SimpleNamespace(property_checks=on, property_checks_max_s=60.0, python_executable=sys.executable)
    return SimpleNamespace(project_root=root, code_root=root, workspace=workspace, conversation_id="c1",
                           services=SimpleNamespace(settings=SimpleNamespace(agent=agent)))


class Loop:
    def __init__(self, request: str, verification=None):
        self.echo_request, self.verification = request, verification
        self.intent, self.requirements, self.closed_by_system = None, None, False
        self.tool_log, self.tool_outputs, self.edit_log_indexes, self.modified_files = [], [], set(), []
        self.notes, self.runs, self.on_run = [], 0, None
        self.output_tokens, self.eval_seconds = 0, 0.0

    def add_note(self, text):
        self.notes.append(text)

    async def run(self):
        self.runs += 1
        if self.on_run:
            self.on_run(self)
        return f"final {self.runs}"


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, expected", [
    ("Every returned timestamp must be UTC.", ["utc"]),
    ("Ogni data restituita deve essere in UTC.", ["utc"]),
    ("The list must be sorted by price in descending order.", ["sorted"]),
    ("La funzione restituisce una lista ordinata per data.", ["sorted", "returns_type"]),
    ("It must not crash on very large inputs.", ["no_exception"]),
    ("Il risultato deve essere al massimo 10.", ["range"]),
    ("Must be deterministic: same input gives the same output.", ["deterministic"]),
    ("Elle doit renvoyer une liste triée sans doublons.", ["sorted", "unique", "returns_type"]),
    ("Debe devolver fechas en formato ISO 8601.", ["iso_date"]),
])
def test_requirements_of_many_kinds_and_languages(text, expected):
    assert kinds(text) == expected


@pytest.mark.parametrize("text", [
    "The results should not be sorted.",               # negated
    "Is the output sorted by date?",                   # a question
    "The test suite must run in under 5 s.",           # about the suite, not a function
    "The percentage change may be negative.",          # a change in percent has no 0-100 bound
    "It raises ValueError.",                           # for which inputs? not said: nothing made up
    "Non deve essere in UTC.",                         # negated (Italian)
    "Please fix the login page and update the README.",
])
def test_no_requirement_is_made_up(text):
    assert kinds(text) == []


def test_parameters_are_read():
    [sort] = extract.requirements([("request", "Return the events sorted by `day`, newest first.")])
    assert sort.options == {"descending": True, "key": "day"}
    [perf] = extract.requirements([("request", "`dedupe` must run in under 0.5 s for 2k items.")])
    assert perf.options == {"seconds": 0.5, "size": 2000} and perf.names == ("dedupe",)
    [raises] = extract.requirements([("request", "`parse` must raise ValueError for malformed JSON.")])
    assert raises.options == {"exception": "ValueError", "family": "json", "input_class": "invalid"}
    [length] = extract.requirements([("request", "Restituisce al massimo 5 risultati.")])
    assert length.options == {"high": 5, "target": "length"}


def test_the_detector_costs_microseconds_on_a_normal_turn():
    text = ("Please fix the bug in the login page where users get logged out after a refresh, and update the "
            "README with the new environment variable. Thanks!")
    assert not extract.has_cue(text)
    rounds = 2000
    started = time.perf_counter()
    for _ in range(rounds):
        extract.has_cue(text)
    per_call_us = (time.perf_counter() - started) / rounds * 1e6
    assert per_call_us < 200, per_call_us                  # ~7 us measured; generous for a loaded machine


# --------------------------------------------------------------------------- #
# Targets
# --------------------------------------------------------------------------- #

def functions_of(tmp_path, text, original=None, name="m.py"):
    (tmp_path / name).write_text(text)
    return targets.changed_functions(tmp_path, [(name, original)])


def test_target_resolution(tmp_path):
    two = functions_of(tmp_path, "def load_events(x: int):\n    return x\n\n\ndef parse_price(x: int):\n    return x\n")
    utc = extract.requirements([("request", "Every returned date must be in UTC.")])
    events = extract.requirements([("request", "The events returned must always be in UTC.")])
    [row] = targets.plan(events, two)
    assert row.function.name == "load_events" and row.how == targets.WORDS and not row.blocking
    [row] = targets.plan(utc, two)
    assert row.reason == targets.AMBIGUOUS
    one = functions_of(tmp_path, "def _helper(x):\n    return x\n\n\ndef convert(x: int):\n    return x\n", name="o.py")
    [row] = targets.plan(utc, one)
    assert row.function.name == "convert" and row.how == targets.SOLE and row.blocking
    spec = extract.requirements([("spec:SPEC.md", "Every returned date must be in UTC.")])
    assert [r.reason for r in targets.plan(spec, one)] == [targets.NO_FUNCTION]      # a spec must name the function
    trip = extract.requirements([("request", "`encode_x` must round-trip.")])
    [row] = targets.plan(trip, functions_of(tmp_path, "def encode_x(s: str):\n    return s\n", name="r.py"))
    assert row.reason == targets.NO_PARTNER
    assert targets.other_languages([("web/app.ts", "")]) and not targets.other_languages([("a.py", "")])
    unchanged = functions_of(tmp_path, "def same(x: int):\n    return x\n", "def same(x: int):\n    return x\n", "u.py")
    assert [r.reason for r in targets.plan(utc, unchanged)] == [targets.NO_FUNCTION]


# --------------------------------------------------------------------------- #
# run_for_turn
# --------------------------------------------------------------------------- #

def test_zero_cost_paths(tmp_path, monkeypatch):
    def boom(context):
        raise AssertionError("no run expected")
    monkeypatch.setattr(intent_checks, "sandbox_runner", boom)
    root = make_project(tmp_path)
    loop = Loop("Please tidy up the module.", make_session(root))
    assert asyncio.run(run.run_for_turn(loop, make_context(tmp_path, root))) == []
    loop = Loop(REQUEST, make_session(root))
    assert asyncio.run(run.run_for_turn(loop, make_context(tmp_path, root, on=False))) == []
    assert asyncio.run(run.run_for_turn(loop, make_context(tmp_path, None))) == []


def test_run_for_turn_catches_records_and_caches(tmp_path, monkeypatch):
    root = make_project(tmp_path)
    runner = CountingRunner()
    monkeypatch.setattr(intent_checks, "sandbox_runner", lambda context: runner)
    session = make_session(root)
    loop = Loop(REQUEST, session)
    [check] = asyncio.run(run.run_for_turn(loop, make_context(tmp_path, root)))
    assert check.status == FAILED and check.blocking and check.function == "app.dates.to_utc"
    assert "not UTC" in check.detail and check.counterexample
    assert check.finding().category == results.CATEGORY and check.row(1)["status"] == "unmet"
    [record] = session.evidence.runs(kind="property")
    assert record.failed == ["app.dates.to_utc::utc"] and record.exit_code == 1
    asyncio.run(run.run_for_turn(loop, make_context(tmp_path, root)))
    assert runner.calls == 1                                   # nothing happened in between: cached
    (root / "app" / "dates.py").write_text(RIGHT)
    loop.edit_log_indexes.add(0)
    [check] = asyncio.run(run.run_for_turn(loop, make_context(tmp_path, root)))
    assert runner.calls == 2 and check.status == PASSED and check.proven
    assert not list((tmp_path / "ws").rglob("probe.py"))     # the work folder is removed


def test_no_sandbox_means_not_checked(tmp_path, monkeypatch):
    async def refuse(command, cwd, timeout):
        raise intent_checks.SandboxUnavailable()
    monkeypatch.setattr(intent_checks, "sandbox_runner", lambda context: refuse)
    root = make_project(tmp_path)
    [check] = asyncio.run(run.run_for_turn(Loop(REQUEST, make_session(root)), make_context(tmp_path, root)))
    assert check.status == NOT_RUN and "no sandbox isolation" in str(check.reason)
    assert check.finding() is None and check.row(1)["status"] == "unchecked"


def test_marker_is_the_probes():
    assert f'RESULT_MARKER = "{run.RESULT_MARKER}"' in (Path(run.__file__).parent / "probe_script.py").read_text()


# --------------------------------------------------------------------------- #
# Review layer: fix round, claims, proof, requirements
# --------------------------------------------------------------------------- #

def test_a_failed_property_goes_back_to_the_model_once(services, tmp_path, monkeypatch):
    from engine.agents.review.coordinator import review_coding_turn

    root = make_project(tmp_path)
    monkeypatch.setattr(intent_checks, "sandbox_runner", lambda context: local_runner)
    loop = Loop(REQUEST, SimpleNamespace(originals=lambda: {root / "app" / "dates.py": WRONG}, evidence=None,
                                         generation=1, fix_rounds=0, python=sys.executable))
    loop.on_run = lambda lp: ((root / "app" / "dates.py").write_text(RIGHT), lp.tool_log.append(("edit_file", True)),
                              lp.edit_log_indexes.add(len(lp.tool_log) - 1))
    context = make_context(tmp_path, root)
    context.services = SimpleNamespace(conversations=SimpleNamespace(list_messages=lambda cid: [],
                                                                     append_attachment=lambda *a: None),
                                       working_memory=SimpleNamespace(get=lambda cid: ""), settings=services.settings)
    context.code_root, context.computer_access, context.restricted, context.effort = root, True, False, "normal"
    services.settings.agent.python_executable = sys.executable

    async def emit(event):
        pass

    async def clean_verify(*args, **kwargs):
        return []
    outcome = asyncio.run(review_coding_turn(loop, context, user_text=REQUEST, final_text="f", model_name="m",
                                             level="light", emit=emit, verify=clean_verify, diff_fn=lambda c: "+x"))
    assert outcome.rounds == 1 and loop.runs == 1
    assert "does not hold when app.dates.to_utc runs" in loop.notes[0] and "This was run" in loop.notes[0]
    assert loop.notes[0].count("to_utc") >= 1 and loop.notes[0].count("[high]") == 0      # not listed twice
    assert [c.status for c in results.checks_of(loop)] == [PASSED]


def test_claims_and_evidence():
    from engine.agents.review.claims import check_claims, claims_state
    from engine.agents.review.evidence_port import TestRun, TurnEvidence

    failed = PropertyCheck("every date is UTC", "utc", "app.dates.to_utc", FAILED, "x", True, detail="not UTC")
    proven = PropertyCheck("sorted by day", "sorted", "app.ev.latest", PASSED, "y", before="fail")
    evidence = TurnEvidence(edits=1, test_runs=[TestRun(ok=True, passed=3, after_last_edit=True)],
                            red_green=[{"test": "tests/test_a.py::test_x", "status": "proven"}])
    intent_checks.annotate_evidence(evidence, [failed, proven])
    assert evidence.property_failures == ["every date is UTC (app.dates.to_utc): not UTC"]
    assert {row["test"] for row in evidence.red_green} == {"tests/test_a.py::test_x",
                                                          "property: sorted by day (app.ev.latest)"}
    report = check_claims("I fixed it and verified that it works.", evidence)
    assert claims_state(report)["verified"] is False
    assert any("A requirement fails when the code runs" in c.note.get("text", "") for c in report.corrections)
    intent_checks.annotate_evidence(evidence, [proven])            # fixed: the failure goes, the rows are not doubled
    assert evidence.property_failures == [] and len(evidence.red_green) == 2


def test_proof_block_counts_the_properties():
    from engine.coding.verification import proof

    rows = [PropertyCheck("every date is UTC", "utc", "a.f", PASSED, "held").row(1),
            PropertyCheck("sorted", "sorted", "a.g", FAILED, "broken", True).row(2),
            PropertyCheck("under 5 ms", "performance", "", NOT_RUN, "no function").row(3)]
    block = proof.build({"requirements": rows, "status": "issues"}, None, None)
    assert block["properties"]["held"] == ["Property check: every date is UTC (a.f)"]
    assert block["properties"]["failed"] == ["Property check: sorted (a.g)"]
    assert "not checked: Property check: under 5 ms" in block["unchecked"]
    assert "property check: Property check: every date is UTC (a.f)" in proof.rerun_of(block)


def test_requirement_rows_follow_what_ran():
    from engine.agents.modes.requirements import Requirement
    from engine.agents.modes.requirements_check import TurnFacts, from_request_checks

    loop = SimpleNamespace()
    checks = [PropertyCheck("Every returned date must be in UTC.", "utc", "a.f", FAILED, "x", True,
                            counterexample="[...]", detail="not UTC"),
              PropertyCheck("The list is sorted.", "sorted", "a.g", FAILED, "y", False, detail="z")]   # inferred
    loop.property_checks = results.ChecksState((), checks)
    found = results.request_results(loop)
    assert len(found) == 1 and found[0].ok is False                     # the inferred-target failure is not counted
    item = Requirement(id=1, text="All dates returned must be in UTC")
    assert from_request_checks(item, TurnFacts(request_checks=found)) and item.status == "unmet"
    assert "not UTC" in item.evidence


def test_specs_read_in_the_turn_are_sources(tmp_path):
    session = SimpleNamespace()
    ok = SimpleNamespace(ok=True, output="     1\t# Spec\n     2\t`to_utc` must return UTC dates.\n")
    sources.note_read(session, {"name": "read_file", "arguments": {"path": "docs/SPEC.md"}}, ok)
    sources.note_read(session, {"name": "read_file", "arguments": {"path": "app/dates.py"}}, ok)
    sources.note_read(session, {"name": "forge_issue", "arguments": {"number": 7}},
                      SimpleNamespace(ok=True, output="Dates must be UTC."))
    assert set(session.spec_texts) == {"docs/SPEC.md", "issue 7"}
    assert session.spec_texts["docs/SPEC.md"].startswith("# Spec\n`to_utc`")
    loop = Loop("Fix the date helpers.", session)
    found = extract.requirements(run.texts_of(loop))
    assert [(r.kind, r.source, r.names) for r in found] == [("utc", "spec:docs/SPEC.md", ("to_utc",)),
                                                           ("utc", "spec:issue 7", ())]


@pytest.mark.skipif(not __import__("engine.sandbox.core", fromlist=["bwrap_works"]).bwrap_works(),
                    reason="bubblewrap not available")
def test_real_sandbox_run(services, tmp_path):
    root = make_project(tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    services.settings.agent.python_executable = sys.executable
    context = SimpleNamespace(project_root=root, code_root=root, workspace=workspace, services=services,
                              conversation_id="chat-properties", computer_access=True, restricted=False,
                              effort="normal")
    started = time.monotonic()
    [check] = asyncio.run(run.run_for_turn(Loop(REQUEST, make_session(root)), context))
    assert check.status == FAILED, check.to_dict()             # run in the chat's sandbox, network off
    assert time.monotonic() - started < 30
