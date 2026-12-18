"""
`carlegid delivery`: what a turn delivered (a coding turn's files and checks; EV-1: the requested properties of a
document, table, AppliCE, sound, video, 3D model or picture with their statuses), from the engine's one delivery
state (PC-8.13: the "delivery" of the Run view, engine/coding/verification/delivery_state.py), the same state and
lines as the web interface and VS Code (interface/js/utils/delivery_lines.js: delivery_lines below says the same, word
for word), so a session resumed here shows what the other clients show.

    carlegid delivery [show] [--chat ID] [--run ID] [--json]   the files, whether the checks still hold for the
                                                               files as they are now, the checks to run again, the
                                                               restore point
    carlegid delivery recheck [--chat ID] [--run ID] [--yes]    the recorded checks again in the same environment
                                                               (POST /api/chat/{id}/environment-records/{record}/rerun)
    carlegid delivery undo [--chat ID] [--run ID] [--yes]       the whole turn undone from its restore point (POST
                                                               /api/editor/changes/{id}/undo, the Undo of the chat)
    carlegid delivery tour [--group N] [--chat ID] [--run ID]   GRK-02: the tour of the change as a text tree (with
                                                               agent.delivery_tour; carlegid_cli/tour.py); --group:
                                                               that step's own diff

Without --chat: the last chat of the terminal (the one --continue resumes); without --run: its last turn. recheck and
undo ask first (y/N on the terminal) unless --yes. A project's patch is `carlegid project show / apply / undo`.

Exit codes: 0 done, 1 an error, nothing to undo or re-check, or not confirmed.
"""

from __future__ import annotations

import argparse
import json
from typing import Any, TextIO

from carlegid_cli import tour as tour_view
from carlegid_cli.client import EngineClient, EngineError, load_cli_config

COMMAND = "delivery"
EXIT_OK, EXIT_ERROR = 0, 1
YES = ("y", "yes", "s", "si", "sì")


STATUS_TEXT = {"passed": "passed", "failed": "failed", "inapplicable": "inapplicable"}


def property_line(delivery: dict) -> dict[str, Any] | None:
    """EV-1: the outcome of the requested properties of a deliverable, each property an item (utils/delivery_lines.js
    propertyLine); a failed one makes the result partial, never complete."""
    rows = [row for row in delivery.get("properties") or [] if isinstance(row, dict)]
    if not rows:
        return None
    count = len(rows)
    failed = sum(1 for row in rows if row.get("status") == "failed")
    unverified = sum(1 for row in rows if row.get("status") not in ("passed", "failed", "inapplicable"))
    items = [f"{row.get('id')} {STATUS_TEXT.get(str(row.get('status')), 'unverified')}: {row.get('text') or ''}"
             + (f" — {row['reason']}" if row.get("reason") else "") for row in rows]
    if failed or delivery.get("outcome") == "partial":
        return {"tone": "bad", "text": f"Partial result: {failed} of {count} requested properties failed", "items": items}
    if unverified or delivery.get("outcome") != "complete":
        return {"tone": "warn", "text": f"Not fully verified: {unverified} of {count} requested properties could not "
                                        "be checked", "items": items}
    passed = sum(1 for row in rows if row.get("status") == "passed")
    return {"tone": "ok", "text": f"Every requested property passed ({passed})", "items": items}


def delivery_lines(delivery: dict | None, state: bool = True) -> list[dict[str, Any]]:
    """[{tone, text, items?}]: the lines of utils/delivery_lines.js (deliveryLines with t = identity)."""
    if not isinstance(delivery, dict) or not delivery:
        return []
    lines: list[dict[str, Any]] = []
    properties = property_line(delivery)
    if properties:
        lines.append(properties)
    state = state and (not properties or bool(delivery.get("files")))   # a deliverable that changed no file
    now = str(delivery.get("state") or "unknown")
    if state:
        if now == "current":
            lines.append({"tone": "ok", "text": "The checks hold for the files as they are now"})
        elif now == "stale":
            lines.append({"tone": "warn",
                          "text": "The files changed after the checks: run them again before relying on them"})
        else:
            lines.append({"tone": "muted", "text": "Whether the checks still hold cannot be told"})
    if now == "stale" and delivery.get("why"):
        lines.append({"tone": "muted", "text": f"Why: {delivery['why']}"})
    changed = [str(item) for item in delivery.get("changed") or [] if item]
    if changed:
        lines.append({"tone": "muted", "text": f"Changed since the checks: {', '.join(changed)}"})
    rerun = [str(item) for item in delivery.get("rerun") or [] if item]
    if rerun:
        lines.append({"tone": "warn", "text": "Checks to run again", "items": rerun})
    partial = delivery.get("partial") or {}
    if partial.get("hunks"):
        lines.append({"tone": "warn", "text": f"Applied in part: {partial['hunks']} of {partial.get('of') or '?'} "
                                              "hunks (unverified)"})
    checkpoint = (delivery.get("undo") or {}).get("checkpoint")
    if checkpoint:
        lines.append({"tone": "muted", "text": f"Undo puts the files back from restore point #{checkpoint}"})
    return lines


def lines_text(delivery: dict | None, indent: str = "  ", state: bool = True) -> list[str]:
    out = []
    for line in delivery_lines(delivery, state):
        out.append(f"{indent}{'!' if line['tone'] in ('warn', 'bad') else '·'} {line['text']}")
        out += [f"{indent}    {item}" for item in line.get("items") or []]
    return out


def render(view: dict) -> str:
    delivery = view.get("delivery") or {}
    run = view.get("run") or {}
    lines = [f"Turn {str(run.get('id') or delivery.get('id') or '?')[:16]}: {str(run.get('request') or '')[:100]}"]
    files = delivery.get("files") or []
    lines.append(f"  files: {len(files)}")
    lines += [f"    {row['status'][:1].upper()} {row['path']}" for row in files]
    lines += lines_text(delivery)
    recheck = delivery.get("recheck") or {}
    chat = delivery.get("conversation_id") or ""
    if recheck.get("kind") == "environment":
        lines.append(f"  run the checks again: carlegid delivery recheck --chat {chat}")
    if (delivery.get("undo") or {}).get("checkpoint"):
        lines.append(f"  undo the turn: carlegid delivery undo --chat {chat}")
    tour = tour_view.of_view(view)
    if tour and tour.get("groups"):
        lines.append(f"  tour of the change ({len(tour['groups'])} steps): carlegid delivery tour --chat {chat}")
    return "\n".join(lines)


def add_parser(commands) -> None:
    parser = commands.add_parser(COMMAND, help="what a coding turn delivered: files, checks to run again, undo",
                                 description="The delivery of a coding turn as the web interface and VS Code show it.")
    parser.add_argument("action", nargs="?", default="show", choices=("show", "recheck", "undo", "tour"))
    parser.add_argument("--chat", default="", help="the chat id (default: the last chat of the terminal)")
    parser.add_argument("--run", default="", help="the run id (default: the chat's last turn)")
    parser.add_argument("--yes", action="store_true", help="do not ask before re-checking or undoing")
    parser.add_argument("--group", default="", help="tour: the step (number or id) whose diff to print")
    parser.add_argument("--json", action="store_true", help="print the engine's delivery JSON")
    parser.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")


def _view(client: EngineClient, chat: str, run: str) -> dict:
    if not run:
        runs = client.get(f"/api/runs/{chat}")
        runs = runs if isinstance(runs, list) else []
        if not runs:
            raise ValueError("this chat has no turn yet")
        run = str(runs[-1]["id"])
    return client.get(f"/api/runs/{chat}/run/{run}") or {}


def _confirm(question: str, stdin: Any, err: TextIO) -> bool:
    err.write(f"{question} [y/N] ")
    err.flush()
    return (stdin.readline() if stdin is not None else "").strip().lower() in YES


def cmd_delivery(client: EngineClient, args: argparse.Namespace, out: TextIO, err: TextIO, stdin: Any = None) -> int:
    chat = args.chat or str(load_cli_config().get("last_conversation") or "")
    try:
        if not chat:
            raise ValueError("no chat: give --chat ID (or start one with carlegid ask / run / chat)")
        view = _view(client, chat, args.run)
        delivery = view.get("delivery") or {}
        if args.action == "tour":
            tour = tour_view.of_view(view)
            if not tour:
                raise ValueError("this turn has no tour (Settings: agent.delivery_tour)")
            out.write((json.dumps(tour, ensure_ascii=False, indent=1) if args.json
                       else "\n".join(tour_view.lines(tour, getattr(args, "group", "") or ""))) + "\n")
            return EXIT_OK
        if args.action == "show":
            out.write((json.dumps(delivery, ensure_ascii=False, indent=1) if args.json else render(view)) + "\n")
            return EXIT_OK
        if args.action == "undo":
            checkpoint = (delivery.get("undo") or {}).get("checkpoint")
            if not checkpoint:
                raise ValueError("this turn has no restore point: nothing to undo")
            files = ", ".join(row["path"] for row in delivery.get("files") or [])
            if not args.yes and not _confirm(f"Undo every file change of turn #{checkpoint} (and of the turns "
                                             f"after it)? {files}", stdin, err):
                err.write("Nothing undone.\n")
                return EXIT_ERROR
            done = client.post(f"/api/editor/changes/{chat}/undo", {"checkpoint": checkpoint})
            out.write(json.dumps(done, indent=1) + "\n" if args.json else
                      f"Restored: {', '.join(done.get('restored') or []) or 'nothing'}\n")
            return EXIT_OK
        recheck = delivery.get("recheck") or {}
        if recheck.get("kind") != "environment":
            raise ValueError("no recorded check for this turn: ask CarlEgid in the chat to run the tests again")
        if not args.yes and not _confirm("Run the recorded tests again, same sandbox? Nothing else runs.", stdin, err):
            err.write("Nothing run.\n")
            return EXIT_ERROR
        done = client.post(f"/api/chat/{chat}/environment-records/{recheck['id']}/rerun", {"confirm": True})
        if args.json:
            out.write(json.dumps(done, indent=1) + "\n")
        else:
            out.write(("Passed again in the same environment" if done.get("ok") else
                       "Did not pass again in the same environment") + "\n")
            for row in done.get("results") or []:
                out.write(f"  exit {row.get('exit_code')}: {row.get('command')}\n")
        return EXIT_OK if done.get("ok") else EXIT_ERROR
    except ValueError as exc:
        err.write(f"error: {exc}\n")
        return EXIT_ERROR
    except EngineError as exc:
        err.write(f"error: {exc.detail}\n")
        return EXIT_ERROR


__all__ = ["COMMAND", "add_parser", "cmd_delivery", "delivery_lines", "lines_text", "property_line", "render"]
