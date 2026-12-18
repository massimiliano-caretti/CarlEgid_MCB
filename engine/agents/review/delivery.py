"""
Engineer-style delivery report: a collapsible card under the final answer of a turn that changed files.

It complements the model's short prose summary (it never replaces it) with the facts, all taken from what the
turn recorded, never from what the model says:
  goal       the request and its requirements checklist (engine/agents/modes/requirements.py) with statuses; with
             agent.deliverable_checks the requested properties of a deliverable and the outcome (EV-1: a turn that
             made a document, a table, an AppliCE, a sound, a video, a 3D model or a picture gets the card for them)
  files      changed files with +/- line counts (restore point originals vs the files now), first changed line
             and a snippet (clickable: opens the code in the canvas)
  decisions  plan / todo list of the turn and the decisions recorded by the run (strategy resets, debugging
             stages, fix rounds, compactions)
  tests      the runs of the evidence log with their outcome; "not run" when there is no evidence (no claims
             without evidence)
  checks     deterministic findings: static checks, regressions, reviewer findings (confirmed / unverified)
  limits     known limits and unverified items (unmet requirements, tests not run after the last change,
             skipped verification steps, unverified findings, unfinished todo items, uncovered lines) and the
             assumptions the agent declared instead of asking (Intent Contract, kind "assumption")
  repos      one section per git repository the turn changed (the project and the /add-dir folders), with branch,
             status and the diff (engine/coding/workspace/repo_changes.py)
  undo       the restore point of the turn (Undo button / undo_changes) and git commands per repository
  try        run/test commands detected from the project
  tour       agent.delivery_tour (off by default): the diff grouped by dependency or by kind, each group with its
             hunks, its diff, the tests covering it, base and head commit, superseded by a newer delivery
             (engine/agents/review/tour.py)
  resume     when the turn did not finish: what is missing and how to resume (engine/agents/review/resume_report.py);
             a coding turn that changed no file but did not finish gets the card for this section alone

Attachment shape (kind "delivery_report"):
{ "id", "kind": "delivery_report", "name": "delivery_report", "run_id",
  "goal": {"request", "requirements": [{"id", "text", "status"}],
           "properties": [{"id", "kind", "text", "status", "reason", "reason_key", "reason_params", "file"}],
           "outcome": "complete|partial|unverified"},    # properties / outcome: EV-1 only
  "files": [{"path", "added", "removed", "new", "deleted", "line", "snippet", "language"}],
  "decisions": [{"type", "text"}],
  "tests": {"status": "passed|failed|not_run|stale", "scope": "full|targeted|", "empty_runs": n,
            "runs": [{"source", "ok", "passed", "failed", "failing", "after_last_change", "full_suite"}]},
  "checks": [{"kind", "count", "text"}],
  "limits": [{"kind", "text"}],
  "repos": [{"root", "name", "git", "project", "branch", "status", "prefix", "files", "added", "removed", "diff",
             "truncated"}],
  "undo": {"checkpoint": n | None, "git": bool, "commands": [...]},
  "try": [{"kind": "test|run", "command"}],
  "resume": {...} | None, "tour": {...} (only with agent.delivery_tour) }
Labels are translated by the interface (interface/js/components/run_view.js renderDeliveryReport).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shlex
from pathlib import Path
from typing import Any

from engine.core.ids import new_id
from engine.core.service_views import MemoryKnowledge, PermissionsSandbox, TurnReview

logger = logging.getLogger(__name__)

MAX_FILES = 40
MAX_DECISIONS = 12
MAX_LIMITS = 14
SNIPPET_LINES = 4
LANGUAGES = {".py": "python", ".js": "javascript", ".ts": "typescript", ".go": "go", ".rs": "rust", ".java": "java",
             ".rb": "ruby", ".sh": "bash", ".html": "html", ".css": "css", ".json": "json", ".md": "markdown"}
DECISION_TYPES = {"strategy_reset", "strategy_stop", "debug_stage", "fix_round", "compaction", "resume",
                  "finding_check", "reproduction", "fix_round_budget", "fresh_restart"}     # reproduction: the bug's test failed before / passes after
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _relative(path: Path, root: Path | None) -> str:
    if root is not None:
        try:
            return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
        except (ValueError, OSError):
            pass
    return str(path)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
    except OSError:
        return None


def file_rows(changes: list[tuple[Path, str | None]], root: Path | None, modified: list[Path]) -> list[dict]:
    """Changed files with +/- counts from the originals of the restore point (files without one: counts unknown)."""
    from engine.agents.runs.task_store import count_changes, unified_diff

    rows, seen = [], set()
    for path, original in changes:
        resolved = Path(path).resolve()
        seen.add(resolved)
        current = _read(resolved)
        display = _relative(resolved, root)
        diff = unified_diff(display, original, current)
        added, removed = count_changes(diff)
        if not diff and original == current:
            continue                                            # changed and changed back
        line = first_changed_line(diff)
        rows.append({"path": display, "added": added, "removed": removed, "new": original is None,
                     "deleted": current is None, "line": line, "snippet": _snippet(current, line),
                     "language": LANGUAGES.get(resolved.suffix, "")})
    for path in modified:
        resolved = Path(path).resolve()
        if resolved in seen:
            continue
        current = _read(resolved)
        rows.append({"path": _relative(resolved, root), "added": None, "removed": None, "new": False,
                     "deleted": current is None, "line": 1, "snippet": _snippet(current, 1),
                     "language": LANGUAGES.get(resolved.suffix, "")})
    return rows[:MAX_FILES]


def first_changed_line(diff: str) -> int:
    """Line (in the new file) of the first added line of a unified diff (1 when nothing was added)."""
    current = None
    for text in diff.splitlines():
        match = HUNK.match(text)
        if match:
            current = int(match.group(1))
        elif current is not None and not text.startswith(("---", "+++")):
            if text.startswith("+"):
                return max(1, current)
            if not text.startswith("-"):
                current += 1
    return 1


def _snippet(content: str | None, line: int) -> str:
    if not content:
        return ""
    lines = content.splitlines()
    start, end = max(0, line - 1 - SNIPPET_LINES), min(len(lines), line + SNIPPET_LINES + 4)
    return "\n".join(lines[start:end])[:1500]


def test_section(evidence) -> dict:
    """Only what the evidence shows: no run = "not_run", files changed after the last run = "stale"."""
    runs = [{"source": run.source, "ok": run.ok, "passed": run.passed, "failed": run.failures,
             "failing": list(run.failing[:6]), "after_last_change": run.after_last_edit,
             "full_suite": getattr(run, "full_suite", None)}
            for run in (getattr(evidence, "test_runs", None) or [])][-6:]
    if not runs:
        status = "not_run"
    elif not runs[-1]["after_last_change"]:
        status = "stale"
    else:
        status = "passed" if runs[-1]["ok"] else "failed"
    # Scope of the evidence: "full" (the whole suite ran after the last change) or "targeted" (only some tests)
    full_status = getattr(evidence, "full_suite_status", "") or ""
    if status in ("passed", "failed"):
        fresh_full = any(r["after_last_change"] and r["full_suite"] is not False for r in runs)
        scope = "full" if full_status in ("passed", "failed") or (not full_status and fresh_full) else "targeted"
    else:
        scope = ""
    selection = getattr(evidence, "test_selection", None) or {}
    return {"status": status, "runs": runs, "available": getattr(evidence, "tests_available", None),
            "regressions": list(getattr(evidence, "regressions", []) or [])[:8], "scope": scope,
            "empty_runs": int(getattr(evidence, "empty_runs", 0) or 0),
            "selection": [{"test": test, "reason": reason} for test, reason in list(selection.items())[:12]]}


def check_rows(evidence, findings: list) -> list[dict]:
    rows = []
    static = getattr(evidence, "static", None) or {}
    if static.get("checked") or static.get("problems"):
        rows.append({"kind": "static", "count": len(static.get("problems") or []),
                     "text": ", ".join(static.get("checked") or [])})
    if getattr(evidence, "regressions", None):
        rows.append({"kind": "regressions", "count": len(evidence.regressions), "text": ", ".join(evidence.regressions[:4])})
    confirmed = [f for f in findings if getattr(f, "verification", "") != "unverified" and f.blocking]
    unverified = [f for f in findings if getattr(f, "verification", "") == "unverified"]
    low = [f for f in findings if not f.blocking and getattr(f, "verification", "") != "unverified"]
    if confirmed:
        rows.append({"kind": "findings", "count": len(confirmed), "text": "; ".join(f.as_line() for f in confirmed[:3])})
    if unverified:
        rows.append({"kind": "findings_unverified", "count": len(unverified), "text": ""})
    if low:
        rows.append({"kind": "findings_low", "count": len(low), "text": ""})
    app = getattr(evidence, "app", None) or {}
    if app and not app.get("not_run"):
        rows.append({"kind": "app", "count": 0 if app.get("ok") else 1, "text": app.get("url") or ""})
    return rows


def limit_rows(evidence, tests: dict, review, requirements: list[dict], todos: list[dict]) -> list[dict]:
    rows = []
    for item in requirements:
        if item.get("status") == "unmet":
            rows.append({"kind": "requirement_unmet", "text": item.get("text", "")})
        elif item.get("status") not in ("met",):
            rows.append({"kind": "requirement_unchecked", "text": item.get("text", "")})
    for item in getattr(evidence, "check_crashes", None) or []:
        rows.append({"kind": "skipped", "text": item.get("text", "")})          # a check crashed: not verified
    if tests["status"] == "not_run":
        rows.append({"kind": "tests_not_run", "text": ""})
    elif tests["status"] == "stale":
        rows.append({"kind": "tests_stale", "text": ""})
    elif tests["status"] == "passed" and tests.get("scope") == "targeted":
        rows.append({"kind": "tests_targeted", "text": ""})                     # "tests pass" only for some tests
    for finding in getattr(review, "findings", None) or []:
        if getattr(finding, "verification", "") == "unverified":
            rows.append({"kind": "finding_unverified", "text": finding.as_line()})
    sent = getattr(review, "sent_to_fix", set()) or set()
    for index, finding in enumerate(getattr(review, "findings", None) or []):
        if finding.blocking and index not in sent and getattr(finding, "verification", "") != "unverified":
            rows.append({"kind": "finding_open", "text": finding.as_line()})
    for item in getattr(evidence, "skipped", None) or []:
        text = item.get("text") if isinstance(item, dict) else str(item)
        if text:
            rows.append({"kind": "skipped", "text": text})
    for item in getattr(review, "skipped", None) or []:
        rows.append({"kind": "skipped", "text": str(item)})
    for item in todos:
        rows.append({"kind": "todo", "text": item.get("text", "")})
    for item in (getattr(evidence, "uncovered", None) or [])[:4]:
        rows.append({"kind": "uncovered", "text": str(item)})
    unique, seen = [], set()
    for row in rows:
        key = (row["kind"], row["text"])
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique[:MAX_LIMITS]


def decision_rows(services: MemoryKnowledge, conversation_id: str, recorder) -> list[dict]:
    rows = []
    try:
        from engine.agents.review.coordinator import plan_text
        plan = plan_text(services, conversation_id)
    except Exception:
        plan = ""
    for line in plan.splitlines():
        line = line.strip(" -*\t")
        if line:
            rows.append({"type": "plan", "text": line[:240]})
        if len(rows) >= 6:
            break
    store = getattr(recorder, "store", None)
    if store is not None:
        try:
            recorder.checkpoint()
            for event in store.events(recorder.run_id):
                if event["kind"] == "decision" and event.get("type") in DECISION_TYPES:
                    rows.append({"type": event["type"], "text": str(event.get("text") or "")[:240]})
        except Exception as exc:
            logger.debug("Decisions of the run not read: %s", exc)
    return rows[:MAX_DECISIONS]


def undo_section(services: PermissionsSandbox, conversation_id: str, root: Path | None, files: list[dict], checkpoint: int | None,
                 repos: list[dict] | None = None) -> dict:
    """The restore point and the git commands, per repository (`git -C <repo>` for the ones beside the project)."""
    from engine.coding.workspace.repo_changes import git_root

    point = None
    try:
        points = services.checkpoints.list(conversation_id) if getattr(services, "checkpoints", None) else []
        point = next((p["id"] for p in points if p["id"] == checkpoint), None) or (points[0]["id"] if points else None)
    except Exception:
        point = None
    if repos:
        groups = [(repo["prefix"], repo["root"], repo["files"]) for repo in repos if repo["git"]]
    else:
        groups = [("", "", [f["path"] for f in files])] if git_root(root) is not None else []
    created_paths = {f["path"] for f in files if f["new"]}
    commands = []
    for prefix, folder, names in groups:
        git = f"git -C {shlex.quote(folder)}" if prefix else "git"
        changed = [shlex.quote(name) for name in names if prefix + name not in created_paths]
        created = [shlex.quote(prefix + name) for name in names if prefix + name in created_paths]
        if changed:
            commands.append(f"{git} diff -- {' '.join(changed)}")
            commands.append(f"{git} restore -- {' '.join(changed)}")
        if created:
            commands.append(f"rm {' '.join(created)}")
    return {"checkpoint": point, "git": bool(groups), "commands": commands}


def try_commands(root: Path | None, files: list[dict]) -> list[dict]:
    """Run/test commands detected from the project files (nothing is executed here)."""
    if root is None or not Path(root).is_dir():
        return []
    root = Path(root)
    commands: list[dict] = []
    changed_tests = [f["path"] for f in files if re.search(r"(^|/)test_[^/]+\.py$|_test\.py$", f["path"])]
    python_project = any((root / name).exists() for name in ("pyproject.toml", "setup.py", "setup.cfg", "pytest.ini",
                                                             "requirements.txt")) or any(root.glob("*.py"))
    if python_project and ((root / "tests").is_dir() or (root / "test").is_dir() or changed_tests
                           or (root / "pytest.ini").exists()):
        target = " ".join(shlex.quote(t) for t in changed_tests[:3])
        commands.append({"kind": "test", "command": f"python -m pytest -q {target}".strip()})
    package = root / "package.json"
    if package.is_file():
        try:
            scripts = (json.loads(package.read_text(encoding="utf-8")) or {}).get("scripts") or {}
        except (OSError, ValueError):
            scripts = {}
        if "test" in scripts:
            commands.append({"kind": "test", "command": "npm test"})
        for name in ("dev", "start"):
            if name in scripts:
                commands.append({"kind": "run", "command": "npm start" if name == "start" else "npm run dev"})
                break
    if (root / "Cargo.toml").is_file():
        commands += [{"kind": "test", "command": "cargo test"}, {"kind": "run", "command": "cargo run"}]
    if (root / "go.mod").is_file():
        commands.append({"kind": "test", "command": "go test ./..."})
    makefile = root / "Makefile"
    if makefile.is_file():
        try:
            targets = set(re.findall(r"^([A-Za-z_][\w-]*):", makefile.read_text(encoding="utf-8", errors="replace"), re.M))
        except OSError:
            targets = set()
        if "test" in targets and not any(c["kind"] == "test" for c in commands):
            commands.append({"kind": "test", "command": "make test"})
        if "run" in targets:
            commands.append({"kind": "run", "command": "make run"})
    for row in files:
        path = root / row["path"]
        if path.suffix == ".py" and not row["deleted"] and not changed_tests.count(row["path"]):
            content = _read(path) or ""
            if "__main__" in content:
                commands.append({"kind": "run", "command": f"python {shlex.quote(row['path'])}"})
                break
    unique, seen = [], set()
    for item in commands:
        if item["command"] not in seen:
            seen.add(item["command"])
            unique.append(item)
    return unique[:6]


def property_section(loop) -> dict:
    """EV-1 (agent.deliverable_checks): the requested properties of a deliverable with their statuses (passed / failed
    / unverified / inapplicable, engine/agents/review/deliverable_check.py) and the outcome (complete / partial /
    unverified); {} when the turn checked none."""
    found = getattr(loop, "deliverable_properties", None)
    return {"properties": found.rows(), "outcome": found.outcome()} if found else {}


def assumption_rows(loop) -> list[dict]:
    """Assumptions the agent declared instead of asking (Intent Contract, engine/agents/intent); [] without any."""
    intent = getattr(loop, "intent", None)
    return [row for row in intent.summary_rows() if row["kind"] == "assumption"] if intent is not None else []


def _turn_changes(services: PermissionsSandbox, conversation_id: str) -> list[tuple[Path, str | None]]:
    try:
        return services.checkpoints.turn_changes(conversation_id) if getattr(services, "checkpoints", None) else []
    except Exception:
        return []


def _report_root(context) -> Path | None:
    root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    return Path(root) if root else None


def turn_repos(services: PermissionsSandbox, context) -> list[dict]:
    """The repository sections of the turn (git calls: run it off the event loop)."""
    from engine.coding.workspace.repo_changes import repo_sections

    return repo_sections(_turn_changes(services, context.conversation_id), _report_root(context),
                         tuple(getattr(context, "extra_roots", None) or ()))


def build_report(services: TurnReview, loop, context, user_text: str, recorder=None, repos: list[dict] | None = None) -> dict:
    """
    The card data (see the module docstring). Pure reading: no model call, nothing executed. repos: the sections of
    turn_repos when the caller computed them off the event loop (None = computed here).
    """
    from engine.agents.review.evidence_port import collect_evidence

    conversation_id = context.conversation_id
    review = getattr(loop, "turn_review", None)
    evidence = getattr(review, "evidence", None) or collect_evidence(loop)
    root = _report_root(context)
    changes = _turn_changes(services, conversation_id)
    if repos is None:
        repos = turn_repos(services, context)
    files = file_rows(changes, root, list(getattr(loop, "modified_files", None) or []))
    requirements_set = getattr(loop, "requirements", None)
    requirements = [{"id": r.id, "text": r.text, "status": r.status} for r in requirements_set.items] \
        if requirements_set else []
    goal = {"request": _text(user_text)[:400], "requirements": requirements, **property_section(loop)}
    tests = test_section(evidence)
    try:
        from engine.agents.review.todos import TODO_STORE
        todos = [item.to_dict() for item in TODO_STORE.unfinished(conversation_id)]
    except Exception:
        todos = []
    checkpoint = None
    if recorder is not None:
        checkpoint = (getattr(recorder, "_extra", {}).get("checkpoint") or {}).get("id")
    from engine.agents.review import resume_report
    return {
        "id": f"delivery-{new_id()}", "kind": "delivery_report", "name": "delivery_report",
        "run_id": getattr(recorder, "run_id", None),
        "goal": goal,
        "files": files,
        "decisions": decision_rows(services, conversation_id, recorder),
        "tests": tests,
        "checks": check_rows(evidence, list(getattr(review, "findings", None) or [])),
        "limits": [row for row in limit_rows(evidence, tests, review, [{"text": r["text"], "status": r["status"]}
                                                                       for r in requirements], todos)
                   if files or not goal.get("properties") or not row["kind"].startswith("tests_")]
        + assumption_rows(loop),                  # a document's report: no "tests not run" line
        "repos": repos,
        "undo": undo_section(services, conversation_id, root, files, checkpoint, repos),
        "try": try_commands(root, files),
        "resume": resume_report.for_turn(loop, recorder, tests),       # launch report point 6 (None: finished)
    }


async def attach_delivery_report(services: TurnReview, loop, context, user_text: str, emit, recorder=None) -> dict | None:
    """
    Builds the report and attaches it to the last answer of the turn: when files changed, or when the turn did not
    finish (the "what is missing and how to resume" section, even with no file changed; the caller asks
    resume_report.for_turn first for a turn that changed nothing). Never raises.
    """
    try:
        repos = await asyncio.to_thread(turn_repos, services, context)      # git status / branch: off the loop
        report = build_report(services, loop, context, user_text, recorder, repos=repos)
        if not report["files"] and not report.get("resume") and not report["goal"].get("properties"):
            return None
        proof = (getattr(getattr(loop, "turn_review", None), "card", None) or {}).get("proof")
        if proof:                                  # CA-3: still the tree the checks ran on? (best-of-N, expert...)
            from engine.coding.verification import proof as proof_block
            report["proof"] = await asyncio.to_thread(proof_block.check, proof, _report_root(context))
            if recorder is not None:
                recorder.set_part("proof", report["proof"])
                recorder.set_part("proof_root", str(_report_root(context) or ""))   # read again by the Run API
        from engine.agents.review import tour
        if report["files"] and tour.enabled(services):   # GRK-02 agent.delivery_tour (off: the report as before)
            await tour.attach(services, loop, context, report, recorder)
        from engine.agents.review.coordinator import attach_card
        await attach_card(services, context.conversation_id, report, emit)
        if recorder is not None:
            recorder.set_part("report", report)
        return report
    except Exception as exc:                      # the report is an extra: the answer stays
        logger.warning("Delivery report not attached: %s", exc, exc_info=True)
        return None
