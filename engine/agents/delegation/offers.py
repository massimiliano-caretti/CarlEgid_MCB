"""
What the model did with the agents offered in a turn (I185), the tie-break lines, and the delegation report.

The on-demand decision (engine/domains/framework/on_demand.py) records what was offered and why; nothing recorded what the model
did with it. At the end of a turn the "delegation" part of the run says, per offered agent, chosen / ignored / another
agent chosen, with the reason of the offer, plus the outcome of every delegation (status, steps, retry, acceptance).
A turn that REGENERATES the previous answer marks the previous turn's offers with a misroute signal (same design as
engine/agents/strategy/route_outcomes.py). scripts/bench/profile_runs.py --delegation prints rates per agent and per offer reason:
the data that tunes MAX_OFFERS, MARGIN and the triggers (rates, never absolute numbers: hardware- and
model-agnostic). Recording never changes a prompt; agent.delegation_outcomes: false records nothing.

Tie-break: when two or more agents are offered, the turn note adds each one's `boundary` line (what it owns vs its
neighbours, DomainAgent.boundary); one offer, or offers without boundaries = the note as before.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

PART = "delegation"
CHOSEN, IGNORED, OTHER = "chosen", "ignored", "other"
REGENERATE = "regenerate"
TIE_BREAK_TITLE = "When more than one fits, choose by what each one owns:"


# --------------------------------------------------------------------------- #
# Tie-break
# --------------------------------------------------------------------------- #

def tie_break_lines(offered: list, boundaries: dict[str, str]) -> list[str]:
    """The boundary lines of the offered agents ([] with fewer than two offers or no boundary at all)."""
    if len(offered) < 2:
        return []
    lines = [f"- {offer.name}: {boundaries[offer.name]}" for offer in offered if boundaries.get(offer.name)]
    return [TIE_BREAK_TITLE, *lines] if lines else []


# --------------------------------------------------------------------------- #
# Record of a turn
# --------------------------------------------------------------------------- #

def offer_outcomes(offers: list, delegated: list[str]) -> list[dict]:
    """Per offered agent: chosen (delegated to), other (another agent was chosen) or ignored (no delegation)."""
    rows = []
    for offer in offers:
        outcome = CHOSEN if offer.name in delegated else OTHER if delegated else IGNORED
        rows.append({"name": offer.name, "kind": getattr(offer, "kind", ""), "reason": getattr(offer, "reason", ""),
                     "outcome": outcome})
    return rows


def turn_part(turn: Any, previous: dict | None = None, regenerate: bool = False) -> dict:
    """The "delegation" part of the run: offers with their outcome, delegations, signal on the previous turn."""
    delegated = turn.delegated_agents()
    part = {"offers": offer_outcomes(turn.offers, delegated),
            "delegations": [{key: outcome.get(key) for key in ("agent", "kind", "status", "steps", "max_steps",
                                                                "tool_calls", "failed_calls", "retried", "accepted",
                                                                "unverified", "computed", "seconds", "helper_of", "run_id")}
                            for outcome in turn.outcomes]}
    if regenerate and previous and (previous.get("offers") or previous.get("delegations")):
        part["signals"] = [REGENERATE]
        part["previous"] = {"offers": previous.get("offers") or [], "delegations": previous.get("delegations") or []}
    return part


def previous_part(task_store: Any, conversation_id: str) -> dict:
    """The delegation part of the conversation's previous run ({} when none; the running run is skipped)."""
    try:
        rows = task_store.runs(conversation_id)
        if rows and rows[-1].get("status") == "running":
            rows = rows[:-1]
        return dict(task_store.state(rows[-1]["id"]).get(PART) or {}) if rows else {}
    except Exception as exc:
        logger.debug("Previous delegation part not read: %s", exc)
        return {}


def record(recorder: Any, turn: Any, settings: Any, previous: dict | None = None, regenerate: bool = False) -> None:
    """End of the turn: the part and one run-page decision (only when something was offered or delegated)."""
    from engine.agents.delegation.options import outcomes_enabled

    if recorder is None or turn is None or not outcomes_enabled(settings):
        return
    try:
        part = turn_part(turn, previous, regenerate)
        if not (part["offers"] or part["delegations"] or part.get("signals")):
            return
        recorder.set_part(PART, part)
        summary = ", ".join(f"{row['name']} {row['outcome']}" for row in part["offers"]) or "no offer"
        done = ", ".join(f"{d['agent']} {d['status']}" + (" retried" if d.get("retried") else "")
                         for d in part["delegations"]) or "none"
        recorder.decision(PART, f"offers: {summary}; delegations: {done}", **part)
    except Exception as exc:                     # the run page is a help: never a reason to fail the turn
        logger.debug("Delegation part not recorded: %s", exc)


# --------------------------------------------------------------------------- #
# Report (scripts/bench/profile_runs.py --delegation)
# --------------------------------------------------------------------------- #

def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def stop_status(delegation: dict) -> str:
    """
    The status of a recorded delegation, telling the turn's time from the step limit in records written before the
    time_limit status existed (G:001.0346): "step_limit" with steps left of a run that was not retried was the chat
    turn's time (live 2026-11-14/16: 7/16 and 9/16 steps after 350-440 s of a 300 s turn). A retried run's budget was
    recorded without the retry's own limit, so it keeps its label.
    """
    status = str(delegation.get("status") or "")
    try:
        steps, limit = int(delegation.get("steps") or 0), int(delegation.get("max_steps") or 0)
    except (TypeError, ValueError):
        return status
    if status == "step_limit" and not delegation.get("retried") and 0 < steps < limit:
        return "time_limit"
    return status


def delegation_rates(parts: list[dict]) -> dict:
    """Rates over many runs' delegation parts: per agent and per offer reason."""
    agents: dict[str, dict] = {}
    reasons: dict[str, dict] = {}
    for part in parts:
        for offer in part.get("offers") or []:
            row = agents.setdefault(offer.get("name") or "?", _agent_row())
            row["offered"] += 1
            row[offer.get("outcome") or IGNORED] = row.get(offer.get("outcome") or IGNORED, 0) + 1
            by_reason = reasons.setdefault(offer.get("reason") or "?", {"offered": 0, CHOSEN: 0})
            by_reason["offered"] += 1
            by_reason[CHOSEN] += offer.get("outcome") == CHOSEN
        for delegation in part.get("delegations") or []:
            row = agents.setdefault(delegation.get("agent") or "?", _agent_row())
            row["delegations"] += 1
            row["incomplete"] += delegation.get("status") != "finished"
            stop = stop_status(delegation)
            row["step_limit"] += stop == "step_limit"
            row["time_limit"] += stop == "time_limit"
            row["retried"] += bool(delegation.get("retried"))
            row["not_accepted"] += delegation.get("accepted") is False
            row["not_verified"] += delegation.get("accepted") is not False and bool(delegation.get("unverified"))
        if REGENERATE in (part.get("signals") or []):
            previous = part.get("previous") or {}
            for name in {o.get("name") for o in previous.get("offers") or []} | {
                    d.get("agent") for d in previous.get("delegations") or []}:
                agents.setdefault(name or "?", _agent_row())["misroutes"] += 1
    for row in agents.values():
        row["choice_rate"] = _rate(row[CHOSEN], row["offered"])
        row["incomplete_rate"] = _rate(row["incomplete"], row["delegations"])
        row["retry_rate"] = _rate(row["retried"], row["delegations"])
    for row in reasons.values():
        row["choice_rate"] = _rate(row[CHOSEN], row["offered"])
    return {"agents": dict(sorted(agents.items(), key=lambda item: (-item[1]["offered"] - item[1]["delegations"],
                                                                     item[0]))),
            "reasons": reasons}


def _agent_row() -> dict:
    return {"offered": 0, CHOSEN: 0, IGNORED: 0, OTHER: 0, "delegations": 0, "incomplete": 0, "step_limit": 0,
            "time_limit": 0, "retried": 0, "not_accepted": 0, "not_verified": 0, "misroutes": 0}


def format_report(parts: list[dict]) -> str:
    """Markdown report of delegation_rates."""
    rates = delegation_rates(parts)
    lines = ["# Delegation outcomes", "",
             f"{len(parts)} turns with offered agents or delegations.",
             "choice = the model delegated to the offered agent; incomplete = the run did not finish; time limit = "
             "the chat turn's time ran out; misroutes = the next turn regenerated the answer.", ""]
    if not rates["agents"]:
        return "\n".join(lines + ["No delegation recorded yet."]) + "\n"

    def pct(value: float | None) -> str:
        return "-" if value is None else f"{value:.0%}"

    lines += ["| Agent | Offered | Chosen | Ignored | Other | Choice | Delegations | Incomplete | Step limit | Time limit "
              "| Retried | Not accepted | Not verified | Misroutes |", "|---|" + "---:|" * 13]
    for name, row in rates["agents"].items():
        lines.append(f"| {name} | {row['offered']} | {row[CHOSEN]} | {row[IGNORED]} | {row[OTHER]} | "
                     f"{pct(row['choice_rate'])} | {row['delegations']} | {row['incomplete']} | {row['step_limit']} | "
                     f"{row['time_limit']} | "
                     f"{row['retried']} | {row['not_accepted']} | {row['not_verified']} | {row['misroutes']} |")
    lines += ["", "| Offer reason | Offered | Chosen | Choice |", "|---|---:|---:|---:|"]
    for reason, row in sorted(rates["reasons"].items()):
        lines.append(f"| {reason} | {row['offered']} | {row[CHOSEN]} | {pct(row['choice_rate'])} |")
    return "\n".join(lines) + "\n"
