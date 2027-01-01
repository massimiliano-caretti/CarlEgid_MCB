"""
The verdict contract between the trials and scripts/trials/adopt.py (agent A's, 2026-12-11): every trial that judges
switches leaves its verdicts in the run folder's switch_verdicts.jsonl, one JSON object a line:

    {"switch": "<setting key>", "trial": "<trial id>", "verdict": "adopt" | "keep_off" | "not_measured",
     "reason": "<plain words>", "evidence": "<relative path of the result file or a short figure>",
     "value": "<the on value adopt sets: true, auto, caveat...>"}

"value" is an extra field (the contract's five are always there): the value of the screen's on arm, so a switch whose
"on" is not `true` (auto, caveat, note, both...) is switched to what was measured. The run folder's file is written by
the runner (run_all.py: one writer, a lock for the two lanes and for a trial writing beside it): a trial's lines are
replaced when it runs again (--rerun), so the file holds one line per switch and trial. A trial's own verdicts are
first written beside its result as <trial>.verdicts.json (a list of the same objects); the runner moves them in, and
writes not_measured for each covered switch of a trial that was skipped, stopped or wrote none.
"""

from __future__ import annotations

import fcntl
import json
import threading
from pathlib import Path

FILE = "switch_verdicts.jsonl"
FIELDS = ("switch", "trial", "verdict", "reason", "evidence")
VERDICTS = ("adopt", "keep_off", "not_measured")
DECIDED_BY = "LAB-2c rule"           # OFF-Q: an adopt / keep_off reason is trial_rule.decide()'s, or the row is refused
_LOCK = threading.Lock()


def check_decided(verdict: str, reason: str) -> None:
    """Refuse a verdict a wrapper decided alone (OFF-Q: the one rule is scripts/trials/trial_rule.py)."""
    if verdict not in VERDICTS:
        raise ValueError(f"verdict {verdict!r}: one of {VERDICTS}")
    if verdict != "not_measured" and not str(reason).startswith(DECIDED_BY):
        raise ValueError(f"verdict {verdict!r} not decided by trial_rule (its reason must start {DECIDED_BY!r})")


def row(switch: str, trial: str, verdict: str, reason: str, evidence: str = "", value: str = "true") -> dict:
    check_decided(verdict, reason)
    return {"switch": switch, "trial": trial, "verdict": verdict, "reason": " ".join(str(reason).split())[:600],
            "evidence": str(evidence)[:300], "value": str(value)}


def trial_file(out: Path, trial: str) -> Path:
    return out / f"{trial}.verdicts.json"


def write_trial(out: Path, trial: str, rows: list[dict]) -> Path:
    """A trial wrapper's own verdicts, beside its result (the runner moves them into FILE)."""
    path = trial_file(out, trial)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


def read_trial(out: Path, trial: str) -> list[dict]:
    try:
        found = json.loads(trial_file(out, trial).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in found if isinstance(item, dict) and all(key in item for key in FIELDS)] \
        if isinstance(found, list) else []


def read(out: Path) -> list[dict]:
    path = out / FILE
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and all(key in item for key in FIELDS):
            rows.append(item)
    return rows


def read_all(out: Path) -> list[dict]:
    """The run folder's file and every trial folder's (agent A's trials write <out>/<trial>/switch_verdicts.jsonl,
    which adopt.py reads too): the contract's fields filled where a row leaves one out."""
    rows = read(out)
    for path in sorted(out.glob(f"*/**/{FILE}")):
        trial = path.parent.relative_to(out).parts[0]
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("switch") and item.get("verdict") in VERDICTS:
                rows.append({"trial": trial, "reason": "", "evidence": "", "value": "true", **item})
    return rows


def replace_trial(out: Path, trial: str, rows: list[dict]) -> Path:
    """FILE with the trial's earlier lines replaced by `rows` (a lock: the two lanes, a wrapper writing beside)."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / FILE
    with _LOCK, (out / (FILE + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        kept = [item for item in read(out) if item.get("trial") != trial]
        text = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in kept + rows)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    return path


def complete(trial: str, switches: tuple[str, ...], found: list[dict], why: str) -> list[dict]:
    """Every covered switch has a line: the trial's own, else not_measured with why (skipped, stopped, none)."""
    have = {item["switch"]: item for item in found if item.get("trial") == trial}
    rows = [have[switch] if switch in have else row(switch, trial, "not_measured", why) for switch in switches]
    return rows + [item for item in found if item["switch"] not in switches and item.get("trial") == trial]


def counts(rows: list[dict]) -> dict[str, int]:
    return {verdict: sum(1 for item in rows if item["verdict"] == verdict) for verdict in VERDICTS}


def plain_words(rows: list[dict]) -> list[str]:
    """The end of the run in plain words: what will be switched on (scripts/trials/adopt.py), what stays off, what
    could not be measured and why."""
    found = counts(rows)
    lines = [f"Switches judged: {len(rows)} ({found['adopt']} to switch on, {found['keep_off']} stay off, "
             f"{found['not_measured']} not measured), one line each in {FILE}."]
    adopt = [f"{item['switch']} = {item.get('value', 'true')}" for item in rows if item["verdict"] == "adopt"]
    if adopt:
        lines.append("To switch on (no loss and a gain in its trial; adopt.py does it): " + ", ".join(adopt) + ".")
    reasons: dict[str, list[str]] = {}
    for item in rows:
        if item["verdict"] == "not_measured":
            reasons.setdefault(item["reason"].split(":")[0][:90], []).append(item["switch"])
    for why, names in sorted(reasons.items(), key=lambda pair: -len(pair[1])):
        lines.append(f"Not measured ({why}): {', '.join(sorted(names))}.")
    return lines
