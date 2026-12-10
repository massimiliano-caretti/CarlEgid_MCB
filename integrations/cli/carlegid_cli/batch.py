"""
`carlegid batch`: many coding tasks at once, each in its own chat and its own git worktree (PC-3.2).

    carlegid batch tasks.txt --project ~/code/app             one prompt per line (JSONL / YAML / JSON too)
    carlegid batch --issue 12,14 --project ~/code/app         issues of the repository (the engine reads them)
    carlegid batch tasks.yaml --jobs 1 --summary out.json     at most one at a time; the JSON summary saved
    carlegid batch tasks.txt --open-prs                       also a DRAFT pull request for each finished item

Each item: a new chat on the project, a git worktree on its own branch carlegid/batch-<batch>-<n>-<slug> from the
last commit (the folder's uncommitted changes stay out; the folder itself is never touched), ONE headless turn
(POST /api/chat, the same request as `carlegid run`), then one local commit of what changed on that branch, its
diff stat and the tests CarlEgid recorded. Pull requests only with --open-prs (pushed branch, draft PR); without
it every item ends as a local branch. With sandbox.session_container on, each item's commands run in its own
container (PC-3.1), otherwise in the usual sandbox.

Permissions are those of every headless run (carlegid_cli/headless.py): nobody answers a dialog here, so a request
that is not allowed by --allowed-tools / --permission-mode / the engine's own rules is DENIED and the item ends
"denied"; --yes approves them as in `carlegid run` (never a destructive action).

The queue: GET /api/coding-batches/capacity measures how many items may run at once (the free RAM, the model's
slots, the engine's free turn slots: engine/coding/batch/capacity.py); --jobs lowers it, never raises it. Before
another item starts beside running ones, the free RAM is measured again. Progress: one line per change here, and
the batch in `carlegid monitor` (PUT /api/coding-batches/{id}).

Ctrl+C: the queued items do not start, the running turns are stopped on the engine (Ctrl+C again: leave now); the
summary still lists every item, its branch and its worktree (they are kept: `carlegid chat --resume <chat>`, then
/worktree discard, removes one).

Exit codes: 0 every item done, 2 at least one item had a permission denied (none failed), 1 an item failed or was
stopped, or the engine was not reachable; 2 also for a usage error.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import threading
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from carlegid_cli import headless
from carlegid_cli.client import EngineClient, EngineError
from carlegid_cli.turn import TurnOptions, run_turn

if TYPE_CHECKING:
    from carlegid_cli import batch_tasks

COMMAND = "batch"
EXIT_OK, EXIT_ERROR, EXIT_DENIED = 0, 1, 2
REPORT_EVERY_S = 10.0
ROOM_EVERY_S = 5.0
TICK_S = 0.2
MAX_RESULT_CHARS = 2000
FINAL = {"done", "failed", "denied", "stopped", "not_started"}


def add_parser(commands) -> None:
    from carlegid_cli.arguments import EFFORTS

    batch = commands.add_parser(
        COMMAND, help="many coding tasks in parallel, one git worktree and branch each",
        description="Runs a list of coding tasks (a file of prompts and / or --issue N) on one git repository: each "
                    "in its own chat and worktree branch, as many at once as the measured RAM / VRAM allow. Each "
                    "item ends as a local branch with one commit; --open-prs also opens a draft pull request.",
        epilog="Exit codes: 0 every item done, 1 an item failed or was stopped, 2 a permission was denied (or a "
               "usage error).")
    batch.add_argument("file", nargs="?", help="the tasks: one prompt per line, JSONL, JSON or YAML ('-' = stdin)")
    batch.add_argument("--issue", "--issues", dest="issues", action="append", metavar="N[,N]",
                       help="an issue of the repository as a task (repeatable, or comma separated)")
    batch.add_argument("--project", metavar="PATH", help="the git repository (default: the current folder)")
    batch.add_argument("--jobs", "-j", type=int, metavar="N", help="at most N items at once (never more than measured)")
    batch.add_argument("--session-ram-mb", type=int, metavar="MB",
                       help="RAM one session may take, for the queue's size (default: the engine's allowance)")
    batch.add_argument("--open-prs", action="store_true",
                       help="push each finished item's branch and open a DRAFT pull request (default: local branches)")
    batch.add_argument("--summary", metavar="FILE", help="also save the JSON summary to FILE")
    batch.add_argument("--json", action="store_true", help="print the JSON summary on stdout (not the table)")
    batch.add_argument("--model", help="model of the items (default: the engine's)")
    batch.add_argument("--effort", choices=EFFORTS, default="normal", help="reasoning effort (default: normal)")
    batch.add_argument("--agent", metavar="NAME", help="a custom agent of CarlEgid works the items")
    batch.add_argument("--lang", metavar="CODE", help="language of the answers")
    batch.add_argument("--engine", metavar="URL", help="engine address (default: from config/settings.yaml)")
    batch.add_argument("--yes", "-y", action="store_true",
                       help="approve every permission request automatically (never a destructive action)")
    batch.add_argument("--allowed-tools", "--allowedTools", dest="allowed_tools", metavar="RULES", action="append",
                       help='tools allowed without a dialog: names or rules like "Bash(pytest:*)" (repeatable)')
    batch.add_argument("--disallowed-tools", "--disallowedTools", dest="disallowed_tools", metavar="RULES",
                       action="append", help="tools refused in the items (repeatable)")
    batch.add_argument("--permission-mode", choices=headless.PERMISSION_MODES, default="ask",
                       help="ask (default: not allowed = denied) | accept_edits | plan | full")
    batch.add_argument("--append-system-prompt", "--system-prompt", dest="append_system_prompt", metavar="TEXT",
                       help="instructions appended to CarlEgid's system prompt for every item")
    batch.add_argument("--max-turns", type=int, metavar="N", help="at most N agent steps in each item's turn")


# --------------------------------------------------------------------------- #
# One item
# --------------------------------------------------------------------------- #

@dataclass
class Item:
    n: int
    task: batch_tasks.Task
    state: str = "queued"
    title: str = ""
    conversation_id: str = ""
    branch: str = ""
    worktree: str = ""
    commit: dict = field(default_factory=dict)
    pr_url: str = ""
    exit_code: int | None = None
    error: str = ""
    result: str = ""
    log: str = ""
    started: float | None = None
    ended: float | None = None

    def report(self) -> dict[str, Any]:
        """What the engine keeps for the monitor."""
        tests = (self.commit.get("tests") or {}).get("status")
        return {key: value for key, value in (
            ("n", self.n), ("title", self.title), ("state", self.state), ("branch", self.branch),
            ("conversation_id", self.conversation_id), ("files", self.commit.get("file_count")),
            ("insertions", self.commit.get("insertions")), ("deletions", self.commit.get("deletions")),
            ("tests", tests), ("pr_url", self.pr_url), ("error", self.error[:300])) if value not in (None, "")}

    def summary(self) -> dict[str, Any]:
        commit = self.commit
        return {"n": self.n, "title": self.title, "issue": self.task.issue, "prompt": self.task.prompt[:500],
                "state": self.state, "conversation_id": self.conversation_id or None, "branch": self.branch or None,
                "worktree": self.worktree or None, "commit": commit.get("commit") or None,
                "commits": commit.get("commits"), "files": commit.get("files") or [],
                "file_count": commit.get("file_count"), "insertions": commit.get("insertions"),
                "deletions": commit.get("deletions"), "tests": commit.get("tests"), "pr_url": self.pr_url or None,
                "exit_code": self.exit_code, "error": self.error or None, "result": self.result[:MAX_RESULT_CHARS],
                "elapsed_s": round(self.ended - self.started, 1) if self.started and self.ended else None}


def batch_id(clock: float | None = None) -> str:
    moment = datetime.fromtimestamp(clock or time.time())
    return f"{moment:%Y%m%d-%H%M%S}-{os.urandom(2).hex()}"


def branch_for(batch: str, n: int, title: str) -> str:
    from carlegid_cli.batch_tasks import slug

    return f"carlegid/batch-{batch}-{n}-{slug(title)}"[:95].rstrip("-")


class BatchRun:
    def __init__(self, client: EngineClient, args: argparse.Namespace, folder: Path, tasks: list[batch_tasks.Task],
                 err: TextIO, clock=time.monotonic):
        self.client, self.args, self.folder, self.err, self.clock = client, args, folder, err, clock
        self.id = batch_id()
        self.items = [Item(n=index, task=task, title=task.title or (f"issue #{task.issue}" if task.issue else ""))
                      for index, task in enumerate(tasks, 1)]
        self.headless = headless.from_args(args)
        self.lock = threading.Lock()
        self.stopping = False
        self.capacity: dict[str, Any] = {}
        self.jobs = 1
        self.next_check = 0.0
        self.changed = True
        self.report_failed = False
        self.started_at = datetime.now().astimezone().isoformat(timespec="seconds")

    # -- output -------------------------------------------------------------

    def say(self, text: str) -> None:
        with self.lock:
            self.err.write(text + "\n")
            self.err.flush()

    def set_state(self, item: Item, state: str, detail: str = "") -> None:
        item.state = state
        self.changed = True
        if state == "running" and item.started is None:
            item.started = time.time()
        if state in FINAL:
            item.ended = item.ended or time.time()
        tail = f"  {detail}" if detail else ""
        self.say(f"[{item.n}/{len(self.items)}] {state:<11} {item.title[:60]}{tail}")

    # -- the queue ------------------------------------------------------------

    def measure(self) -> dict[str, Any]:
        query = {"model": self.args.model or ""}
        if self.args.session_ram_mb:
            query["session_ram_mb"] = str(self.args.session_ram_mb)
        return self.client.get(f"/api/coding-batches/capacity?{urllib.parse.urlencode(query)}") or {}

    def size_queue(self) -> None:
        self.capacity = self.measure()
        measured = max(1, int(self.capacity.get("jobs") or 1))
        self.jobs = min(measured, self.args.jobs) if self.args.jobs else measured
        ram = self.capacity.get("ram") or {}
        vram = self.capacity.get("vram") or {}
        sandbox = "a container per item" if self.capacity.get("session_container") else "the usual sandbox"
        self.say(f"batch {self.id}: {len(self.items)} items, {self.jobs} at once (measured {measured}: "
                 f"{', '.join(self.capacity.get('limited_by') or [])}; RAM free {ram.get('available_mb', '?')} MB, "
                 f"VRAM free {vram.get('free_mb', '?')} MB, model slots {self.capacity.get('model_slots', '?')}); "
                 f"{sandbox}; {'draft pull requests' if self.args.open_prs else 'local branches only'}")

    def room(self) -> bool:
        """Room in the RAM for one more session beside the running ones (measured now; unknown = yes)."""
        try:
            fits = self.measure().get("ram_fits")
        except EngineError:
            return True
        return fits is None or int(fits) >= 1

    def may_start(self, busy: bool) -> bool:
        """Another item beside running ones: only ROOM_EVERY_S after the last start (its session takes its memory
        first), and only when the RAM measured now holds one more session."""
        if not busy:
            return True
        if self.clock() < self.next_check:
            return False
        self.next_check = self.clock() + ROOM_EVERY_S
        return self.room()

    def run(self) -> None:
        pending, running = deque(self.items), {}
        last_report, interrupts = float("-inf"), 0
        while pending or running:
            try:
                if self.stopping:
                    while pending:
                        self.set_state(pending.popleft(), "not_started")
                elif pending and len(running) < self.jobs and self.may_start(bool(running)):
                    item = pending.popleft()
                    running[item.n] = threading.Thread(target=self.run_item, args=(item,), daemon=True)
                    running[item.n].start()
                    self.next_check = self.clock() + ROOM_EVERY_S
                for n, thread in list(running.items()):
                    if not thread.is_alive():
                        running.pop(n)
                if self.changed or self.clock() - last_report >= REPORT_EVERY_S:
                    self.report(False)
                    last_report = self.clock()
                time.sleep(TICK_S)
            except KeyboardInterrupt:
                interrupts += 1
                try:
                    if interrupts == 1:
                        self.stop()
                        continue
                except KeyboardInterrupt:
                    pass
                self.say("leaving now: the running turns were asked to stop")
                break
        for item in self.items:
            if item.state not in FINAL:
                self.set_state(item, "stopped" if item.conversation_id else "not_started")
        self.report(True)

    def stop(self) -> None:
        self.stopping = True
        busy = [item for item in self.items if item.state in ("starting", "running") and item.conversation_id]
        self.say(f"stopping: the queued items will not start, {len(busy)} running turn(s) asked to stop "
                 "(Ctrl+C again: leave now)")
        for item in busy:
            try:
                self.client.stop(item.conversation_id)
            except EngineError as exc:
                self.say(f"[{item.n}] could not stop the turn: {exc.detail}")

    def report(self, finished: bool) -> None:
        self.changed = False
        if self.report_failed and not finished:
            return
        body = {"title": f"{len(self.items)} tasks in {self.folder.name}", "folder": str(self.folder),
                "jobs": self.jobs, "finished": finished, "items": [item.report() for item in self.items]}
        try:
            self.client.request("PUT", f"/api/coding-batches/{self.id}", body)
        except EngineError as exc:
            if not self.report_failed:
                self.say(f"(the batch is not shown in carlegid monitor: {exc.detail})")
            self.report_failed = True

    # -- one item -----------------------------------------------------------

    def run_item(self, item: Item) -> None:
        try:
            self.work(item)
        except EngineError as exc:
            item.error = exc.detail
            self.set_state(item, "stopped" if self.stopping else "failed", exc.detail[:200])
        except Exception as exc:                       # noqa: BLE001 - one item never stops the batch
            item.error = f"{type(exc).__name__}: {exc}"
            self.set_state(item, "failed", item.error[:200])

    def work(self, item: Item) -> None:
        client, task = self.client, item.task
        self.set_state(item, "starting")
        conversation = client.create_conversation(model=self.args.model)
        item.conversation_id = conversation["id"]
        client.set_code_folder(item.conversation_id, str(self.folder))
        message = task.prompt
        if task.issue:
            issue = client.post(f"/api/coding-batches/items/{item.conversation_id}/issue", {"number": task.issue})
            item.title = task.title or f"#{task.issue} {issue.get('title') or ''}".strip()
            message = issue["message"] + (f"\n\n{task.prompt}" if task.prompt else "")
        item.branch = branch_for(self.id, item.n, item.title)
        state = client.post(f"/api/conversations/{item.conversation_id}/worktree",
                            {"branch": item.branch, "from_head": True})
        item.worktree = str(state.get("path") or "")
        if self.stopping:
            self.set_state(item, "stopped", "before its turn")
            return
        self.set_state(item, "running", item.branch)
        log = io.StringIO()
        options = TurnOptions(auto_yes=bool(self.args.yes), prompter=None, language=self.args.lang)
        result = run_turn(client, self.body(item, message), options, io.StringIO(), log)
        item.exit_code, item.result, item.log = result.exit_code, result.final or result.text, log.getvalue()[-4000:]
        if result.interrupted or self.stopping:
            self.set_state(item, "stopped", "turn stopped; its worktree is kept as it is")
            return
        self.set_state(item, "committing")
        item.commit = client.post(f"/api/coding-batches/items/{item.conversation_id}/commit",
                                  {"message": item.title or f"carlegid batch item {item.n}"})
        outcome = "denied" if result.denied else ("failed" if result.error else "done")
        if result.error:
            item.error = result.error
        if outcome == "done" and self.args.open_prs and item.commit.get("commits"):
            try:
                pull = client.post(f"/api/coding-batches/items/{item.conversation_id}/pull-request",
                                   {"confirm": True, "title": item.title, "summary": item.result,
                                    **({"issue": task.issue} if task.issue else {})})
                item.pr_url = str(pull.get("url") or "")
            except EngineError as exc:
                item.error = f"pull request not opened: {exc.detail}"
        stat, link = item.commit, f", {item.pr_url}" if item.pr_url else ""
        detail = (f"{stat.get('file_count', 0)} files +{stat.get('insertions', 0)} -{stat.get('deletions', 0)}, "
                  f"tests {(stat.get('tests') or {}).get('status', 'not_run')}{link}")
        self.set_state(item, outcome, detail)

    def body(self, item: Item, message: str) -> dict[str, Any]:
        body: dict[str, Any] = {"conversation_id": item.conversation_id, "message": message, "model": self.args.model,
                                "effort": self.args.effort, "computer_access": True}
        body.update({key: value for key, value in (("language", self.args.lang), ("agent", self.args.agent)) if value})
        body.update(self.headless.fields())
        return body

    # -- the end --------------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for item in self.items:
            counts[item.state] = counts.get(item.state, 0) + 1
        return {"type": "batch", "id": self.id, "folder": str(self.folder), "started_at": self.started_at,
                "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"), "jobs": self.jobs,
                "capacity": self.capacity, "open_prs": bool(self.args.open_prs), "counts": counts,
                "items": [item.summary() for item in self.items]}

    def exit_code(self) -> int:
        states = {item.state for item in self.items}
        if states & {"failed", "stopped", "not_started"}:
            return EXIT_ERROR
        return EXIT_DENIED if "denied" in states else EXIT_OK


def table(summary: dict[str, Any]) -> str:
    lines = [f"batch {summary['id']} on {summary['folder']}: "
             + ", ".join(f"{count} {state}" for state, count in sorted(summary["counts"].items()))]
    for item in summary["items"]:
        change = (f"{item['file_count']} files +{item['insertions']} -{item['deletions']}"
                  if item.get("file_count") is not None else "no changes recorded")
        tests = (item.get("tests") or {}).get("status") or "-"
        lines.append(f"  {item['n']:>3} {item['state']:<11} {item['branch'] or '-'}  {change}  tests {tests}"
                     + (f"  {item['pr_url']}" if item.get("pr_url") else "")
                     + (f"  ({item['error'][:120]})" if item.get("error") else ""))
    kept = [item for item in summary["items"] if item.get("worktree")]
    if kept:
        lines.append("The worktrees are kept (your folder is untouched). Look at a branch: git log -p <branch>; "
                     "remove a worktree: carlegid chat --resume <chat>, then /worktree discard (the branch stays).")
        lines += [f"  {item['n']:>3} chat {item['conversation_id']}  {item['worktree']}" for item in kept]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# The command
# --------------------------------------------------------------------------- #

def cmd_batch(client: EngineClient, args: argparse.Namespace, out: TextIO, err: TextIO, stdin: TextIO) -> int:
    from carlegid_cli import batch_tasks

    folder = Path(args.project or ".").expanduser().resolve()
    try:
        if args.jobs is not None and args.jobs < 1:
            raise ValueError("--jobs must be at least 1")
        if not (folder / ".git").exists():
            raise ValueError(f"not a git repository: {folder} (each item works on its own branch of it)")
        headless.from_args(args)
        tasks = batch_tasks.load(args.file, args.issues, stdin)
    except ValueError as exc:
        err.write(f"error: {exc}\n")
        return EXIT_DENIED                                   # a usage error, as argparse's
    if args.yes:
        err.write("warning: --yes approves every permission request of every item automatically "
                  "(commands, file changes, messages)\n")
    run = BatchRun(client, args, folder, tasks, err)
    try:
        run.size_queue()
    except EngineError as exc:
        err.write(f"error: {exc.detail}\n")
        return EXIT_ERROR
    run.run()
    summary = run.summary()
    if args.summary:
        try:
            Path(args.summary).expanduser().write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                                       encoding="utf-8")
        except OSError as exc:
            err.write(f"error: summary not saved: {exc}\n")
    out.write(json.dumps(summary, ensure_ascii=False) + "\n" if args.json else table(summary))
    out.flush()
    return run.exit_code()
