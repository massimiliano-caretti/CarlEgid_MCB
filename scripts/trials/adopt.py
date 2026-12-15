"""
After a trials run, the verdicts become the next version's defaults (owner 2026-12-11: a switch whose trial shows no
loss and a gain is switched ON, with its result written; one with a loss stays off with its measurement written;
nothing is left for the owner to decide).

    python scripts/trials/adopt.py data/trials/<date>            # dry run: what would change, nothing written
    python scripts/trials/adopt.py data/trials/<date> --apply    # writes it

It reads every switch_verdicts.jsonl under the run folder, one JSON object a line:
    {"switch", "trial", "verdict": "adopt" | "keep_off" | "not_measured", "reason", "evidence"[, "value"]}
("value": the mode to set for a string switch, e.g. "advise"; a bool switch becomes true).
  adopt         its line in config/settings.yaml set on (only the value: the comment and its column kept, the file
                never re-dumped), its eval/off_status.yaml entry "measured, adopted" with the result
  keep_off      its entry "measured, not adopted" with the result
  not_measured  nothing changes; listed
Refused, and listed with the reason: switching on anything "opt-in by design", "off by the owner's decision" or "off
until a dependency is installed" (their keep_off result is still written, their status kept), a switch whose
prerequisite stays off (DEPENDS, or the "enabled" of its own section), a string switch without a "value". Two trials
disagreeing on a switch: keep_off wins. Then docs/OFF_FEATURES.md is generated again and ADOPTION.md (plain words, with
the CHANGELOG lines) is written in the run folder.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SETTINGS = ROOT / "config" / "settings.yaml"
STATUS = ROOT / "eval" / "off_status.yaml"
VERDICTS = "switch_verdicts.jsonl"
KINDS = ("adopt", "keep_off", "not_measured")
ADOPTED, NOT_ADOPTED = "measured, adopted", "measured, not adopted"
NEVER_ON = ("opt-in by design", "off by the owner's decision", "off until a dependency is installed")
OFF_STRINGS = ("off", "never")
# switch -> the switch it needs on (besides the automatic rule: the "enabled" of its own section)
DEPENDS = {
    "agent.auto_mode": "agent.permission_guardian",
    "agent.action_risk": "agent.permission_guardian",
    "server.chat_messaging_wake": "server.chat_messaging_tools",
    "integrations.mcp_serve.http_allow_network": "integrations.mcp_serve.http",
    "integrations.mcp_serve.http_oauth": "integrations.mcp_serve.http",
    "presence.irony_expectation": "presence.irony_context",
    "presence.irony_sarcasm": "presence.irony_context",
    "presence.irony_echo": "presence.irony_context",
}
KEY = re.compile(r"^(?P<indent>\s*)(?P<key>[A-Za-z_][\w]*):(?P<rest>.*)$")


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def read_verdicts(folder: Path) -> tuple[list[dict], list[str]]:
    """Every row of every switch_verdicts.jsonl under the folder, and the lines that were not valid rows."""
    rows, problems = [], []
    for path in sorted(folder.rglob(VERDICTS)):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                problems.append(f"{path.relative_to(folder)}:{number}: not JSON")
                continue
            if not isinstance(row, dict) or not row.get("switch") or row.get("verdict") not in KINDS:
                problems.append(f"{path.relative_to(folder)}:{number}: not a verdict row")
                continue
            rows.append(row)
    return rows, problems


def merge(rows: list[dict]) -> dict[str, dict]:
    """One verdict a switch: keep_off over adopt over not_measured; the reasons of all its trials kept."""
    rank = {"keep_off": 0, "adopt": 1, "not_measured": 2}
    found: dict[str, dict] = {}
    for row in rows:
        switch = row["switch"]
        if switch not in found or rank[row["verdict"]] < rank[found[switch]["verdict"]]:
            others = found.get(switch, {}).get("all", [])
            found[switch] = {**row, "all": others}
        found[switch]["all"] = [*found[switch]["all"], row]
    for entry in found.values():
        kinds = {row["verdict"] for row in entry["all"]} - {"not_measured"}
        entry["disagreement"] = len(kinds) > 1
    return found


def yaml_paths(lines: list[str]) -> dict[str, int]:
    """{dotted.key: its line index} of every mapping key of a block YAML file (comments and list items skipped)."""
    found: dict[str, int] = {}
    stack: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith(("#", "-")):
            continue
        match = KEY.match(line)
        if not match:
            continue
        indent = len(match.group("indent"))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, match.group("key")))
        found[".".join(key for _, key in stack)] = index
    return found


def split_value(rest: str) -> tuple[str, str, int]:
    """(value, comment with its '#', the comment's offset in rest or -1) of what follows 'key:' on a line."""
    quote, index = "", 0
    while index < len(rest):
        char = rest[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "#" and (index == 0 or rest[index - 1].isspace()):
            return rest[:index].strip(), rest[index:], index
        index += 1
    return rest.strip(), "", -1


def scalar(text: str):
    import yaml

    try:
        return yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        return text


def is_off(value) -> bool:
    return value is False or value is None or (isinstance(value, str) and value.strip().lower() in OFF_STRINGS)


# --------------------------------------------------------------------------- #
# Writing (line edits only)
# --------------------------------------------------------------------------- #

def set_line(line: str, new_value: str) -> str:
    """The same line with only its value replaced; the comment stays at its column when there is room."""
    match = KEY.match(line)
    if not match:
        raise ValueError(f"not a key line: {line!r}")
    value, comment, offset = split_value(match.group("rest"))
    head = f"{match.group('indent')}{match.group('key')}: {new_value}"
    if not comment:
        return head
    column = len(match.group("indent")) + len(match.group("key")) + 1 + offset
    return head + " " * max(1, column - len(head)) + comment


def yaml_value_text(value) -> str:
    if value is True:
        return "true"
    text = str(value)
    return text if re.fullmatch(r"[A-Za-z_][\w-]*", text) and text not in ("on", "off", "yes", "no") else json.dumps(text)


def flow_entry(entry: dict) -> str:
    return "{" + ", ".join(f"{key}: {json.dumps(str(value), ensure_ascii=False)}"
                           for key, value in entry.items() if value not in (None, "")) + "}"


def status_entries(lines: list[str]) -> dict[str, tuple[int, int]]:
    """{top-level key: (first line, last line + 1)} of eval/off_status.yaml (flow or block entries)."""
    found, current = {}, None
    for index, line in enumerate(lines):
        top = re.match(r"^([A-Za-z_][\w.*]*):", line)
        if top:
            current = top.group(1)
            found[current] = (index, index + 1)
        elif current and line.startswith((" ", "-")) and line.strip():
            found[current] = (found[current][0], index + 1)
        elif not line.strip() or line.startswith("#"):
            current = None if not line.strip() else current
    return found


@dataclass
class Plan:
    adopted: list[dict] = field(default_factory=list)       # {switch, trial, reason, value, line}
    kept_off: list[dict] = field(default_factory=list)
    results_only: list[dict] = field(default_factory=list)  # keep_off of an opt-in / owner's / dependency switch
    refused: list[dict] = field(default_factory=list)       # {switch, why}
    not_measured: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    settings_text: str = ""
    status_text: str = ""


def plan(folder: Path, settings: Path = SETTINGS, status: Path = STATUS, today: str | None = None) -> Plan:
    """What --apply would write (the new texts of settings.yaml and off_status.yaml), nothing written."""
    import yaml

    sys.path.insert(0, str(ROOT))
    from engine.maintenance.evaluation.off_features import status_of

    today = today or date.today().isoformat()
    rows, problems = read_verdicts(folder)
    verdicts = merge(rows)
    out = Plan(problems=problems)
    settings_lines = settings.read_text(encoding="utf-8").splitlines()
    status_lines = status.read_text(encoding="utf-8").splitlines()
    known = yaml.safe_load("\n".join(status_lines)) or {}
    paths = yaml_paths(settings_lines)

    def current(switch: str):
        if switch not in paths:
            return None
        return scalar(split_value(KEY.match(settings_lines[paths[switch]]).group("rest"))[0])

    def prerequisite(switch: str) -> str:
        parent = DEPENDS.get(switch)
        if parent is None:
            section, _, name = switch.rpartition(".")
            parent = f"{section}.enabled" if name != "enabled" and f"{section}.enabled" in paths else ""
        return parent

    new_status: dict[str, dict] = {}
    adopted_now: set[str] = set()
    # adopt verdicts in dependency order: a prerequisite adopted in this run counts as on for its dependants
    order = sorted(verdicts.values(), key=lambda row: (prerequisite(row["switch"]) != "", row["switch"]))
    for row in order:
        switch, kind = row["switch"], row["verdict"]
        entry = dict(status_of(switch, known)) if isinstance(known, dict) else {}
        state = entry.get("status") or "not evaluated yet"
        result = f"{row.get('trial', '?')} ({today}): {row.get('reason', '')}".strip()
        if row["disagreement"]:
            result += " [trials disagreed: " + "; ".join(f"{r.get('trial')} {r['verdict']}" for r in row["all"]) + "]"
        if kind == "not_measured":
            out.not_measured.append({"switch": switch, "trial": row.get("trial"), "reason": row.get("reason", "")})
            continue
        if kind == "keep_off":
            target = out.results_only if state in NEVER_ON else out.kept_off
            target.append({"switch": switch, "trial": row.get("trial"), "reason": row.get("reason", "")})
            new_status[switch] = {"status": state if state in NEVER_ON else NOT_ADOPTED, "item": entry.get("item"),
                                  "result": result, "on_when": entry.get("on_when")}
            continue
        why = ""
        value = current(switch)
        if state in NEVER_ON:
            why = f"its status is \"{state}\": never switched on by a trial"
        elif switch not in paths:
            why = "no line for it in config/settings.yaml"
        elif isinstance(value, str) and is_off(value) and not row.get("value"):
            why = f"a mode switch (now {value!r}): the verdict names no \"value\""
        elif not (value is False or value is True or isinstance(value, str)):
            why = f"not a switch (now {value!r})"
        parent = prerequisite(switch)
        if not why and parent and parent not in adopted_now and is_off(current(parent)):
            why = f"its prerequisite {parent} stays off"
        if why:
            out.refused.append({"switch": switch, "trial": row.get("trial"), "why": why})
            continue
        new = (row.get("value") or value) if isinstance(value, str) else True
        index = paths[switch]
        if is_off(value) or (isinstance(value, str) and value != new):
            settings_lines[index] = set_line(settings_lines[index], yaml_value_text(new))
        adopted_now.add(switch)
        out.adopted.append({"switch": switch, "trial": row.get("trial"), "reason": row.get("reason", ""),
                            "value": new, "line": settings_lines[index].strip()})
        new_status[switch] = {"status": ADOPTED, "item": entry.get("item"), "result": result,
                              "on_when": entry.get("on_when")}
    spans = status_entries(status_lines)
    starts = {spans[name][0]: name for name in new_status if name in spans}
    inside = {index for name in new_status if name in spans for index in range(*spans[name])}
    rewritten = []
    for index, line in enumerate(status_lines):
        if index in starts:
            rewritten.append(f"{starts[index]}: {flow_entry(new_status[starts[index]])}")
        elif index not in inside:
            rewritten.append(line)
    appended = [f"{name}: {flow_entry(entry)}" for name, entry in new_status.items() if name not in spans]
    if appended:
        rewritten += ["", f"# scripts/trials/adopt.py ({today}): verdicts of switches with no entry before", *appended]
    status_lines = rewritten
    out.settings_text = "\n".join(settings_lines) + "\n"
    out.status_text = "\n".join(status_lines) + "\n"
    return out


# --------------------------------------------------------------------------- #
# The summary
# --------------------------------------------------------------------------- #

def summary(result: Plan, folder: Path, applied: bool) -> str:
    lines = [f"# Adoption after the trials in {folder.name}", "",
             ("Written: config/settings.yaml, eval/off_status.yaml, docs/OFF_FEATURES.md." if applied else
              "Dry run: nothing written (run again with --apply)."), ""]

    def block(title: str, items: list[dict], text: Callable[[dict], str]) -> None:
        lines.extend([f"## {title} ({len(items)})", ""])
        lines.extend([f"- `{item['switch']}`: {text(item)}" for item in items] or ["- none"])
        lines.append("")

    block("Switched on", result.adopted, lambda i: f"{i['reason']} ({i['trial']}; now `{i['line']}`)")
    block("Stay off, measured", result.kept_off, lambda i: f"{i['reason']} ({i['trial']})")
    block("Opt-in or the owner's: result written, status kept", result.results_only,
          lambda i: f"{i['reason']} ({i['trial']})")
    block("Refused", result.refused, lambda i: f"{i['why']} ({i['trial']})")
    block("Not measured (nothing changed)", result.not_measured, lambda i: f"{i['reason']} ({i['trial']})")
    if result.problems:
        lines += ["## Lines not read", "", *[f"- {problem}" for problem in result.problems], ""]
    lines += ["## CHANGELOG lines", ""]
    lines += [f"- {item['switch']} is now on by default: {item['reason']}" for item in result.adopted] or ["- none"]
    return "\n".join(lines).rstrip() + "\n"


def regenerate_off_features() -> None:
    sys.path.insert(0, str(ROOT))
    from engine.maintenance.evaluation import off_features

    off_features.OUTPUT.write_text(off_features.render(), encoding="utf-8")


def run(folder: Path, apply: bool = False, settings: Path = SETTINGS, status: Path = STATUS,
        regenerate: Callable[[], None] = regenerate_off_features, today: str | None = None) -> tuple[Plan, str]:
    result = plan(folder, settings, status, today)
    text = summary(result, folder, apply)
    if apply:
        settings.write_text(result.settings_text, encoding="utf-8")
        status.write_text(result.status_text, encoding="utf-8")
        regenerate()
        (folder / "ADOPTION.md").write_text(text, encoding="utf-8")
    return result, text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip())
    parser.add_argument("folder", type=Path, help="the run folder (data/trials/<date>)")
    parser.add_argument("--apply", action="store_true", help="write the changes (default: a dry run)")
    args = parser.parse_args(argv)
    if not args.folder.is_dir():
        print(f"{args.folder}: not a folder", file=sys.stderr)
        return 2
    _, text = run(args.folder, apply=args.apply)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
