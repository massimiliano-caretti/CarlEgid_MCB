"""
`carlegid replay`: redo the same request and compare (SG-4), and the personal regression suite (docs/REPLAY.md).

    carlegid replay run [--chat ID] [--message ID]       the turn runs again in a new chat (same model, options and
        [--policy same_as_original|ask]                  files) and is compared with the original, dimension by
        [--allow-irreversible] [--no-judge] [--json]     dimension; waits for the end
    carlegid replay pin [--chat ID] [--message ID]       the turn pinned as a conquered case
        [--expect not_worse|same|better] [--note TEXT]
    carlegid replay cases [--json]                       the cases and the latest result of each
    carlegid replay unpin CASE                           a case removed from the suite
    carlegid replay suite [--policy ...] [--no-judge]    every case replayed and compared with its baseline: verified
        [--json]                                         solutions, regressions, time per case, solutions per hour

Without --chat: the last chat of the terminal; without --message: that chat's last message (its last turn). A script
cannot answer permission dialogs, so the policy here defaults to same_as_original (the original turn's outcomes
re-applied, anything new refused); irreversible actions are refused unless --allow-irreversible.

Exit codes: 0 no regression, 1 an error, 3 the replay is worse (run) or the suite has a regression or a failed case.
"""

from __future__ import annotations

import argparse
import json
import urllib.parse
from typing import Any, TextIO

from carlegid_cli.client import EngineClient, EngineError, load_cli_config

COMMAND = "replay"
EXIT_OK, EXIT_ERROR, EXIT_REGRESSION = 0, 1, 3
POLICIES = ("same_as_original", "ask")


def add_parser(commands) -> None:
    parser = commands.add_parser(COMMAND, help="redo a past request and compare; the personal regression suite",
                                 description="Runs a past request again in a new chat with the same model and "
                                             "compares the two results; pinned requests form a regression suite.",
                                 epilog="Exit codes: 0 no regression, 1 error, 3 worse / regression.")
    parser.add_argument("action", choices=("run", "pin", "cases", "unpin", "suite"))
    parser.add_argument("case", nargs="?", default="", help="unpin: the case id")
    parser.add_argument("--chat", default="", help="the chat id (default: the last chat of the terminal)")
    parser.add_argument("--message", default="", help="a message of the turn (default: the chat's last message)")
    parser.add_argument("--policy", choices=POLICIES, default="same_as_original",
                        help="permission dialogs: the original turn's outcomes (default) or ask in the web chat")
    parser.add_argument("--allow-irreversible", action="store_true",
                        help="let sending, purchases, deletions and installs follow the policy (default: refused)")
    parser.add_argument("--no-judge", action="store_true", help="never ask the model to judge the two answers")
    parser.add_argument("--expect", choices=("not_worse", "same", "better"), default="not_worse",
                        help="pin: what a replay of the case must be compared with this turn")
    parser.add_argument("--note", default="", help="pin: a note kept with the case")
    parser.add_argument("--json", action="store_true", help="print the engine's JSON")
    parser.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")


# --------------------------------------------------------------------------- #
# Printing
# --------------------------------------------------------------------------- #

def comparison_lines(record: dict[str, Any]) -> list[str]:
    """The comparison as text: the verdicts, then one line per dimension with before -> after."""
    comparison = record.get("comparison") or {}
    lines = [f"replay {record.get('id')}: {record.get('status')} (new chat {record.get('conversation_id')})"]
    if comparison:
        lines.append(f"quality: {comparison.get('verdict')}   cost: {comparison.get('cost')}")
    for row in comparison.get("dimensions") or []:
        by = " (model)" if row.get("by") == "model" else ""
        values = "" if row.get("before") is None and row.get("after") is None else \
            f"  {row.get('before')} -> {row.get('after')}"
        lines.append(f"  {row['dimension']:<12} {row['verdict']}{by}{values}")
    for note in record.get("permissions") or []:
        lines.append(f"  permission {note.get('tool')}: {note.get('decision') or 'asked'} ({note.get('reason')})")
    lines += [f"  note: {note}" for note in record.get("notes") or []]
    lines += [f"  error: {error}" for error in record.get("errors") or []]
    return lines


def report_lines(state: dict[str, Any]) -> list[str]:
    report = state.get("report") or {}
    lines = [f"suite run {state.get('id')}: {state.get('status')}, {report.get('cases', 0)} cases, "
             f"{report.get('verified', 0)} verified, {report.get('failed', 0)} failed, "
             f"{len(report.get('regressions') or [])} regressions",
             f"verified correct solutions per hour: {report.get('verified_per_hour')} "
             f"({report.get('seconds', 0)} s in all)"]
    for row in report.get("per_case") or []:
        mark = "REGRESSION" if row.get("regression") else "ok" if row.get("verified") else \
            "unverified" if row.get("passed") else "FAILED"
        lines.append(f"  {mark:<10} {row.get('seconds')} s  {row.get('verdict')}  {row.get('title') or row['case_id']}")
    return lines


# --------------------------------------------------------------------------- #
# The command
# --------------------------------------------------------------------------- #

def _turn(client: EngineClient, args: argparse.Namespace) -> tuple[str, str]:
    chat = args.chat or str(load_cli_config().get("last_conversation") or "")
    if not chat:
        raise ValueError("no chat: give --chat ID (or start one with carlegid ask / run / chat)")
    message = args.message
    if not message:
        messages = (client.get(f"/api/conversations/{urllib.parse.quote(chat)}") or {}).get("messages") or []
        if not messages:
            raise ValueError("this chat has no message yet")
        message = str(messages[-1]["id"])
    return urllib.parse.quote(chat), urllib.parse.quote(message)


def _body(args: argparse.Namespace) -> dict[str, Any]:
    return {"policy": args.policy, "allow_irreversible": args.allow_irreversible, "judge": not args.no_judge,
            "wait": True}


def cmd_replay(client: EngineClient, args: argparse.Namespace, out: TextIO, err: TextIO, stdin: Any = None) -> int:
    try:
        if args.action == "run":
            chat, message = _turn(client, args)
            result = client.request("POST", f"/api/chat/{chat}/turns/{message}/replay", _body(args), timeout=None)
            out.write((json.dumps(result, ensure_ascii=False, indent=1) if args.json
                       else "\n".join(comparison_lines(result))) + "\n")
            if result.get("status") != "done":
                return EXIT_ERROR
            return EXIT_REGRESSION if (result.get("comparison") or {}).get("verdict") == "worse" else EXIT_OK
        if args.action == "pin":
            chat, message = _turn(client, args)
            result = client.post(f"/api/chat/{chat}/turns/{message}/pin", {"expect": args.expect, "note": args.note})
            out.write(f"pinned: {len(result.get('cases') or [])} cases in your suite\n")
            return EXIT_OK
        if args.action == "unpin":
            if not args.case:
                raise ValueError("give the case id (carlegid replay cases lists them)")
            result = client.request("DELETE", f"/api/replay/cases/{urllib.parse.quote(args.case)}")
            out.write("removed\n" if result.get("removed") else "no such case\n")
            return EXIT_OK if result.get("removed") else EXIT_ERROR
        if args.action == "cases":
            result = client.get("/api/replay/cases") or {}
            if args.json:
                out.write(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
                return EXIT_OK
            last = result.get("last") or {}
            for case in result.get("cases") or []:
                seen = last.get(case["id"]) or {}
                state = "never run" if not seen else "ok" if seen.get("verified") else \
                    "unverified" if seen.get("passed") else "failed"
                out.write(f"{case['id']}  {case.get('expect')}  {state:<10}  {case.get('title')}\n")
            return EXIT_OK
        state = client.request("POST", "/api/replay/suite", _body(args), timeout=None)
        out.write((json.dumps(state, ensure_ascii=False, indent=1) if args.json
                   else "\n".join(report_lines(state))) + "\n")
        report = state.get("report") or {}
        return EXIT_REGRESSION if report.get("regressions") or report.get("failed") else EXIT_OK
    except ValueError as exc:
        err.write(f"error: {exc}\n")
        return EXIT_ERROR
    except EngineError as exc:
        err.write(f"error: {exc.detail}\n")
        return EXIT_ERROR


__all__ = ["COMMAND", "add_parser", "cmd_replay", "comparison_lines", "report_lines"]
