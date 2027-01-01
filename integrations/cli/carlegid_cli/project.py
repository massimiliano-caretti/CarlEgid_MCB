"""
`carlegid project`: one project run by several agents over sessions and days (PC-7.1), the same project and task ids
as the web board, VS Code and ACP (the engine's /api/projects/agents routes).

    carlegid project new "Make the parser strict" --folder ~/code/app        a planner task splits the request
    carlegid project new "..." --folder . --plan plan.json --run             your plan (JSON or YAML), started at once
    carlegid project list                                                    your projects
    carlegid project show <id> [--diff] [--hunks] [--json]                   tasks, budget, patch, decisions; --hunks:
                                                                             each file's hunks with their ids
    carlegid project run <id> [--wait]                                       start or resume (done tasks never again)
    carlegid project stop <id> [--task <task>]                               the project, or one worker
    carlegid project reopen <id> <task> [--note "..."]                       a blocked / failed / stopped task again
    carlegid project reopen <id> <task> --rebase                             a conflict of the patch: the later task
                                                                             runs again on top of the earlier one
    carlegid project check <id>                                              its integration checks again
    carlegid project apply <id> [--yes] [--unverified]                       the integrated patch into the folder
                                                                             (one its checks did not verify: only
                                                                             after your answer, or --unverified)
    carlegid project apply <id> --hunks ID,ID [--unverified]                 only those hunks (a part of the patch:
                                                                             always unverified)
    carlegid project undo <id> [--yes]                                       the applied patch undone from its
                                                                             restore point (the patch ready again)

Small requests do not need a project: `carlegid run` keeps them with one agent. Nothing reaches the folder until
`apply` (it asks first, unless --yes): the workers change only their own worktrees.

Exit codes: 0 done, 1 an error (the engine refused or is not reachable; `run --wait`: the project did not end done),
2 a usage error.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, TextIO

from carlegid_cli.client import EngineClient, EngineError

COMMAND = "project"
ROUTE = "/api/projects/agents"
EXIT_OK, EXIT_ERROR, EXIT_USAGE = 0, 1, 2
WAIT_EVERY_S = 2.0
MARKS = {"done": "✓", "running": "▶", "ready": "·", "waiting": "…", "blocked": "!", "failed": "✗", "stopped": "■"}
DECISIONS_SHOWN = 6


def add_parser(commands) -> None:
    project = commands.add_parser(
        COMMAND, help="a project run by several agents: tasks, roles, budget, evidence",
        description="One project, many agents, many days: a plan of tasks with dependencies, each run by a role in "
                    "its own worktree with at most the project's permissions and a share of its budget. Nothing "
                    "reaches your folder before `apply`.")
    actions = project.add_subparsers(dest="action", metavar="ACTION", required=True)
    new = actions.add_parser("new", help="a new project from a goal")
    new.add_argument("goal", help="what the project must achieve")
    new.add_argument("--title", default="", help="a short title (default: the goal)")
    new.add_argument("--folder", default="", help="the code folder the roles work on (in worktrees of it)")
    new.add_argument("--plan", metavar="FILE", help="your plan: a JSON or YAML list of tasks (default: a planner)")
    new.add_argument("--model", default="", help="the model of the project's chat (default: the engine's)")
    new.add_argument("--read-only", action="store_true", help="the roles only read: no worktree, no patch")
    new.add_argument("--tools", default="", help="the tools any worker may use, comma separated globs (ceiling)")
    new.add_argument("--no-network", action="store_true", help="no worker may use the web tools")
    new.add_argument("--local-only", action="store_true",
                     help="nothing of the project is sent to a remote model (a remote project model blocks its tasks)")
    new.add_argument("--budget-seconds", type=int, default=0, metavar="N", help="shared budget: seconds of work")
    new.add_argument("--budget-tokens", type=int, default=0, metavar="N", help="shared budget: tokens")
    new.add_argument("--budget-attempts", type=int, default=0, metavar="N", help="shared budget: attempts")
    new.add_argument("--run", action="store_true", help="start it at once")
    for name, text in (("list", "your projects"), ("show", "a project's tasks, budget, patch and decisions"),
                       ("run", "start or resume a project"), ("stop", "stop a project, or one of its workers"),
                       ("reopen", "a blocked, failed or stopped task waits again"),
                       ("check", "run the integration checks of the patch again (on exactly the combined change)"),
                       ("apply", "write the integrated patch into the project's folder"),
                       ("undo", "undo the applied patch from its restore point")):
        sub = actions.add_parser(name, help=text)
        if name != "list":
            sub.add_argument("id", help="the project id (the first characters are enough)")
        if name == "show":
            sub.add_argument("--diff", action="store_true", help="also print the integrated patch")
            sub.add_argument("--hunks", action="store_true", help="also print each file's hunks with their ids")
        if name == "undo":
            sub.add_argument("--yes", action="store_true", help="do not ask before undoing")
        if name == "run":
            sub.add_argument("--wait", action="store_true", help="follow it until it ends")
        if name == "stop":
            sub.add_argument("--task", default="", help="stop only this task's worker")
        if name == "reopen":
            sub.add_argument("task", help="the task id")
            sub.add_argument("--note", default="", help="a note for the role, added to the task's goal")
            sub.add_argument("--rebase", action="store_true",
                             help="Rebase and retry a conflict of the patch: this task (the later of the two) waits "
                                  "for the earlier one and runs again on top of its changes")
        if name == "apply":
            sub.add_argument("--yes", action="store_true", help="do not ask before writing")
            sub.add_argument("--unverified", action="store_true",
                             help="apply a patch its integration checks did not verify (said explicitly; --yes "
                                  "alone never applies one)")
            sub.add_argument("--hunks", default="", metavar="ID,ID",
                             help="only these hunks (ids from `show --hunks`); a part of the patch is unverified")
    for sub in actions.choices.values():
        sub.add_argument("--json", action="store_true", help="print the engine's JSON")
        sub.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def budget_line(budget: dict) -> str:
    parts = []
    for kind, unit in (("seconds", "s"), ("tokens", "tokens"), ("attempts", "attempts")):
        item = budget.get(kind) or {}
        used = item.get("used") or 0
        used = round(used) if isinstance(used, float) else used
        parts.append(f"{used}/{item['limit']} {unit}" if item.get("limit") else f"{used} {unit}")
    return " · ".join(parts)


def checks_state(patch: dict) -> str:
    """verified | partial | failed | running | unverified (the integration checks of the patch)."""
    state = str((patch.get("checks") or {}).get("state") or "")
    return state if state in ("verified", "partial", "failed", "running") else "unverified"


def checks_line(patch: dict) -> str:
    state = checks_state(patch)
    why = str((patch.get("checks") or {}).get("why") or "")
    word = {"verified": "VERIFIED", "partial": "PARTIAL (only failures the base has too)",
            "failed": "FAILED (a new failure)", "running": "running now"}.get(state, "NOT VERIFIED")
    return word + (f" — {why}" if why and state != "running" else "")


def waiting_text(seconds: Any) -> str:
    """"waited 42 s for the model (not counted)", or "" when it did not wait."""
    waited = round(float(seconds or 0))
    return f"waited {waited} s for the model (not counted)" if waited else ""


def render(view: dict, diff: str = "") -> str:
    waited = waiting_text(view.get("waiting_s"))
    lines = [f"Project {view['id'][:8]} {view['title']}  [{view['status']}]" + (" (running now)" if view.get("running")
                                                                                 else ""),
             f"  budget used: {budget_line(view.get('budget') or {})}" + (f"; {waited}" if waited else "")]
    if view.get("note"):
        lines.append(f"  note: {view['note']}")
    if view.get("base"):
        lines.append(f"  base: {view['base']}")
    found = view.get("outcome") or {}
    if found.get("level"):
        lines.append(f"  outcome: {str(found.get('label') or found['level']).upper()} — {found.get('why', '')}")
        lines += [f"    {item}" for item in (found.get("evidence") or [])[:8]]
    for task in view.get("tasks") or []:
        result = task.get("result") or {}
        evidence = len(result.get("evidence") or [])
        extra = [", ".join(task.get("files") or [])[:40],
                 task.get("assignee") if task["status"] == "running" else "",
                 f"{evidence} evidence" if evidence else "", waiting_text((task.get("spent") or {}).get("waiting")),
                 task.get("note") or ""]
        lines.append(f"  {MARKS.get(task['status'], '?')} {task['id']:<10} {task['role']:<14} {task['status']:<8} "
                     f"{task['title'][:48]}" + "".join(f"  {item}" for item in extra if item))
    patch = view.get("integration") or {}
    if patch.get("status") not in (None, "none"):
        ready = patch["status"] == "ready"
        apply = f"carlegid project apply {view['id'][:8]}" + ("" if checks_state(patch) == "verified"
                                                               else " --unverified")
        lines.append(f"  patch: {patch['status']}, {patch.get('file_count', 0)} file(s)"
                     + (f"; conflicts: {'; '.join(patch.get('conflicts') or [])}" if patch.get("conflicts") else "")
                     + (f" — {apply}" if ready else ""))
        if ready:
            lines.append(f"    checks: {checks_line(patch)}")
            lines += [f"      {row['what']}: {row['passed']} passed, {row['failed'] + row['errors']} failing"
                      + (", timed out" if row.get("timed_out") else "")
                      for row in (patch.get("checks") or {}).get("runs") or [] if row.get("ran")]
        held = view.get("proof") or {}
        if held.get("state") == "stale":
            lines.append(f"    checks no longer hold: {held.get('why', '')}"
                         + (f" ({', '.join(held.get('changed') or [])})" if held.get("changed") else ""))
            lines += [f"      run again: {item}" for item in held.get("rerun") or []]
        lines += [f"    rebase and retry: carlegid project reopen {view['id'][:8]} {later} --rebase"
                  for later in dict.fromkeys(item["later"] for item in patch.get("clashes") or [])]
        partial = patch.get("partial") or {}
        if partial.get("hunks"):
            lines.append(f"    applied in part: {partial['hunks']} of {partial.get('of', '?')} hunks (unverified)")
        if patch["status"] == "applied" and patch.get("checkpoint"):
            lines.append(f"    undo: carlegid project undo {view['id'][:8]} (restore point #{patch['checkpoint']})")
        if ready:
            lines.append(f"    only some hunks: carlegid project show {view['id'][:8]} --hunks, then apply --hunks ID")
    decisions = (view.get("decisions") or [])[-DECISIONS_SHOWN:]
    if decisions:
        lines.append("  decisions:")
        lines += [f"    {d['at'][11:16]} {d['who']}: {d['text']}" + (f" ({d['why']})" if d.get("why") else "")
                  for d in decisions]
    if diff:
        lines += ["", diff]
    return "\n".join(lines)


def hunks_text(files: list[dict]) -> str:
    """Each file's hunks with their ids (the ids `apply --hunks` takes)."""
    lines = []
    for row in files:
        lines.append(f"{row['path']} ({row.get('status', '')})")
        for hunk in row.get("hunks") or []:
            lines.append(f"  [{hunk['id']}] @@ -{hunk['old_start']},{hunk['old_lines']} "
                         f"+{hunk['new_start']},{hunk['new_lines']} @@")
            lines += [f"    -{line.rstrip(chr(10))}" for line in hunk.get("removed") or []]
            lines += [f"    +{line.rstrip(chr(10))}" for line in hunk.get("added") or []]
    return "\n".join(lines)


def chosen_hunks(files: list[dict], wanted: str) -> tuple[dict[str, list[str]], int, int]:
    """({path: [ids]}, chosen, total) of the ids in `wanted` (ValueError for an id the patch does not have)."""
    ids = [item.strip() for item in wanted.split(",") if item.strip()]
    where = {hunk["id"]: row["path"] for row in files for hunk in row.get("hunks") or []}
    unknown = [item for item in ids if item not in where]
    if unknown:
        raise ValueError(f"no hunk {', '.join(unknown)} in the patch (see: carlegid project show ID --hunks)")
    chosen: dict[str, list[str]] = {}
    for item in dict.fromkeys(ids):
        chosen.setdefault(where[item], []).append(item)
    return chosen, len(set(ids)), len(where)


def list_line(project: dict) -> str:
    counts = project.get("counts") or {}
    done, total = counts.get("done", 0), project.get("total", 0)
    return (f"{project['id'][:8]}  {project['status']:<8} {done}/{total} done  {project['title'][:60]}"
            + ("  (running now)" if project.get("running") else "")
            + (f"  [{(project.get('outcome') or {}).get('label')}]" if (project.get("outcome") or {}).get("level")
               else ""))


# --------------------------------------------------------------------------- #
# The command
# --------------------------------------------------------------------------- #

def board_text(client: EngineClient, prefix: str = "") -> str:
    """The text of "/board [id]" (ACP and the terminal chat): the projects, or one of them as `show` prints it."""
    try:
        if not prefix:
            projects = client.get(ROUTE).get("projects") or []
            return "\n".join(list_line(item) for item in projects) or "No projects yet: carlegid project new"
        return render(client.get(f"{ROUTE}/{full_id(client, prefix)}"))
    except (EngineError, ValueError) as exc:
        return f"No project: {getattr(exc, 'detail', exc)}"


def _read_plan(path: str) -> list:
    text = Path(path).expanduser().read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except ValueError:
        import yaml

        data = yaml.safe_load(text)
    if isinstance(data, dict):
        data = data.get("tasks") or data.get("plan")
    if not isinstance(data, list):
        raise ValueError(f"{path}: a list of tasks (JSON or YAML)")
    return data


def full_id(client: EngineClient, prefix: str) -> str:
    """The project whose id starts with prefix (ValueError when none or several)."""
    found = [item["id"] for item in client.get(ROUTE).get("projects") or [] if item["id"].startswith(prefix)]
    if len(found) != 1:
        raise ValueError(f"no project {prefix}" if not found else f"{prefix} is the start of several project ids")
    return found[0]


def _new_body(args: argparse.Namespace) -> dict[str, Any]:
    body: dict[str, Any] = {"goal": args.goal, "title": args.title, "model": args.model, "run": args.run,
                            "folder": str(Path(args.folder).expanduser().resolve()) if args.folder else "",
                            "permissions": {"mode": "read_only" if args.read_only else "isolated",
                                            "tools": [t.strip() for t in args.tools.split(",") if t.strip()]},
                            "budget": {"seconds": args.budget_seconds, "tokens": args.budget_tokens,
                                       "attempts": args.budget_attempts}}
    if args.no_network:
        body["permissions"]["network"] = "off"
    if args.local_only:
        body["permissions"]["remote_model"] = "off"
    if args.plan:
        body["plan"] = _read_plan(args.plan)
    return body


def _wait(client: EngineClient, project_id: str, out: TextIO) -> dict:
    seen: dict[str, str] = {}
    while True:
        view = client.get(f"{ROUTE}/{project_id}")
        for task in view.get("tasks") or []:
            if seen.get(task["id"]) != task["status"]:
                seen[task["id"]] = task["status"]
                out.write(f"{MARKS.get(task['status'], '?')} {task['id']} {task['status']}"
                          + (f": {task['note']}" if task.get("note") else "") + "\n")
                out.flush()
        if not view.get("running") and view.get("status") != "running":
            return view
        time.sleep(WAIT_EVERY_S)


def _confirm(view: dict, stdin: Any, err: TextIO) -> bool:
    patch = view.get("integration") or {}
    files = [item["path"] for item in patch.get("files") or []]
    if checks_state(patch) != "verified":
        err.write(f"This patch is NOT verified: {checks_line(patch)}\n")
    err.write("Write these files into the project's folder? " + ", ".join(files[:20]) + " [y/N] ")
    err.flush()
    answer = stdin.readline() if stdin is not None else ""
    return answer.strip().lower() in ("y", "yes", "s", "si", "sì")


def _ask(question: str, stdin: Any, err: TextIO) -> bool:
    err.write(f"{question} [y/N] ")
    err.flush()
    return (stdin.readline() if stdin is not None else "").strip().lower() in ("y", "yes", "s", "si", "sì")


def cmd_project(client: EngineClient, args: argparse.Namespace, out: TextIO, err: TextIO, stdin: Any = None) -> int:
    def show(view: dict, diff: str = "") -> None:
        out.write((json.dumps(view, ensure_ascii=False, indent=1) if args.json else render(view, diff)) + "\n")

    try:
        if args.action == "new":
            show(client.post(ROUTE, _new_body(args)))
            return EXIT_OK
        if args.action == "list":
            projects = client.get(ROUTE).get("projects") or []
            out.write(json.dumps(projects, indent=1) + "\n" if args.json else
                      "\n".join(list_line(item) for item in projects) + ("\n" if projects else "no projects\n"))
            return EXIT_OK
        project_id = full_id(client, args.id)
        base = f"{ROUTE}/{project_id}"
        if args.action == "show":
            patch = client.get(f"{base}/patch") if args.diff or args.hunks else {}
            diff = "\n\n".join(part for part in (patch.get("diff", "") if args.diff else "",
                                                   hunks_text(patch.get("files") or []) if args.hunks else "") if part)
            show(client.get(base), diff)
        elif args.action == "undo":
            view = client.get(base)
            patch = view.get("integration") or {}
            if not args.yes and not _ask(f"Undo the applied patch from restore point #{patch.get('checkpoint')}? "
                                         + ", ".join(patch.get("written") or []), stdin, err):
                err.write("Nothing undone.\n")
                return EXIT_ERROR
            undone = client.post(f"{base}/undo", {"confirm": True})
            out.write(json.dumps(undone, indent=1) + "\n" if args.json else
                      f"Restored: {', '.join(undone.get('restored') or []) or 'nothing'}\n")
        elif args.action == "run":
            view = client.post(f"{base}/run", {})
            if not args.wait:
                show(view)
                return EXIT_OK
            view = _wait(client, project_id, out)
            show(view)
            return EXIT_OK if view.get("status") == "done" else EXIT_ERROR
        elif args.action == "stop":
            show(client.post(f"{base}/tasks/{args.task}/stop" if args.task else f"{base}/stop", {}))
        elif args.action == "reopen":
            action = "rebase" if args.rebase else "reopen"
            show(client.post(f"{base}/tasks/{args.task}/{action}", {"note": args.note}))
        elif args.action == "check":
            show(client.post(f"{base}/checks", {}))
        elif args.action == "apply":
            view = client.get(base)
            verified = checks_state(view.get("integration") or {}) == "verified"
            body: dict[str, Any] = {"confirm": True}
            if args.hunks:
                body["hunks"], chosen, total = chosen_hunks(client.get(f"{base}/patch").get("files") or [], args.hunks)
                if chosen < total:
                    verified = False
                    err.write(f"Only {chosen} of the {total} hunks: the checks ran on the whole patch, so this part "
                              "is NOT verified.\n")
            if not verified and args.yes and not args.unverified:
                err.write(f"Not applied: the patch is not verified ({checks_line(view.get('integration') or {})}); "
                          "add --unverified to apply it anyway.\n")
                return EXIT_ERROR
            if not args.yes and not _confirm(view, stdin, err):
                err.write("Nothing written.\n")
                return EXIT_ERROR
            applied = client.post(f"{base}/apply", {**body, "unverified": not verified})
            out.write(json.dumps(applied, indent=1) + "\n" if args.json else
                      f"Written: {', '.join(applied.get('written') or []) or 'nothing'}\n")
        return EXIT_OK
    except (ValueError, OSError) as exc:
        err.write(f"error: {exc}\n")
        return EXIT_USAGE if isinstance(exc, ValueError) and args.action == "new" else EXIT_ERROR
    except EngineError as exc:
        err.write(f"error: {exc.detail}\n")
        return EXIT_ERROR


__all__ = ["COMMAND", "add_parser", "chosen_hunks", "cmd_project", "hunks_text", "list_line", "render"]
