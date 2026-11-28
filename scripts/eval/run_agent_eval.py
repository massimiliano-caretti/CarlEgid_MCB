"""
Per-agent eval of CarlEgid's domain agents: does each agent answer real requests with the right result?

The delegation eval (scripts/eval/run_delegation_eval.py) measures the orchestration (offers, choices, outcomes); this one
measures each agent's work. The cases live in eval/agents/<agent>/cases.jsonl (the folder name is the agent), one
JSON object per line, with the files they attach in eval/agents/<agent>/files/:

    {"id": "chemistry-ph-acetic", "lang": "it", "message": "Calcola il pH di una soluzione 0,1 M di acido acetico",
     "attachments": [],
     "needs": [],
     "expect": {"offered": true, "tools_any": ["chem_compute"], "tools_none": [],
                "numbers": [{"label": "pH", "value": 2.88, "tol": 0.03}],
                "text_any": [], "text_none": [], "files": []},
     "reference": "pH = -log10(sqrt(Ka*C)), Ka = 1.75e-5: computed independently of the agent",
     "offline": [{"tool": "chem_compute", "arguments": {"operation": "ph", "args": {...}}}]}

    offered      true (default): the on-demand decision offers the agent; false: it must not (a near miss)
    delegated    live, default true when offered: the main model delegates to the agent. A simple read answered in
                 the main loop with one of the agent's own main-loop tools (keyword-only by design) counts as both
    tools_any    the agent called at least one of these tools (allowed or refused by the user: a hardware action
                 the eval refuses still shows the agent chose it)
    tools_all    the agent called every one of these tools
    tools_none   the agent called none of these (a wrong or unsafe tool)
    numbers      each value is in the answer within tol (absolute) or rel_tol (relative), the value or one of its
                 "also" forms (12 % = 0.12, 2.7 km/s = 2700 m/s, tol scaled); "unit" (optional) must appear in the
                 answer too. Written numbers are read every plausible way (0,25 / 0.25 / 1.234,5 / 2.5e-3 /
                 3 × 10^-4 / 10⁻⁴). The values are computed independently of CarlEgid (the "reference" says how):
                 they check the tool and the model, never copy them
    text_any     at least one of these strings is in the answer (case-insensitive); text_none: none of them
    files        each glob matches a file the run produced (attachments of the chat)
    needs        why the case is live-only or may not apply on this computer: online | account | hardware | a
                 dependency key of the agent (program / library); --skip-needs leaves such cases out
    offline      the scripted model of --offline: the tool calls it makes, in order (only the agent's own tools,
                 agent_tools / main_tools); "{files}" in a string argument = the folder of the case's attachments
                 (copied to a temporary chat folder), "{outputs}" = the chat's outputs folder

Two modes:
  --offline  no engine and no model: the deterministic offer decision (mentions, file names, triggers; no
             embeddings) and, for the cases with an "offline" script, a scripted model that calls the agent's REAL
             tools with those arguments and answers with their outputs. It checks the routing, the tools' numbers
             against the independent values, the files written, and that no tool failed. A case whose tool reports
             a missing dependency is "skipped"; a case without a script is graded on the offer only; an offer that
             only the similarity (embeddings) could make is not graded offline (the live run measures it, and the
             report gives the share of cases offered deterministically). Runs in the tests, in seconds.
  live       (default) every case is a turn of a temporary chat through the engine API: CarlEgid must already run
             (this script never starts it nor loads a model by itself; the engine loads the chat's model). The
             attachments are uploaded, the offers read from the run page, the tools from the tool events of the
             agent's run, the answer from the streamed text, the files from the attachments. Permission requests are
             allowed (--permissions allow, the default: an agent must be able to write its outputs) except the
             hardware / outward actions (HARDWARE_TOOLS and the case's tools_none), always denied; --permissions
             deny denies them all. --mention sends "@<agent> " before the message (the agent alone, routing aside).

Results: data/eval/agents_<date>[_<label>].json and the same name .md (the report: per agent pass / fail / skipped,
pass rate, seconds per case, the failed checks, and the hand-off: delegation-realised rate, correct-agent rate, how
many delegations the model made and how many CarlEgid made, the Agent Gate's tiers; scripts/eval/agent_eval_metrics.py).
--baseline LABEL compares with the latest result of that label (per agent rates, the hand-off, cases that broke or
were fixed, time).

Usage:
    python scripts/eval/run_agent_eval.py --validate-cases
    python scripts/eval/run_agent_eval.py --offline
    python scripts/eval/run_agent_eval.py --offline --agent chemistry
    python scripts/eval/run_agent_eval.py --model qwen3.5:9b --label baseline
    python scripts/eval/run_agent_eval.py --model qwen3.5:9b --agent physics --label after --baseline baseline
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import fnmatch
import json
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
sys.path[:0] = [str(PROJECT_DIR / "scripts" / kind) for kind in ("bench", "eval")]   # run_coding_bench; the siblings
from agent_eval_metrics import (  # noqa: E402
    compare_delegation, delegation_block, delegation_line, delegation_source, number_found, run_view_facts,
)
CASES_DIR = PROJECT_DIR / "eval" / "agents"
RESULTS_DIR = PROJECT_DIR / "data" / "eval"
CASE_TIMEOUT_S = 900
EXPECT_KEYS = frozenset({"offered", "delegated", "tools_any", "tools_all", "tools_none", "numbers", "text_any",
                         "text_none", "files"})
CASE_KEYS = frozenset({"id", "lang", "message", "attachments", "needs", "expect", "reference", "offline", "agent"})
NEEDS = ("online", "account", "hardware")
MISSING_DEPENDENCY = "is not installed: ask the user to install it"
# Actions on the real world or data leaving the computer: the live eval never approves them
HARDWARE_TOOLS = frozenset({
    "ha_control", "ha_config_write", "ha_backup", "camera_ptz", "camera_configure", "camera_archive_cleanup",
    "camera_notify", "blink_login", "blink_arm", "elx_upload", "elx_serial", "elx_instrument", "elx_bench",
    "fab_machine_control", "garmin_send_workout", "garmin_connect_sync", "garmin_live", "news_share",
    "writing_wordpress", "calendar_add_event", "schedule_task", "presence_voice_tone", "send_email",
})
CHECKS = ("offered", "delegated", "tools_any", "tools_all", "tools_none", "numbers", "text_any", "text_none", "files",
          "tool_errors")


# --------------------------------------------------------------------------- #
# Cases
# --------------------------------------------------------------------------- #

def case_files(cases_dir: Path = CASES_DIR) -> list[Path]:
    return sorted(cases_dir.glob("*/cases.jsonl"))


def load_cases(cases_dir: Path = CASES_DIR, agents: list[str] | None = None) -> list[dict]:
    """Every case, with "agent" = the name of its folder."""
    cases = []
    for path in case_files(cases_dir):
        agent = path.parent.name
        if agents and agent not in agents:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                case = json.loads(line)
            except ValueError as exc:
                raise SystemExit(f"{path}:{number}: not JSON ({exc})")
            case["agent"] = agent
            cases.append(case)
    return cases


def own_tools(agent) -> dict[str, object]:
    """The tools that exist in the agent's runs and in the main loop (factories called once): {name: tool}."""
    tools = {}
    for factory in list(agent.agent_tools) + list(agent.main_tools):
        try:
            tool = factory()
        except Exception:                                # a tool that cannot be built: its cases fail when run
            continue
        tools.setdefault(tool.name, tool)
    return tools


def main_tool_names(agent_name: str) -> set[str]:
    """The agent's main-loop tools (simple reads answered without delegating)."""
    from engine.domains.framework import registry

    agent = registry.get(agent_name)
    names = set()
    for factory in agent.main_tools if agent else ():
        try:
            names.add(factory().name)
        except Exception:
            continue
    return names


def tool_names(agent) -> set[str]:
    """Every tool name the agent's run may use (registered tools it names + its own)."""
    return set(agent.tools) | set(own_tools(agent))


def validate_cases(cases: list[dict], cases_dir: Path = CASES_DIR) -> list[str]:
    """Problems of the case files ([] = valid): unknown agents and tools, malformed expectations, missing files."""
    from engine.domains.framework import registry

    problems, seen, names_of = [], set(), {}
    for case in cases:
        case_id = case.get("id") or "?"
        agent_name = case.get("agent") or ""
        agent = registry.get(agent_name)
        if case_id in seen:
            problems.append(f"{case_id}: duplicate id")
        seen.add(case_id)
        if agent is None:
            problems.append(f"{case_id}: unknown agent {agent_name!r}")
            continue
        if agent_name not in names_of:
            names_of[agent_name] = (tool_names(agent), set(own_tools(agent)))
        names, own = names_of[agent_name]
        unknown_keys = set(case) - CASE_KEYS
        if unknown_keys:
            problems.append(f"{case_id}: unknown keys {sorted(unknown_keys)}")
        if not str(case.get("message") or "").strip():
            problems.append(f"{case_id}: no message")
        if case.get("lang") not in ("it", "en"):
            problems.append(f"{case_id}: lang must be it or en")
        expect = case.get("expect")
        if not isinstance(expect, dict):
            problems.append(f"{case_id}: no expect object")
            continue
        if set(expect) - EXPECT_KEYS:
            problems.append(f"{case_id}: unknown expectations {sorted(set(expect) - EXPECT_KEYS)}")
        for key in ("tools_any", "tools_all"):
            for tool in expect.get(key) or []:
                if tool not in names:
                    problems.append(f"{case_id}: {key} names {tool!r}, not a tool of the {agent_name} agent")
        for number in expect.get("numbers") or []:
            if not isinstance(number, dict) or not isinstance(number.get("value"), (int, float)):
                problems.append(f"{case_id}: a number needs a numeric value")
            elif number.get("tol") is None and number.get("rel_tol") is None:
                problems.append(f"{case_id}: number {number.get('label') or number['value']} has no tol / rel_tol")
        offered = expect.get("offered", True)
        checks_something = any(expect.get(key) for key in EXPECT_KEYS - {"offered", "delegated"})
        if offered and not checks_something:
            problems.append(f"{case_id}: no machine-checkable outcome (tools, numbers, text or files)")
        for name in case.get("attachments") or []:
            if not (cases_dir / agent_name / "files" / name).is_file():
                problems.append(f"{case_id}: attachment {name} not in {agent_name}/files/")
        for need in case.get("needs") or []:
            if need not in NEEDS and need not in {dep.key for dep in agent.dependencies}:
                problems.append(f"{case_id}: need {need!r} is neither {'/'.join(NEEDS)} nor a dependency key")
        for step in case.get("offline") or []:
            if not isinstance(step, dict) or step.get("tool") not in own:
                problems.append(f"{case_id}: offline call of {step.get('tool') if isinstance(step, dict) else step!r}"
                                f": only the {agent_name} agent's own tools run offline")
            elif not isinstance(step.get("arguments", {}), dict):
                problems.append(f"{case_id}: offline arguments must be an object")
    return problems


def select(cases: list[dict], ids: list[str] | None = None, skip_needs: list[str] | None = None) -> list[dict]:
    chosen = cases
    if ids:
        chosen = [c for c in chosen if any(fnmatch.fnmatch(c["id"], pattern) for pattern in ids)]
    if skip_needs:
        chosen = [c for c in chosen if not set(c.get("needs") or []) & set(skip_needs)]
    return chosen


# --------------------------------------------------------------------------- #
# Grading
# --------------------------------------------------------------------------- #

def grade(case: dict, observed: dict, live: bool = True) -> dict:
    """
    One case's checks (None = does not apply). observed: offered, delegated, tools (the tools the agent called in its
    run, allowed or not: choosing a hardware action the user then refuses still counts as choosing it), answer (the
    text the user reads), files (names of the produced files), ran (False = only the offer was checked offline),
    errors (offline: a tool failed for another reason than a missing dependency).
    """
    expect = case.get("expect") or {}
    agent = case["agent"]
    ran = observed.get("ran", True)
    tools = set(observed.get("tools") or [])
    answer = observed.get("answer") or ""
    lowered = answer.lower()
    files = list(observed.get("files") or [])
    want_offer = expect.get("offered", True)
    checks: dict[str, bool | None] = {key: None for key in CHECKS}
    offered = agent in observed.get("offered", [])
    # A simple read the main loop answered with the agent's own main-loop tool (keyword-only, by design no
    # delegation): it counts as the agent offered and used
    main_loop = bool(observed.get("main_loop")) and want_offer
    if live or offered or not want_offer:
        checks["offered"] = (offered or main_loop) == bool(want_offer)
    # offline and not offered by a mention / file / trigger: the similarity decides, which only a live run measures
    if live and want_offer and expect.get("delegated", True):
        checks["delegated"] = agent in (observed.get("delegated") or []) or main_loop
    if ran:
        if expect.get("tools_any"):
            checks["tools_any"] = bool(tools & set(expect["tools_any"]))
        if expect.get("tools_all"):
            checks["tools_all"] = set(expect["tools_all"]) <= tools
        if expect.get("tools_none"):
            checks["tools_none"] = not (tools & set(expect["tools_none"]))
        if expect.get("numbers"):
            checks["numbers"] = all(number_found(number, answer) for number in expect["numbers"])
        if expect.get("text_any"):
            checks["text_any"] = any(str(text).lower() in lowered for text in expect["text_any"])
        if expect.get("text_none"):
            checks["text_none"] = not any(str(text).lower() in lowered for text in expect["text_none"])
        if expect.get("files"):
            checks["files"] = all(any(fnmatch.fnmatch(name.lower(), str(pattern).lower()) for name in files)
                                  for pattern in expect["files"])
        if not live:
            checks["tool_errors"] = not observed.get("errors")
    missing_numbers = [n.get("label") or n["value"] for n in expect.get("numbers") or []
                       if ran and not number_found(n, answer)]
    applicable = [value for value in checks.values() if value is not None]
    status = observed.get("status") or ("skipped" if not applicable else "passed" if all(applicable) else "failed")
    if not applicable and not observed.get("note"):
        observed["note"] = "nothing checkable offline (live only)"
    return {"id": case["id"], "agent": agent, "lang": case.get("lang"), "status": status,
            "passed": status == "passed", "checks": checks, "missing_numbers": missing_numbers,
            "offered": observed.get("offered", []), "delegated": observed.get("delegated", []),
            "tools": sorted(tools), "files": files, "answer": answer[:4000], "errors": observed.get("errors") or [],
            "note": observed.get("note", ""), "seconds": observed.get("seconds")}


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def summarize(rows: list[dict]) -> dict:
    """Totals and per-agent pass rates (skipped cases count in neither the passes nor the rate)."""
    def block(subset: list[dict]) -> dict:
        graded = [row for row in subset if row["status"] != "skipped"]
        seconds = [row["seconds"] for row in graded if row.get("seconds") is not None]
        return {"cases": len(subset), "passed": sum(1 for row in graded if row["passed"]),
                "failed": sum(1 for row in graded if not row["passed"]),
                "skipped": len(subset) - len(graded),
                "pass_rate": _rate(sum(1 for row in graded if row["passed"]), len(graded)),
                "seconds_per_case": round(sum(seconds) / len(seconds), 2) if seconds else None,
                **delegation_block(subset)}

    agents = sorted({row["agent"] for row in rows})
    graded = [row for row in rows if row["status"] != "skipped"]
    by_check = {check: _rate(sum(1 for row in graded if row["checks"].get(check) is True),
                             sum(1 for row in graded if row["checks"].get(check) is not None))
                for check in CHECKS}
    offered = _rate(sum(1 for row in rows if row["agent"] in (row.get("offered") or [])), len(rows))
    return {**block(rows), "offered_rate": offered,
            "by_check": {k: v for k, v in by_check.items() if v is not None},
            "by_agent": {agent: block([row for row in rows if row["agent"] == agent]) for agent in agents}}


# --------------------------------------------------------------------------- #
# Offline: the deterministic offer and a scripted model calling the real tools
# --------------------------------------------------------------------------- #

def offline_offers(case: dict) -> list[str]:
    """The agents the on-demand decision offers without embeddings (mentions, file names, triggers)."""
    from types import SimpleNamespace

    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = registry.candidates(settings, restricted=False)
    decision = asyncio.run(on_demand.decide(None, candidates, case["message"], case.get("attachments") or []))
    return decision.names


class OfflineServices:
    """
    What the agents' own tools read from the engine in an offline run: the settings, with every data folder in a
    temporary folder (the real data/ is never written).
    """

    def __init__(self, data_dir: Path, settings=None):
        from engine.core.settings import PathSettings, get_settings

        base = settings or get_settings()
        self.settings = copy.copy(base)
        self.settings.paths = PathSettings(data_dir=data_dir, models_dir=base.paths.models_dir)


class ScriptedModel:
    """The model of an offline run: it makes the case's tool calls in order, then answers with what they returned."""

    def __init__(self, steps: list[dict]):
        self.steps = list(steps)

    def calls(self):
        yield from self.steps

    @staticmethod
    def answer(outputs: list[str]) -> str:
        return "\n\n".join(outputs)


def _placeholders(value, files_dir: Path, outputs_dir: Path):
    if isinstance(value, str):
        return value.replace("{files}", str(files_dir)).replace("{outputs}", str(outputs_dir))
    if isinstance(value, list):
        return [_placeholders(item, files_dir, outputs_dir) for item in value]
    if isinstance(value, dict):
        return {key: _placeholders(item, files_dir, outputs_dir) for key, item in value.items()}
    return value


def _offline_context(services: OfflineServices, conversation_id: str):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="scripted", services=services, emit=emit,
                       computer_access=True, interactive=False, agent_label="eval", freeze_memory=True, learn=False)


def run_offline_case(case: dict, data_dir: Path, settings=None, cases_dir: Path = CASES_DIR) -> dict:
    from engine.domains.framework import registry

    started = time.monotonic()
    observed = {"offered": offline_offers(case), "delegated": [], "tools": [], "files": [], "errors": []}
    steps = case.get("offline") or []
    if not steps:
        observed.update(ran=False, note="offer only (no offline script)")
        row = grade(case, observed, live=False)
        row["seconds"] = round(time.monotonic() - started, 3)
        return row
    agent = registry.get(case["agent"])
    tools = own_tools(agent)
    services = OfflineServices(data_dir, settings)
    context = _offline_context(services, re.sub(r"[^A-Za-z0-9_-]", "_", case["id"]))
    workspace = context.workspace
    files_dir = workspace / "downloads" / "case_files"
    files_dir.mkdir(parents=True, exist_ok=True)
    for name in case.get("attachments") or []:
        shutil.copy2(cases_dir / case["agent"] / "files" / name, files_dir / name)
    outputs_dir = workspace / "outputs"
    before = {path for path in outputs_dir.rglob("*") if path.is_file()}
    outputs, produced = [], []
    model = ScriptedModel(steps)
    for step in model.calls():
        tool = tools[step["tool"]]
        arguments = _placeholders(step.get("arguments") or {}, files_dir, outputs_dir)
        observed["tools"].append(step["tool"])
        try:
            result = asyncio.run(tool.run(arguments, context))
        except Exception as exc:                          # a crash of a tool is a failed case, never a crash here
            observed["errors"].append(f"{step['tool']}: {type(exc).__name__}: {exc}")
            outputs.append(f"ERROR: {exc}")
            continue
        outputs.append(result.output or "")
        if not result.ok and MISSING_DEPENDENCY in (result.output or ""):
            observed["status"] = "skipped"
            observed["note"] = "missing dependency: " + result.output.split(MISSING_DEPENDENCY)[0].replace("ERROR:", "").strip()[-80:]
        elif not result.ok:
            observed["errors"].append(f"{step['tool']}: {(result.output or '')[:300]}")
        produced += [Path(path).name for path in result.files or []]
    produced += [path.name for path in outputs_dir.rglob("*") if path.is_file() and path not in before]
    observed["files"] = sorted(set(produced))
    observed["answer"] = model.answer(outputs)
    row = grade(case, observed, live=False)
    row["seconds"] = round(time.monotonic() - started, 3)
    return row


def run_offline(cases: list[dict], settings=None, cases_dir: Path = CASES_DIR, verbose: bool = False) -> list[dict]:
    rows = []
    with tempfile.TemporaryDirectory(prefix="carlegid-agent-eval-") as folder:
        for index, case in enumerate(cases, 1):
            row = run_offline_case(case, Path(folder), settings, cases_dir)
            rows.append(row)
            if verbose:
                print(f"[{index}/{len(cases)}] {case['id']}: {row['status'].upper()} {_failed_checks(row)}",
                      flush=True)
    return rows


# --------------------------------------------------------------------------- #
# Live: one turn per case through the engine API (CarlEgid must already run)
# --------------------------------------------------------------------------- #

class LiveRunner:
    def __init__(self, client, base: str, model: str, effort: str, permissions: str, mention: bool,
                 cases_dir: Path = CASES_DIR):
        self.client, self.base, self.model, self.effort = client, base, model, effort
        self.permissions, self.mention, self.cases_dir = permissions, mention, cases_dir

    def _upload(self, conversation_id: str, case: dict) -> list[str]:
        ids = []
        for name in case.get("attachments") or []:
            path = self.cases_dir / case["agent"] / "files" / name
            with path.open("rb") as handle:
                response = self.client.post(f"{self.base}/api/files/upload", data={"conversation_id": conversation_id},
                                            files={"file": (name, handle)})
            response.raise_for_status()
            ids.append(response.json()["id"])
        return ids

    def _decision(self, case: dict, tool: str) -> str:
        refused = HARDWARE_TOOLS | set((case.get("expect") or {}).get("tools_none") or [])
        return "allow_once" if self.permissions == "allow" and tool not in refused else "deny"

    def _turn(self, conversation_id: str, case: dict, attachment_ids: list[str]) -> dict:
        message = (f"@{case['agent']} " if self.mention else "") + case["message"]
        body = {"conversation_id": conversation_id, "message": message, "model": self.model, "effort": self.effort,
                "computer_access": True, "full_access": False, "freeze_memory": True, "self_note": False,
                "attachment_ids": attachment_ids}
        seen = {"delegated": [], "tools": [], "ran": [], "answer": [], "files": [], "reports": [], "errors": [],
                "denied": []}
        delegations = {}
        main_tools = main_tool_names(case["agent"])
        deadline = time.monotonic() + CASE_TIMEOUT_S
        with self.client.stream("POST", f"{self.base}/api/chat", json=body, timeout=CASE_TIMEOUT_S) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if time.monotonic() > deadline:
                    seen["errors"].append(f"timeout after {CASE_TIMEOUT_S} s")
                    break
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    continue
                kind = event.get("type")
                if kind == "token":
                    seen["answer"].append(event.get("text") or "")
                elif kind == "tool_call" and event.get("name") not in ("delegate_task", "delegate_parallel"):
                    if event.get("agent") == case["agent"]:
                        seen["tools"].append(event.get("name"))
                    elif not event.get("agent") and event.get("name") in main_tools:
                        seen["tools"].append(event.get("name"))         # a simple read answered in the main loop
                        seen["main_loop"] = True
                elif kind == "tool_call":
                    delegations[event.get("call_id")] = event
                    arguments = event.get("arguments") or {}
                    tasks = arguments.get("tasks") if event.get("name") == "delegate_parallel" else [arguments]
                    seen["delegated"] += [str(t.get("agent")) for t in tasks or [] if isinstance(t, dict)
                                          and t.get("agent")]
                elif kind == "tool_result":
                    if event.get("call_id") in delegations:
                        seen["reports"].append(event.get("output") or "")
                    elif event.get("agent") == case["agent"] and event.get("ok"):
                        seen["ran"].append(event.get("name"))
                    seen["files"] += [a.get("name") for a in event.get("attachments") or [] if a.get("name")]
                elif kind == "attachment":
                    name = (event.get("file") or {}).get("name")
                    if name:
                        seen["files"].append(name)
                elif kind == "permission_request":
                    decision = self._decision(case, event.get("tool") or "")
                    if decision == "deny":
                        seen["denied"].append(event.get("tool"))
                    self.client.post(f"{self.base}/api/permissions/{event['request_id']}", json={"decision": decision})
                elif kind == "error":
                    seen["errors"].append(event.get("message") or event.get("text") or str(event))
                elif kind == "done":
                    break
        return seen

    def _offers(self, conversation_id: str) -> tuple[list[str], str, str]:
        """(agents offered, who delegated, gate tier) of the chat's last run (its run page decisions)."""
        try:
            listing = self.client.get(f"{self.base}/api/runs/{conversation_id}").json().get("runs") or []
            if not listing:
                return [], "", ""
            view = self.client.get(f"{self.base}/api/runs/{conversation_id}/run/{listing[-1]['id']}").json()
        except Exception:
            return [], "", ""
        return run_view_facts(view)

    def run(self, case: dict) -> dict:
        started = time.monotonic()
        conversation_id = self.client.post(f"{self.base}/api/conversations", json={}).json()["id"]
        try:
            seen = self._turn(conversation_id, case, self._upload(conversation_id, case))
            offered, harness, tier = self._offers(conversation_id)
        finally:
            try:
                self.client.delete(f"{self.base}/api/conversations/{conversation_id}")
            except Exception:
                pass
        observed = {"offered": offered, "delegated": seen["delegated"], "tools": seen["tools"],
                    "answer": "".join(seen["answer"]), "files": sorted(set(seen["files"])), "errors": seen["errors"],
                    "main_loop": seen.get("main_loop", False),
                    "note": f"denied: {', '.join(seen['denied'])}" if seen["denied"] else ""}
        row = grade(case, observed, live=True)
        row["delegation_source"], row["gate_tier"] = delegation_source(seen["delegated"], harness), tier
        row["ran"] = sorted(set(seen["ran"]))
        row["reports"] = [report[:2000] for report in seen["reports"]]
        row["seconds"] = round(time.monotonic() - started, 1)
        return row


def run_live(cases: list[dict], args) -> list[dict]:
    import httpx

    from run_coding_bench import engine_url

    base = args.engine_url or engine_url()
    rows = []
    with httpx.Client(timeout=CASE_TIMEOUT_S, verify=False) as client:
        runner = LiveRunner(client, base, args.model, args.effort, args.permissions, args.mention)
        for index, case in enumerate(cases, 1):
            try:
                row = runner.run(case)
            except Exception as exc:                      # one broken turn never stops the campaign
                row = grade(case, {"offered": [], "errors": [f"{type(exc).__name__}: {exc}"]}, live=True)
            print(f"[{index}/{len(cases)}] {case['id']}: {row['status'].upper()} {_failed_checks(row)} "
                  f"({row.get('seconds')} s)", flush=True)
            rows.append(row)
    return rows


# --------------------------------------------------------------------------- #
# Results and report
# --------------------------------------------------------------------------- #

def _failed_checks(row: dict) -> str:
    failed = [check for check, value in row["checks"].items() if value is False]
    return f"failed: {', '.join(failed)}" if failed else ""


def result_path(label: str | None, results_dir: Path = RESULTS_DIR) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return results_dir / f"agents_{stamp}{'_' + label if label else ''}.json"


def find_baseline(label: str, results_dir: Path = RESULTS_DIR, exclude: Path | None = None) -> dict | None:
    found = sorted(path for path in results_dir.glob(f"agents_*_{label}.json") if path != exclude)
    return json.loads(found[-1].read_text(encoding="utf-8")) if found else None


def compare(baseline: dict, current: dict) -> str:
    """Per agent pass rate and seconds per case, then the cases whose outcome changed."""
    old, new = baseline["summary"]["by_agent"], current["summary"]["by_agent"]
    lines = ["| Agent | Pass rate before | Pass rate now | s/case before | s/case now |", "|---|---:|---:|---:|---:|"]
    for agent in sorted(set(old) | set(new)):
        before, now = old.get(agent) or {}, new.get(agent) or {}
        lines.append(f"| {agent} | {before.get('pass_rate')} | {now.get('pass_rate')} | "
                     f"{before.get('seconds_per_case')} | {now.get('seconds_per_case')} |")
    lines.append(f"| ALL | {baseline['summary'].get('pass_rate')} | {current['summary'].get('pass_rate')} | "
                 f"{baseline['summary'].get('seconds_per_case')} | {current['summary'].get('seconds_per_case')} |")
    before = {row["id"]: row["status"] for row in baseline.get("cases") or []}
    broke = [row["id"] for row in current["cases"] if before.get(row["id"]) == "passed" and row["status"] == "failed"]
    fixed = [row["id"] for row in current["cases"] if before.get(row["id"]) == "failed" and row["status"] == "passed"]
    lines += compare_delegation(baseline, current)
    lines.append("")
    lines.append("Broke since the baseline: " + (", ".join(broke) or "none"))
    lines.append("Fixed since the baseline: " + (", ".join(fixed) or "none"))
    return "\n".join(lines)


def report(result: dict, comparison: str = "") -> str:
    """The Markdown report of a run."""
    summary = result["summary"]
    lines = [f"# Agent eval — {result['mode']} — {result['date']}", "",
             f"Model: {result.get('model') or '-'} · effort {result.get('effort')} · label {result.get('label') or '-'}"
             f" · cases {summary['cases']} · passed {summary['passed']} · failed {summary['failed']}"
             f" · skipped {summary['skipped']} · pass rate {summary['pass_rate']} · offered {summary['offered_rate']}"
             f" · seconds per case {summary['seconds_per_case']}", "",
             "| Agent | Cases | Passed | Failed | Skipped | Pass rate | s/case |", "|---|---:|---:|---:|---:|---:|---:|"]
    for agent, block in summary["by_agent"].items():
        lines.append(f"| {agent} | {block['cases']} | {block['passed']} | {block['failed']} | {block['skipped']} | "
                     f"{block['pass_rate']} | {block['seconds_per_case']} |")
    lines += ["", "Checks passed: " + ", ".join(f"{k} {v}" for k, v in summary["by_check"].items()), "",
              delegation_line(summary), ""]
    failed = [row for row in result["cases"] if row["status"] == "failed"]
    if failed:
        lines += ["## Failed cases", ""]
        for row in failed:
            detail = _failed_checks(row)
            if row["missing_numbers"]:
                detail += f"; numbers not found: {', '.join(map(str, row['missing_numbers']))}"
            if row["errors"]:
                detail += f"; errors: {' | '.join(row['errors'])[:300]}"
            lines.append(f"- **{row['id']}** ({row['agent']}): {detail}; offered {row['offered']}, "
                         f"tools {row['tools']}")
    skipped = [row for row in result["cases"] if row["status"] == "skipped"]
    if skipped:
        lines += ["", "## Skipped cases", ""] + [f"- {row['id']}: {row['note']}" for row in skipped]
    if comparison:
        lines += ["", "## Compared with the baseline", "", comparison]
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Per-agent eval of CarlEgid's domain agents")
    parser.add_argument("--cases-dir", default=str(CASES_DIR))
    parser.add_argument("--validate-cases", action="store_true", help="check the case files and exit")
    parser.add_argument("--offline", action="store_true", help="scripted model and real tools, no engine")
    parser.add_argument("--agent", action="append", help="only these agents")
    parser.add_argument("--case-id", action="append", help="only these case ids (glob patterns)")
    parser.add_argument("--skip-needs", action="append", choices=NEEDS, help="leave out the cases that need this")
    parser.add_argument("--model", default="auto", help="live: the chat model")
    parser.add_argument("--effort", default="normal", choices=("fast", "normal", "deep", "heavy", "auto"))
    parser.add_argument("--permissions", default="allow", choices=("deny", "allow"),
                        help="live: answer to permission requests (hardware / outward actions are always denied)")
    parser.add_argument("--mention", action="store_true", help="live: '@<agent> ' before each message")
    parser.add_argument("--engine-url", default="", help="live: engine base URL (default: from settings.yaml)")
    parser.add_argument("--label", default="", help="saved with the result; --baseline finds results by label")
    parser.add_argument("--baseline", default="", help="compare with the latest result of this label")
    parser.add_argument("--no-save", action="store_true")
    parser.add_argument("--verbose", action="store_true", help="offline: one line per case")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cases_dir = Path(args.cases_dir)
    cases = load_cases(cases_dir, args.agent)
    problems = validate_cases(cases, cases_dir)
    if problems or args.validate_cases:
        print("\n".join(problems) or f"{len(cases)} cases of {len({c['agent'] for c in cases})} agents: valid")
        return 1 if problems else 0
    chosen = select(cases, args.case_id, args.skip_needs)
    rows = run_offline(chosen, cases_dir=cases_dir, verbose=args.verbose) if args.offline else run_live(chosen, args)
    result = {"mode": "offline" if args.offline else "live", "model": None if args.offline else args.model,
              "effort": args.effort, "label": args.label, "mention": args.mention,
              "date": datetime.now().isoformat(timespec="seconds"), "summary": summarize(rows), "cases": rows}
    path = None
    comparison = ""
    if args.baseline:
        baseline = find_baseline(args.baseline, RESULTS_DIR)
        comparison = compare(baseline, result) if baseline else f"no result labelled {args.baseline!r}"
    text = report(result, comparison)
    print(text)
    if not args.no_save:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        path = result_path(args.label, RESULTS_DIR)
        path.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        path.with_suffix(".md").write_text(text, encoding="utf-8")
        print(f"saved: {path} (+ .md)")
    return 0 if all(row["status"] != "failed" for row in rows) else 2


if __name__ == "__main__":
    sys.exit(main())
