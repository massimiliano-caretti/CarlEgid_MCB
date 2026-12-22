"""
The learning data set of the reasoning layer, with its guards (RSN-DATA: the contract and the builder now; any
fine-tuning DEFERRED until >= 1,000 informative rows AND RSN-10 showing a gain at equal budget).

Rows come ONLY from lab and pilot runs (the user's <data>/lab/<user>/runs.jsonl, experience/sources.py): never a chat,
never the lab's scripted reference agent. One row per seeded run, version DATA_VERSION:

  {"data_version", "row_id", "source", "case_id", "set", "seed", "arm", "model",
   "feature_version", "features": the structure's flags and counts (representation.features(); no free text),
   "hint": {"kind": method | experience | assistant | silence, "id": "<id>@<version>" ("" for silence),
            "library_version", "memory_version", "slot_rule"},
   "alternatives": {"methods": the admissible methods, "experiences": the admissible experiences},
   "outcome": {"verified", "failure_kind"}, "cost": {"seconds", "tokens", "hint_tokens"},
   "effect": +1 | -1 | 0 | null,
   "family", "repository": only when the record carries them (RSN-M2's pilot: the problem's family, its repository;
                           the ranker's split keeps a family on one side, ranker/training.py)}

The SIGNED EFFECT pairs a row that had a hint with the silent run of the same case, seed and model: +1 the hint run
was verified and the silent one not, -1 the reverse (a hint that made it worse is kept, with its sign), 0 the same,
null with no silent pair. Informative rows: effect +1 or -1.

Guards: every string goes through the privacy scrubber (secrets, the home folder, personal identifiers, e-mail
addresses); the build FAILS (LeakError) when any unseen lab task (eval/lab/task_split.json) or held-out reasoning
problem (eval/reasoning/split.json) appears anywhere in a row, whatever field carries it; the set is versioned (a
manifest with the data and feature versions, the row count and a digest of the rows).
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from engine.agents.reasoning.experience import sources

DATA_VERSION = 1
HINT_KINDS = ("method", "experience", "assistant", "silence")
PASSED_THROUGH = ("family", "repository")     # a pilot record's problem family and repository (the ranker's split)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


class LeakError(ValueError):
    """An unseen or held-out task id entered the learning data: the build fails."""


def scrub(text: str) -> str:
    """The privacy scrubber: secrets and the home folder (the Workflow Examples' scrub), personal identifiers
    (engine/security/privacy/sensitive.py) and e-mail addresses."""
    from engine.agents.tool_choice.workflow_examples import scrub as mask_secrets_and_home
    from engine.security.privacy.sensitive import mask_identifiers

    return EMAIL.sub("[e-mail masked]", mask_identifiers(mask_secrets_and_home(text)).text)


def _scrubbed(value: Any) -> Any:
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {_scrubbed(k) if isinstance(k, str) else k: _scrubbed(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrubbed(v) for v in value]
    return value


def usable(record: dict, excluded: frozenset[str]) -> bool:
    """A lab or pilot run of the real model on a task nothing is held out from (verified or not: failures teach)."""
    return (record.get("format") == sources.RECORD_FORMAT and record.get("source") in sources.SOURCES
            and bool(record.get("live")) and record.get("model") not in sources.SCRIPTED_MODELS
            and record.get("case_id") not in excluded and record.get("set") != "unseen")


def hint_of(exposure: dict) -> dict[str, Any]:
    kind = exposure.get("hint_source") if exposure.get("hint_sent") else "silence"
    return {"kind": kind if kind in HINT_KINDS else "silence", "id": str(exposure.get("chosen") or "")
            if exposure.get("hint_sent") else "", "library_version": str(exposure.get("library_version") or ""),
            "memory_version": str(exposure.get("memory_version") or ""), "slot_rule": str(exposure.get("slot_rule") or "")}


def row_of(record: dict) -> dict[str, Any]:
    exposure = record.get("exposure") or {}
    features = {k: v for k, v in (exposure.get("features") or {}).items() if isinstance(v, (int, float))}
    key = json.dumps([record.get("case_id"), record.get("seed"), record.get("arm"), record.get("model")])
    return {"data_version": DATA_VERSION, "row_id": hashlib.sha256(key.encode()).hexdigest()[:16],
            "source": record.get("source"), "case_id": record.get("case_id"), "set": record.get("set") or "",
            "seed": record.get("seed"), "arm": str(record.get("arm") or ""), "model": str(record.get("model") or ""),
            "feature_version": int(features.get("feature_version") or 0), "features": features,
            "hint": hint_of(exposure),
            "alternatives": {"methods": list(exposure.get("admissible") or []),
                             "experiences": sorted(exposure.get("experience_scores") or {})},
            "outcome": {"verified": bool(record.get("verified")), "failure_kind": str(exposure.get("failure_kind") or "")},
            "cost": {"seconds": float(record.get("seconds") or 0), "tokens": int(record.get("tokens") or 0),
                     "hint_tokens": int(exposure.get("hint_tokens") or 0)},
            "effect": None, **{key: str(record[key]) for key in PASSED_THROUGH if record.get(key)}}


def signed_effects(rows: list[dict]) -> None:
    """Each hinted row's effect against the silent run of the same case, seed and model (module docstring)."""
    silent = {(r["case_id"], r["seed"], r["model"]): r["outcome"]["verified"] for r in rows
              if r["hint"]["kind"] == "silence"}
    for row in rows:
        pair = silent.get((row["case_id"], row["seed"], row["model"]))
        if row["hint"]["kind"] != "silence" and pair is not None:
            row["effect"] = int(row["outcome"]["verified"]) - int(pair)


def check(rows: list[dict], excluded: frozenset[str]) -> None:
    """LeakError when an unseen or held-out id appears anywhere in the rows (any field, any depth)."""
    text = json.dumps(rows, ensure_ascii=False)
    found = sorted(i for i in excluded if i and i in text)
    if found:
        raise LeakError(f"{len(found)} unseen or held-out task id(s) in the learning data: build refused")


def build(records: list[dict], excluded: frozenset[str] | None = None) -> tuple[list[dict], dict[str, Any]]:
    """(rows, manifest) of the usable runs; LeakError when the guard finds a held-out id in the result."""
    excluded = sources.excluded_ids() if excluded is None else excluded
    rows = [_scrubbed(row_of(r)) for r in records if usable(r, excluded)]
    signed_effects(rows)
    rows.sort(key=lambda r: (str(r["case_id"]), int(r["seed"] or 0), r["arm"], r["model"]))
    check(rows, excluded)
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    manifest = {"data_version": DATA_VERSION, "feature_versions": sorted({r["feature_version"] for r in rows}),
                "rows": len(rows), "informative": sum(1 for r in rows if r["effect"] in (1, -1)),
                "hint_kinds": {k: sum(1 for r in rows if r["hint"]["kind"] == k) for k in HINT_KINDS},
                "digest": digest, "excluded_ids": len(excluded)}
    return rows, manifest
