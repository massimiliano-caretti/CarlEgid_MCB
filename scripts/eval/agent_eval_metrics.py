"""
Reading numbers and measuring the hand-off in the per-agent eval (scripts/eval/run_agent_eval.py).

Numbers: a written value read every plausible way (0,25 / 0.25 / 1.234,5 / 2.5e-3 / 3 × 10^-4 / 10⁻⁴) and compared
with the independent reference within its tolerance (number_found).

Delegation (fields ADDED to the result, nothing renamed: a result saved before them stays comparable):
  delegation_realised_rate   turns that delegated (to any agent, or answered in the main loop with the agent's own
                             tool) among the live turns expected to delegate;
  correct_agent_rate         among those, the share that delegated to the case's agent;
  delegations_by_source      how many delegations the MODEL made (its own delegate_task call) and how many CarlEgid
                             made (the harness: an explicit request the model ignored, a second false claim, or the
                             Agent Gate's first move), read from the run page's decisions ("harness_delegation"),
                             with the gate's tier per case ("agent_gate" decision);
  seconds_per_case           already there; --baseline LABEL compares every one of them (compare_delegation).
"""

from __future__ import annotations

import math
import re

# A written number: digits with "." / "," separators, thousands grouped by a space or an apostrophe, an exponent
NUMBER = re.compile(r"(?<![\w.])[-−+]?(?:\d{1,3}(?:[   ']\d{3})+|\d+)(?:[.,]\d+)*(?:[eE][-+−]?\d+)?")
SCIENTIFIC = re.compile(r"([-−+]?\d+(?:[.,]\d+)?)\s*[×x·*]\s*10\s*\^?\s*\(?([-−+]?\d+)")
SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
MODEL, HARNESS = "model", "harness"
DELEGATION_METRICS = ("delegation_realised_rate", "correct_agent_rate", "delegations_by_model",
                      "delegations_by_harness", "seconds_per_case")


# --------------------------------------------------------------------------- #
# Numbers
# --------------------------------------------------------------------------- #

def _readings(token: str) -> set[float]:
    """The values a written number may mean (1.234,5 / 1,234.5 / 0,25 / 0.25 / 2.5e-3 / 12 345)."""
    token = re.sub(r"[   ']", "", token.replace("−", "-"))
    mantissa, exponent = re.match(r"^(.*?)((?:[eE][-+]?\d+)?)$", token).groups()
    candidates = {mantissa.replace(",", ""), mantissa.replace(".", "").replace(",", ".")}
    if mantissa.count(",") == 1:
        candidates.add(mantissa.replace(".", "").replace(",", "."))
    if mantissa.count(".") == 1:
        candidates.add(mantissa.replace(",", ""))
    values = set()
    for candidate in candidates:
        try:
            values.add(float(candidate + exponent))
        except ValueError:
            continue
    return values


def numbers_in(text: str) -> list[float]:
    """Every value a text may contain (each written number read every plausible way, 3 × 10^-4 and 10⁻⁴ too)."""
    text = (text or "").translate(SUPERSCRIPTS)
    found = []
    for match in SCIENTIFIC.finditer(text):
        for mantissa in _readings(match.group(1)):
            found.append(mantissa * 10 ** int(match.group(2).replace("−", "-")))
    for match in NUMBER.finditer(text):
        found.extend(_readings(match.group(0)))
    return found


def number_found(expected: dict, text: str) -> bool:
    """The value (or one of its "also" forms: 12 % = 0.12, 2.7 km/s = 2700 m/s) is in the text within tolerance."""
    unit = str(expected.get("unit") or "")
    if unit and unit.lower() not in (text or "").lower():
        return False
    found = [value for value in numbers_in(text) if math.isfinite(value)]
    for value in [float(expected["value"])] + [float(v) for v in expected.get("also") or []]:
        tolerance = max(float(expected.get("tol") or 0) * (abs(value) / abs(float(expected["value"]))
                                                          if expected["value"] else 1),
                        abs(value) * float(expected.get("rel_tol") or 0))
        if any(abs(number - value) <= tolerance + 1e-12 for number in found):
            return True
    return False


# --------------------------------------------------------------------------- #
# Delegation: the hand-off and who made it
# --------------------------------------------------------------------------- #

def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def run_view_facts(view: dict) -> tuple[list[str], str, str]:
    """
    (agents offered, who delegated, the gate's tier) of a chat's run page view: the "on_demand_agents" decision lists
    the offers, a "harness_delegation" decision says CarlEgid made the call (else the model did, when one was made),
    the "agent_gate" decision carries the tier ("A mathematics auto (explicit request)"...).
    """
    offered, source, tier = [], "", ""
    for event in view.get("timeline") or []:
        data = event.get("data") or event              # the run page now flattens a decision's fields into the event
        kind = data.get("type")
        if kind == "on_demand_agents":
            offered = [offer.get("name") for offer in data.get("offered") or []]
        elif kind == "harness_delegation":
            source = HARNESS
        elif kind == "agent_gate" and not data.get("run"):
            tier = str(data.get("tier") or "")
    return offered, source, tier


def delegation_source(delegated: list[str], harness: str) -> str:
    """"harness" when CarlEgid made the call, "model" when the model did, "" without a delegation."""
    if not delegated:
        return ""
    return HARNESS if harness == HARNESS else MODEL


def delegation_block(rows: list[dict]) -> dict:
    """The delegation fields of a set of graded rows (live rows; offline rows have no delegation check)."""
    expected = [row for row in rows if (row.get("checks") or {}).get("delegated") is not None]
    realised = [row for row in expected if row["checks"]["delegated"] is True or row.get("delegated")]
    correct = [row for row in realised if row["checks"]["delegated"] is True]
    sources = [row.get("delegation_source") for row in rows]
    return {"delegation_realised_rate": _rate(len(realised), len(expected)),
            "correct_agent_rate": _rate(len(correct), len(realised)),
            "delegations_by_model": sources.count(MODEL), "delegations_by_harness": sources.count(HARNESS),
            "gate_tiers": {tier: sum(1 for row in rows if row.get("gate_tier") == tier)
                           for tier in sorted({str(row.get("gate_tier") or "") for row in rows} - {""})}}


def compare_delegation(baseline: dict, current: dict) -> list[str]:
    """Rows of the comparison table for the delegation metrics (a baseline saved without them shows None)."""
    old, new = baseline.get("summary") or {}, current.get("summary") or {}
    lines = ["", "| Delegation metric | Baseline | Now |", "|---|---:|---:|"]
    lines += [f"| {key} | {old.get(key)} | {new.get(key)} |" for key in DELEGATION_METRICS]
    agents = sorted(set(old.get("by_agent") or {}) | set(new.get("by_agent") or {}))
    for agent in agents:
        before, now = (old.get("by_agent") or {}).get(agent) or {}, (new.get("by_agent") or {}).get(agent) or {}
        lines.append(f"| {agent}: realised / correct agent | {before.get('delegation_realised_rate')} / "
                     f"{before.get('correct_agent_rate')} | {now.get('delegation_realised_rate')} / "
                     f"{now.get('correct_agent_rate')} |")
    return lines


def delegation_line(summary: dict) -> str:
    """One line of the report: the hand-off numbers of the run."""
    tiers = ", ".join(f"{tier} {count}" for tier, count in (summary.get("gate_tiers") or {}).items()) or "-"
    return (f"Delegation: realised {summary.get('delegation_realised_rate')} · correct agent "
            f"{summary.get('correct_agent_rate')} · by the model {summary.get('delegations_by_model')} · by CarlEgid "
            f"{summary.get('delegations_by_harness')} · gate tiers {tiers}")
