"""
Delegation eval of CarlEgid: does the main agent offer, choose and get back the right sub-agent?

The per-agent evals (eval/agents/, I174) measure each agent's answers; this one measures the orchestration. The cases
live in eval/delegation/cases.jsonl, one JSON object per line:

    {"id": "chem-ph", "lang": "it", "kind": "trigger", "message": "Calcola il pH ...",
     "expect": {"offered": ["chemistry"], "not_offered": [], "delegate": "chemistry", "no_delegation": false}}

    kind          file | mention | trigger | near_miss | conversation | multi
    offered       agents the on-demand decision must offer (engine/domains/framework/on_demand.py)
    not_offered   agents it must NOT offer (the review's near misses)
    delegate      the agent the main model must delegate to (null = not checked)
    no_delegation true = the model must answer by itself (a conversation question)

Two modes:
  --offline   the deterministic part of the offer decision only (mentions, file names, triggers; no embeddings, no
              model, no engine): offer recall and near-miss violations, in seconds. Use it after every trigger change.
              It also measures the automatic delegation of the Agent Gate (agent.gate_auto_delegate on, certainty
              --auto-certainty, default agent.gate_auto_certainty's): precision, recall, false automatic delegations
              on the near misses and conversation questions (must be 0) and the gate's time per case.
  live        (default) every case is a turn of a temporary chat through the engine API (CarlEgid must run): the
              offers are read from the run page, the delegations from the delegate_task calls, the outcome of each
              delegation from the header of its result (status, steps, retried). Permission requests are denied
              unless --permissions allow.

Metrics: offer recall, near-miss violations, delegation rate when a delegation is expected, wrong-agent rate,
delegations where none was wanted, incomplete / step-limit / retried / not accepted delegations, seconds per case.
Results: data/eval/delegation_<date>[_<label>].json; --baseline LABEL compares with the latest result of that label.

Usage:
    python scripts/eval/run_delegation_eval.py --validate-cases
    python scripts/eval/run_delegation_eval.py --offline
    python scripts/eval/run_delegation_eval.py --offline --auto-certainty 0.8
    python scripts/eval/run_delegation_eval.py --model qwen3.5:4b --label before-i183
    python scripts/eval/run_delegation_eval.py --model qwen3.5:4b --label after-i184 --baseline before-i183
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
CASES_FILE = PROJECT_DIR / "eval" / "delegation" / "cases.jsonl"
RESULTS_DIR = PROJECT_DIR / "data" / "eval"
KINDS = ("file", "mention", "trigger", "near_miss", "conversation", "multi")
CASE_TIMEOUT_S = 900
HEADER = re.compile(r"\[Delegation outcome\][^\n]*")
STATUS_WORDS = (("INCOMPLETE (stopped at its step limit)", "step_limit"), ("INCOMPLETE (stuck", "stuck"),
                ("WAITING", "question"), ("FAILED", "error"), ("DONE BUT NOT ACCEPTED", "not_accepted"),
                ("COMPLETE", "finished"))


# --------------------------------------------------------------------------- #
# Cases
# --------------------------------------------------------------------------- #

def load_cases(path: Path = CASES_FILE) -> list[dict]:
    cases = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                cases.append(json.loads(line))
            except ValueError as exc:
                raise SystemExit(f"{path}:{number}: not JSON ({exc})")
    return cases


def validate_cases(cases: list[dict], known_agents: set[str] | None = None) -> list[str]:
    """Problems of the case file ([] = valid)."""
    problems, seen = [], set()
    for case in cases:
        case_id = case.get("id") or "?"
        if case_id in seen:
            problems.append(f"{case_id}: duplicate id")
        seen.add(case_id)
        if case.get("kind") not in KINDS:
            problems.append(f"{case_id}: unknown kind {case.get('kind')!r}")
        if not str(case.get("message") or "").strip():
            problems.append(f"{case_id}: no message")
        expect = case.get("expect")
        if not isinstance(expect, dict):
            problems.append(f"{case_id}: no expect object")
            continue
        names = list(expect.get("offered") or []) + list(expect.get("not_offered") or [])
        names += [expect["delegate"]] if expect.get("delegate") else []
        for name in names:
            if known_agents is not None and name not in known_agents:
                problems.append(f"{case_id}: unknown agent {name!r}")
        if expect.get("delegate") and expect.get("no_delegation"):
            problems.append(f"{case_id}: delegate and no_delegation together")
        if set(expect.get("offered") or []) & set(expect.get("not_offered") or []):
            problems.append(f"{case_id}: the same agent offered and not offered")
    return problems


def select(cases: list[dict], ids: list[str] | None, kinds: list[str] | None) -> list[dict]:
    chosen = cases
    if ids:
        chosen = [c for c in chosen if any(fnmatch.fnmatch(c["id"], pattern) for pattern in ids)]
    if kinds:
        chosen = [c for c in chosen if c.get("kind") in kinds]
    return chosen


# --------------------------------------------------------------------------- #
# Grading
# --------------------------------------------------------------------------- #

def grade(case: dict, offered: list[str], delegated: list[str], outcomes: list[dict] | None = None,
          live: bool = True) -> dict:
    """One case's checks; a check that does not apply is None."""
    expect = case.get("expect") or {}
    wanted = set(expect.get("offered") or [])
    refused = set(expect.get("not_offered") or [])
    checks = {
        "offered": wanted <= set(offered) if wanted else None,
        "not_offered": not (refused & set(offered)) if refused else None,
        "delegated": (expect["delegate"] in delegated) if live and expect.get("delegate") else None,
        "no_delegation": (not delegated) if live and expect.get("no_delegation") else None,
    }
    wrong = bool(live and expect.get("delegate") and delegated and expect["delegate"] not in delegated)
    applicable = [value for value in checks.values() if value is not None]
    return {"id": case["id"], "kind": case.get("kind"), "offered": offered, "delegated": delegated,
            "outcomes": outcomes or [], "checks": checks, "wrong_agent": wrong,
            "passed": all(applicable) and not wrong}


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def summarize(rows: list[dict]) -> dict:
    """The metrics of a run (rates over the cases where each check applies)."""
    def count(check: str, value: bool) -> int:
        return sum(1 for row in rows if row["checks"].get(check) is value)

    def applies(check: str) -> int:
        return sum(1 for row in rows if row["checks"].get(check) is not None)

    outcomes = [o for row in rows for o in row.get("outcomes") or []]
    seconds = [row["seconds"] for row in rows if row.get("seconds") is not None]
    return {
        "cases": len(rows), "passed": sum(1 for row in rows if row["passed"]),
        "pass_rate": _rate(sum(1 for row in rows if row["passed"]), len(rows)),
        "offer_recall": _rate(count("offered", True), applies("offered")),
        "near_miss_violations": count("not_offered", False),
        "delegation_rate_when_expected": _rate(count("delegated", True), applies("delegated")),
        "wrong_agent_rate": _rate(sum(1 for row in rows if row["wrong_agent"]), applies("delegated")),
        "unwanted_delegations": count("no_delegation", False),
        "delegations": len(outcomes),
        "incomplete": sum(1 for o in outcomes if o.get("status") not in ("finished", None)),
        "step_limit": sum(1 for o in outcomes if o.get("status") == "step_limit"),
        "retried": sum(1 for o in outcomes if o.get("retried")),
        "not_accepted": sum(1 for o in outcomes if o.get("status") == "not_accepted"),
        "seconds_per_case": round(sum(seconds) / len(seconds), 1) if seconds else None,
        "by_kind": {kind: _rate(sum(1 for r in rows if r["kind"] == kind and r["passed"]),
                                sum(1 for r in rows if r["kind"] == kind)) for kind in KINDS
                    if any(r["kind"] == kind for r in rows)},
    }


def parse_header(output: str) -> dict:
    """status / steps / retried of a delegate_task result ({} when it has no outcome header)."""
    match = HEADER.search(output or "")
    if not match:
        return {}
    line = match.group(0)
    status = next((value for words, value in STATUS_WORDS if words in line), "")
    steps = re.search(r"(\d+)/(\d+) steps", line)
    return {"status": status, "retried": "retried once" in line,
            "steps": int(steps.group(1)) if steps else None, "max_steps": int(steps.group(2)) if steps else None}


# --------------------------------------------------------------------------- #
# Offline: the deterministic offer decision
# --------------------------------------------------------------------------- #

def offline_offers(case: dict) -> list[str]:
    """The agents the on-demand decision offers without embeddings (mentions, file names, triggers)."""
    import asyncio

    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = registry.candidates(settings, restricted=False)
    decision = asyncio.run(on_demand.decide(None, candidates, case["message"], case.get("attachments") or []))
    return decision.names


def offline_gate(case: dict, certainty: float) -> tuple[str, str, float]:
    """
    (agent CarlEgid would delegate by itself, the gate's tier, seconds) of a case with agent.gate_auto_delegate on and
    agent.gate_auto_certainty = certainty: the Agent Gate's own classification (engine/domains/framework/
    agent_gate.py, gate_certainty.py) on the turn's deterministic offers (the playbook topic included, as in a turn;
    no embeddings, no model). "" = no automatic delegation.
    """
    import asyncio

    from engine.agents.intent.detectors import action_of
    from engine.agents.loop.harness_delegation import explicit_request
    from engine.domains.framework import agent_gate, on_demand, registry
    from engine.domains.framework.playbooks import detect_domains

    started = time.monotonic()
    agent = SimpleNamespace(domain_agents=True, domain_agents_disabled=[], gate_auto_delegate=True,
                            gate_auto_certainty=certainty, harness_delegation="auto", gate_learning=False)
    settings = SimpleNamespace(agent=agent)
    candidates = registry.candidates(settings, restricted=False)
    message, files = case["message"], list(case.get("attachments") or [])
    decision = asyncio.run(on_demand.decide(None, candidates, message, files, topics=detect_domains(message, files)))
    request = SimpleNamespace(plan_mode=False, autonomous=False, fixed_tools=None, channel=None, restricted=False)
    names = [str(name).lower() for name in files] + on_demand.file_names_in(message)
    record = agent_gate.classify(agent_gate.GateRecord(), decision, candidates, message, names,
                                 explicit_request(message, frozenset(c.name for c in candidates)), action_of(message),
                                 request, settings)
    return (record.chosen if record.auto else ""), record.tier, time.monotonic() - started


def gate_summary(cases: list[dict], certainty: float) -> dict:
    """
    The automatic delegations of the cases at this certainty: precision (the right agent: `delegate`, else one of
    `offered`), recall (over the cases with a `delegate`), false automatic delegations on the near misses and on the
    conversation questions (must be 0), and the cost: the gate's time per case (the gate makes no model call).
    """
    autos, wrong, false_near, recalled, expected, tier_a, seconds = 0, [], [], 0, 0, 0, []
    for case in cases:
        agent, tier, spent = offline_gate(case, certainty)
        seconds.append(spent)
        tier_a += tier == "A"
        expect = case.get("expect") or {}
        right = {expect["delegate"]} if expect.get("delegate") else set(expect.get("offered") or [])
        expected += bool(expect.get("delegate"))
        recalled += bool(agent and expect.get("delegate") == agent)
        if not agent:
            continue
        autos += 1
        if case.get("kind") in ("near_miss", "conversation") or expect.get("no_delegation") \
                or agent in set(expect.get("not_offered") or []):
            false_near.append(case["id"])
        elif agent not in right:
            wrong.append(case["id"])
    return {"certainty": certainty, "tier_a": tier_a, "auto_delegations": autos,
            "auto_precision": _rate(autos - len(wrong) - len(false_near), autos),
            "auto_recall": _rate(recalled, expected), "false_auto_near_miss": len(false_near),
            "wrong_auto": wrong + false_near, "model_calls_added_by_gate": 0,
            "gate_ms_per_case": round(1000 * sum(seconds) / len(seconds), 2) if seconds else None}


def run_offline(cases: list[dict]) -> list[dict]:
    rows = []
    for case in cases:
        started = time.monotonic()
        row = grade(case, offline_offers(case), [], live=False)
        row["seconds"] = round(time.monotonic() - started, 3)
        rows.append(row)
    return rows


# --------------------------------------------------------------------------- #
# Live: one turn per case through the engine API
# --------------------------------------------------------------------------- #

class LiveRunner:
    def __init__(self, client, base: str, model: str, effort: str, permissions: str):
        self.client, self.base, self.model, self.effort, self.permissions = client, base, model, effort, permissions

    def _turn(self, conversation_id: str, message: str) -> dict:
        body = {"conversation_id": conversation_id, "message": message, "model": self.model, "effort": self.effort,
                "computer_access": True, "full_access": False, "freeze_memory": True, "self_note": False}
        calls, results, errors = {}, [], []
        deadline = time.monotonic() + CASE_TIMEOUT_S
        with self.client.stream("POST", f"{self.base}/api/chat", json=body, timeout=CASE_TIMEOUT_S) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    continue
                kind = event.get("type")
                if kind == "tool_call" and event.get("name") in ("delegate_task", "delegate_parallel"):
                    calls[event.get("call_id")] = event
                elif kind == "tool_result" and event.get("call_id") in calls:
                    results.append(event)
                elif kind == "permission_request":
                    decision = "allow_once" if self.permissions == "allow" else "deny"
                    self.client.post(f"{self.base}/api/permissions/{event['request_id']}", json={"decision": decision})
                elif kind == "error":
                    errors.append(event.get("message") or event.get("text") or str(event))
                elif kind == "done" or time.monotonic() > deadline:
                    break
        return {"calls": list(calls.values()), "results": results, "errors": errors}

    def _offers(self, conversation_id: str) -> list[str]:
        """The agents offered in the chat's last run (run page decision "on_demand_agents")."""
        try:
            listing = self.client.get(f"{self.base}/api/runs/{conversation_id}").json().get("runs") or []
            if not listing:
                return []
            view = self.client.get(f"{self.base}/api/runs/{conversation_id}/run/{listing[-1]['id']}").json()
        except Exception:
            return []
        for event in view.get("timeline") or []:
            data = event.get("data") or event          # the run page now flattens a decision's fields into the event
            if data.get("type") == "on_demand_agents":
                return [offer.get("name") for offer in data.get("offered") or []]
        return []

    def run(self, case: dict) -> dict:
        started = time.monotonic()
        conversation = self.client.post(f"{self.base}/api/conversations", json={}).json()
        conversation_id = conversation["id"]
        try:
            turn = self._turn(conversation_id, case["message"])
            offered = self._offers(conversation_id)
        finally:
            try:
                self.client.delete(f"{self.base}/api/conversations/{conversation_id}")
            except Exception:
                pass
        delegated = []
        for call in turn["calls"]:
            arguments = call.get("arguments") or {}
            tasks = arguments.get("tasks") if call.get("name") == "delegate_parallel" else [arguments]
            delegated += [str(t.get("agent")) for t in tasks or [] if isinstance(t, dict) and t.get("agent")]
        outcomes = [parse_header(result.get("output") or "") for result in turn["results"]]
        row = grade(case, offered, delegated, [o for o in outcomes if o])
        row["seconds"] = round(time.monotonic() - started, 1)
        row["errors"] = turn["errors"]
        return row


def run_live(cases: list[dict], args) -> list[dict]:
    import httpx

    sys.path.insert(0, str(PROJECT_DIR / "scripts" / "bench"))
    from run_coding_bench import engine_url

    base = args.engine_url or engine_url()
    rows = []
    with httpx.Client(timeout=CASE_TIMEOUT_S, verify=False) as client:
        runner = LiveRunner(client, base, args.model, args.effort, args.permissions)
        for index, case in enumerate(cases, 1):
            row = runner.run(case)
            print(f"[{index}/{len(cases)}] {case['id']}: {'PASS' if row['passed'] else 'FAIL'} "
                  f"offered={row['offered']} delegated={row['delegated']} ({row['seconds']} s)", flush=True)
            rows.append(row)
    return rows


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #

def result_path(label: str | None) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return RESULTS_DIR / f"delegation_{stamp}{'_' + label if label else ''}.json"


def find_baseline(label: str, results_dir: Path = RESULTS_DIR, exclude: Path | None = None) -> dict | None:
    found = sorted(path for path in results_dir.glob(f"delegation_*_{label}.json") if path != exclude)
    return json.loads(found[-1].read_text(encoding="utf-8")) if found else None


COMPARED = ("pass_rate", "offer_recall", "near_miss_violations", "delegation_rate_when_expected", "wrong_agent_rate",
            "unwanted_delegations", "incomplete", "step_limit", "retried", "not_accepted", "seconds_per_case")


def compare(baseline: dict, current: dict) -> str:
    """Side-by-side table of the metrics of two runs."""
    lines = ["| Metric | Baseline | Now |", "|---|---:|---:|"]
    for key in COMPARED:
        lines.append(f"| {key} | {baseline['summary'].get(key)} | {current['summary'].get(key)} |")
    return "\n".join(lines)


def format_summary(summary: dict) -> str:
    return "\n".join(f"{key}: {value}" for key, value in summary.items())


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Delegation eval of CarlEgid (offers, choices, outcomes)")
    parser.add_argument("--cases", default=str(CASES_FILE))
    parser.add_argument("--validate-cases", action="store_true", help="check the case file and exit")
    parser.add_argument("--offline", action="store_true", help="deterministic offer decision only (no engine)")
    parser.add_argument("--model", default="auto", help="live: the chat model")
    parser.add_argument("--effort", default="normal", choices=("fast", "normal", "deep", "heavy", "auto"))
    parser.add_argument("--permissions", default="deny", choices=("deny", "allow"),
                        help="live: answer to permission requests")
    parser.add_argument("--engine-url", default="", help="live: engine base URL (default: from settings.yaml)")
    parser.add_argument("--case-id", action="append", help="only these case ids (glob patterns)")
    parser.add_argument("--kind", action="append", choices=KINDS, help="only these kinds")
    parser.add_argument("--label", default="", help="saved with the result; --baseline finds results by label")
    parser.add_argument("--baseline", default="", help="compare with the latest result of this label")
    parser.add_argument("--no-save", action="store_true")
    parser.add_argument("--auto-certainty", type=float, default=None,
                        help="offline: agent.gate_auto_certainty of the automatic-delegation measure "
                             "(default: the settings' default)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cases = load_cases(Path(args.cases))
    from engine.domains.framework import registry
    problems = validate_cases(cases, registry.domain_names())
    if problems or args.validate_cases:
        print("\n".join(problems) or f"{len(cases)} cases: valid")
        return 1 if problems else 0
    chosen = select(cases, args.case_id, args.kind)
    rows = run_offline(chosen) if args.offline else run_live(chosen, args)
    result = {"mode": "offline" if args.offline else "live", "model": None if args.offline else args.model,
              "effort": args.effort, "label": args.label, "date": datetime.now().isoformat(timespec="seconds"),
              "summary": summarize(rows), "cases": rows}
    if args.offline:
        from engine.core.settings.agent import AgentSettings

        certainty = AgentSettings.gate_auto_certainty if args.auto_certainty is None else args.auto_certainty
        result["gate"] = gate_summary(chosen, certainty)
    print(format_summary(result["summary"]))
    if result.get("gate"):
        print("automatic delegation: " + json.dumps(result["gate"]))
    failed = [row["id"] for row in rows if not row["passed"]]
    if failed:
        print("failed: " + ", ".join(failed))
    path = None
    if not args.no_save:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        path = result_path(args.label)
        path.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"saved: {path}")
    if args.baseline:
        baseline = find_baseline(args.baseline, exclude=path)
        print(compare(baseline, result) if baseline else f"no result labelled {args.baseline!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
