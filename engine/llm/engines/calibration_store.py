"""
The measurements of the engine calibration and the proposals made from them (block E2 of the engine selector).

    data/engine_calibration.json
    {"version": 1,
     "groups": {"<weights key>": {"model": "<the model users pick>", "kind": "ollama", "today": "ollama",
                                  "members": {"<engine>": "<the name these weights have on it>"},
                                  "weights": {"path": "...", "size": 123},
                                  "twin": {"engine": "llamacpp", "target": "...", "file": "...", "quant": "Q4_K_M",
                                           "draft": "draft-mtp", "text_only": true, "path": "..."},   # optional
                                  "pack": {"engine": "strata", "target": "...@strata", "file": "...", "pack": true,
                                           "note": "...", "path": "..."},                             # optional
                                  "results": {"<engine>": {Result}}}},
     "proposals": {"<id>": {Proposal, "twin": {...} when it proposes the twin, "pack": {...} the Strata pack}}}

A group is one set of weights (identity.py: the same GGUF file) and the engines that serve it; a result is one engine's
measure of it on this machine (machine key, engine build, when; time to first token, decode and prompt tokens per
second, the cold load). Results are CarlEgid's own measurements: re-measured by themselves, never the user's data.
A group with a "twin" (an optional key, since 2026-12-08) is an Ollama model whose llama.cpp member is another file of
it that the owner declared (llamacpp.local_models.<name>.same_as): its key is "<blob key>+<twin key>", so the blob's
own group keeps its own measures, and an older CarlEgid keeps "twin" as an unknown key. A group with a "pack" (an
optional key, since 2026-12-09) is a model whose Strata member is another file the owner declared
(remote_models.strata.same_as, a Strata pack in another quantisation): its key ends in "+<pack key>", the same way.

Versions (the file is read only when the selector is on; the previous CarlEgid never reads it):
  - no file, an unreadable file or not a mapping: no calibration (rewritten at the next measurement);
  - no "version" with "groups" / "proposals": version 1 (written back once, idempotent);
  - a NEWER version: ignored as a whole (an unknown file) and never rewritten, so going back to an older CarlEgid
    never loses a newer one's measurements; this version then does not calibrate;
  - entries that are not mappings are dropped; unknown keys are kept.

A measure that cannot lie (RT-4, since 2026-12-18, still version 1: optional keys an older CarlEgid keeps unread):
  - a result carries, besides the medians the previous CarlEgid reads (ttft_s, decode_tps, prompt_tps: the warm
    requests'; load_s: the cold loads'), "cold" and "warm" ({metric: {median, p95, n}}), "outcomes" (how many requests
    of each kind, calibration_probe.OUTCOMES), "conditions" (context, free VRAM, what else was resident, the machine's
    fingerprint) and "method" (calibration_probe.METHOD; a measure of an earlier method is taken again, and an open
    proposal made from such measures is dropped);
  - "results" holds only VALID measures: a failed attempt goes to the group's "attempts" (engine -> the last failed
    Result, its "reason" one of calibration_probe.OUTCOMES, "failures" counted since the last valid one) and never
    replaces the last valid one;
  - "valid" (machine -> engine -> Result) keeps the last valid measure per engine, model (the group) and machine:
    "results" is the current machine's (activate), and a failed result an older CarlEgid wrote over a valid one is
    moved to "attempts" with the valid one put back (migrate: automatic, idempotent, at every read).
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from engine.core.atomic_write import atomic_write
from engine.llm.engines.calibration_probe import METHOD

logger = logging.getLogger(__name__)

FILE_NAME = "engine_calibration.json"
VERSION = 1
MAX_MACHINES = 4                                 # the machines whose last valid measures a group keeps
OPEN, ACCEPTED, DISMISSED = "open", "accepted", "dismissed"
STATUSES = (OPEN, ACCEPTED, DISMISSED)


@dataclass
class Result:
    """One engine's measure of one set of weights on this machine."""
    engine: str
    target: str                                  # the name the engine serves these weights as
    ok: bool
    machine: str = ""                            # engine.llm.speeds.store.machine_key: another machine measures again
    build: str = ""                              # the engine's build (version, binary, start command)
    measured_at: float = 0.0
    error: str = ""                              # why it could not be measured ("" = measured)
    ttft_s: float = 0.0                          # time to the first token, median of the prompts
    decode_tps: float = 0.0                      # tokens written per second after the first, median
    prompt_tps: float = 0.0                      # prompt tokens read per second (the longest prompt)
    load_s: float = 0.0                          # cold start to the first answer, median of the cold loads: the switch
    samples: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""                             # why it failed: calibration_probe.OUTCOMES ("" = measured)
    method: int = METHOD                         # how it was measured; a stored one without it: 0 (one sample per
                                                 # prompt, before RT-4), measured again
    cold: dict[str, Any] = field(default_factory=dict)       # metric -> {median, p95, n} of the first requests
    warm: dict[str, Any] = field(default_factory=dict)       # metric -> {median, p95, n} of the requests after them
    outcomes: dict[str, int] = field(default_factory=dict)   # outcome -> requests
    conditions: dict[str, Any] = field(default_factory=dict)  # context, free VRAM, resident, fingerprint

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Any) -> "Result | None":
        if not isinstance(raw, dict) or not raw.get("engine"):
            return None
        known = {key: raw[key] for key in cls.__dataclass_fields__ if key in raw}
        try:
            result = cls(**known)
            for name in ("measured_at", "ttft_s", "decode_tps", "prompt_tps", "load_s"):
                setattr(result, name, float(getattr(result, name) or 0.0))
            result.method = int(raw.get("method") or 0)
            for name in ("cold", "warm", "outcomes", "conditions"):
                if not isinstance(getattr(result, name), dict):
                    setattr(result, name, {})
        except (TypeError, ValueError):
            return None
        result.ok = bool(result.ok) and result.decode_tps > 0 and result.ttft_s > 0
        return result


def empty() -> dict[str, Any]:
    return {"version": VERSION, "groups": {}, "proposals": {}}


def _mappings(raw: Any) -> dict[str, dict]:
    return {str(key): value for key, value in raw.items() if isinstance(value, dict)} if isinstance(raw, dict) else {}


def migrate(raw: Any) -> tuple[dict[str, Any], bool, bool]:
    """(the data in the current shape, whether to write it back, whether this version may write the file at all).
    Idempotent: migrate(migrate(x)[0]) changes nothing."""
    if not isinstance(raw, dict):
        return empty(), raw is not None, True
    version = raw.get("version")
    if isinstance(version, int) and version > VERSION:          # a newer CarlEgid's file: ignored, never rewritten
        return empty(), False, False
    groups = {}
    for key, group in _mappings(raw.get("groups")).items():
        groups[key] = _valid_only({**group, "members": {str(k): str(v) for k, v in (group.get("members") or {}).items()
                                                        if isinstance(v, str)}
                                   if isinstance(group.get("members"), dict) else {},
                                   "results": _mappings(group.get("results"))})
    proposals = {key: value for key, value in _mappings(raw.get("proposals")).items()
                 if value.get("status") in STATUSES and not _outdated(value)}
    extra = {key: value for key, value in raw.items() if key not in ("version", "groups", "proposals")}
    data = {**extra, "version": VERSION, "groups": groups, "proposals": proposals}
    return data, data != raw, True


def _outdated(proposal: dict[str, Any]) -> bool:
    """An OPEN proposal made from measures of an earlier method (or of an unknown one): not shown any more, the
    engines are measured again and propose anew. What the owner decided stays."""
    if proposal.get("status") != OPEN:
        return False
    return any(int(raw.get("method") or 0) < METHOD for raw in _mappings(proposal.get("measured")).values())


def _ok(raw: Any) -> bool:
    found = Result.from_dict(raw)
    return found is not None and found.ok


def _at(raw: Any) -> float:
    try:
        return float((raw or {}).get("measured_at") or 0.0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def _keep_valid(group: dict[str, Any], raw: dict[str, Any]) -> None:
    """`raw` (a valid result) as the last valid one of its engine and machine (the newest wins; its samples left in
    "results" only, to keep the file small); MAX_MACHINES kept."""
    machines = group.setdefault("valid", {})
    mine = machines.setdefault(str(raw.get("machine") or ""), {})
    if _at(raw) >= _at(mine.get(raw["engine"])):
        mine[raw["engine"]] = {key: value for key, value in raw.items() if key != "samples"}
    for machine in sorted(machines, key=lambda name: max(map(_at, machines[name].values()), default=0.0))[
            :max(0, len(machines) - MAX_MACHINES)]:
        machines.pop(machine, None)


def _keep_failed(group: dict[str, Any], raw: dict[str, Any]) -> None:
    """`raw` (a failed result) as its engine's last failed attempt, unless a newer one is there already."""
    attempts = group.setdefault("attempts", {})
    known = attempts.get(raw.get("engine"))
    if isinstance(known, dict) and _at(known) > _at(raw):
        return                                   # a newer one is there already
    failures = int(known.get("failures") or 1) + 1 if isinstance(known, dict) else int(raw.get("failures") or 1)
    attempts[str(raw["engine"])] = {**raw, "ok": False, "reason": str(raw.get("reason") or "runtime_error"),
                                    "failures": failures}


def _valid_only(group: dict[str, Any]) -> dict[str, Any]:
    """The group with only valid measures in "results" (an older CarlEgid writes failed ones there): each failed one
    moved to "attempts", the engine's last valid measure of that machine put back; each valid one kept in "valid".
    Idempotent."""
    group["valid"] = {str(machine): _mappings(engines) for machine, engines in _mappings(group.get("valid")).items()}
    group["attempts"] = _mappings(group.get("attempts"))
    for engine, raw in list(group["results"].items()):
        raw = {**raw, "engine": raw.get("engine") or engine}
        if _ok(raw):
            _keep_valid(group, raw)
            continue
        _keep_failed(group, raw)
        back = (group["valid"].get(str(raw.get("machine") or "")) or {}).get(engine)
        if back is not None and _ok(back):
            group["results"][engine] = back
        else:
            group["results"].pop(engine, None)
    for name in ("valid", "attempts"):
        if not group[name]:
            group.pop(name)
    return group


class CalibrationStore:
    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / FILE_NAME
        self._data: dict[str, Any] = empty()
        self._mtime: int | None = None
        self.writable = True

    # ------------------------------------------------------------------ file
    def data(self) -> dict[str, Any]:
        """The file's content (read again only when its mtime changed)."""
        try:
            mtime = os.stat(self.path).st_mtime_ns
        except OSError:
            self._data, self._mtime, self.writable = empty(), None, True
            return self._data
        if mtime == self._mtime:
            return self._data
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:                    # unreadable: no calibration, rewritten when measured
            logger.warning("Engine calibration not read (%s): %s", self.path, exc)
            raw = None
        data, changed, self.writable = migrate(raw)
        if not self.writable:
            logger.info("%s was written by a newer CarlEgid: ignored, not calibrated here", self.path)
        if changed and raw is not None:
            self._write(data)
        else:
            self._data, self._mtime = data, mtime
        return self._data

    def _write(self, data: dict[str, Any]) -> bool:
        if not self.writable:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
        self._data = data
        try:
            self._mtime = os.stat(self.path).st_mtime_ns
        except OSError:
            self._mtime = None
        return True

    def _change(self, edit) -> bool:
        data = json.loads(json.dumps(self.data()))              # a copy: the cached data change only when written
        edit(data)
        return self._write(data)

    # ------------------------------------------------------------------ groups and results
    def groups(self) -> dict[str, dict]:
        return self.data()["groups"]

    def result(self, key: str, engine: str) -> Result | None:
        return Result.from_dict(((self.groups().get(key) or {}).get("results") or {}).get(engine))

    def results(self, key: str) -> dict[str, Result]:
        found = {}
        for engine, raw in ((self.groups().get(key) or {}).get("results") or {}).items():
            result = Result.from_dict(raw)
            if result is not None:
                found[engine] = result
        return found

    def put_group(self, key: str, *, model: str, kind: str, today: str, members: dict[str, str],
                  weights: dict[str, Any], twin: dict[str, Any] | None = None,
                  pack: dict[str, Any] | None = None) -> bool:
        """The group as found now (its results kept; "twin" only when llama.cpp's member is a twin, "pack" only when
        Strata's member is another file the owner declared)."""
        def edit(data):
            group = data["groups"].setdefault(key, {"results": {}})
            group.update(model=model, kind=kind, today=today, members=dict(members), weights=dict(weights))
            for name, value in (("twin", twin), ("pack", pack)):
                if value:
                    group[name] = dict(value)
                else:
                    group.pop(name, None)
        return self._change(edit)

    def put_result(self, key: str, result: Result) -> bool:
        """A valid result becomes its engine's measure (and the last valid one of its machine); a failed one is only
        recorded as the engine's last failed attempt: the last valid measure stays."""
        raw = result.to_dict()

        def edit(data):
            group = data["groups"].setdefault(key, {"members": {}, "results": {}})
            group.setdefault("results", {})
            if result.ok and _ok(raw):
                group["results"][result.engine] = raw
                _keep_valid(group, raw)
                (group.get("attempts") or {}).pop(result.engine, None)
            else:
                _keep_failed(group, raw)
        return self._change(edit)

    def valid(self, key: str, engine: str, machine: str) -> Result | None:
        """The last valid measure of `engine` for the group on `machine` (None = none)."""
        group = self.groups().get(key) or {}
        found = Result.from_dict((group.get("results") or {}).get(engine))
        if found is not None and found.ok and found.machine == machine:
            return found
        found = Result.from_dict(((group.get("valid") or {}).get(machine) or {}).get(engine))
        return found if found is not None and found.ok else None

    def attempt(self, key: str, engine: str) -> Result | None:
        """The engine's last failed attempt since its last valid measure (None = none)."""
        return Result.from_dict(((self.groups().get(key) or {}).get("attempts") or {}).get(engine))

    def attempts(self) -> list[dict[str, Any]]:
        """Every last failed attempt, for the status: group, model, engine, reason, error, when, failures."""
        return [{"group": key, "model": group.get("model", ""), "engine": engine, "reason": raw.get("reason", ""),
                 "error": raw.get("error", ""), "measured_at": raw.get("measured_at"),
                 "failures": raw.get("failures", 1)}
                for key, group in self.groups().items() for engine, raw in (group.get("attempts") or {}).items()]

    def activate(self, machine: str) -> bool:
        """This machine's last valid measures as the groups' results (a data folder back on a machine measured
        before); written only when something changes."""
        def swaps(data) -> bool:
            changed = False
            for group in data["groups"].values():
                for engine, raw in ((group.get("valid") or {}).get(machine) or {}).items():
                    current = (group.get("results") or {}).get(engine) or {}
                    if current.get("machine") != machine and _ok(raw):
                        group.setdefault("results", {})[engine] = dict(raw)
                        changed = True
            return changed

        if not machine or not swaps(json.loads(json.dumps(self.data()))):
            return False
        return self._change(swaps)

    # ------------------------------------------------------------------ proposals
    def proposals(self) -> dict[str, dict]:
        return self.data()["proposals"]

    def put_proposal(self, proposal: dict[str, Any]) -> bool:
        def edit(data):
            data["proposals"][proposal["id"]] = proposal
        return self._change(edit)

    def drop_proposals(self, ids: list[str]) -> bool:
        if not ids:
            return False

        def edit(data):
            for proposal_id in ids:
                data["proposals"].pop(proposal_id, None)
        return self._change(edit)

    def decide(self, proposal_id: str, status: str, user: str) -> dict[str, Any] | None:
        """An open proposal accepted or dismissed (None: unknown or not open)."""
        proposal = self.proposals().get(proposal_id)
        if proposal is None or proposal.get("status") != OPEN or status not in (ACCEPTED, DISMISSED):
            return None
        decided = {**proposal, "status": status, "decided_at": time.time(), "decided_by": user}
        return decided if self.put_proposal(decided) else None


__all__ = ["ACCEPTED", "CalibrationStore", "DISMISSED", "FILE_NAME", "MAX_MACHINES", "OPEN", "Result", "STATUSES",
           "VERSION", "empty", "migrate"]
