"""Git and SQL candidates: what a reset, a clean, a push or a DELETE would lose."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from engine.core.i18n import msg
from engine.security.guards.destructive_model import (
    PREVIEW_PATHS, SEVERITY_FULL, T_BRANCH, T_CLEAN, T_COMMITS_RESET, T_PUSH, T_PUSH_UNKNOWN, T_SQL, T_STASH,
    T_UNCOMMITTED, Finding, GuardEnv, _git, git_toplevel)
from engine.security.guards.destructive_rules import Candidate



def _repo_for(candidate: Candidate, base: Path, env: GuardEnv) -> Path | None:
    raw = candidate.data.get("repo")
    folder = env.resolve(raw, base) if raw else base
    return git_toplevel(folder)


def _status_lines(repo: Path, paths: list[str] | None = None, base: Path | None = None) -> list[str]:
    args = ["status", "--porcelain", "--untracked-files=no"]
    if paths:
        args += ["--", *paths]
    _, out = _git(base or repo, *args)
    return [line for line in out.splitlines() if line.strip()]


def _evaluate_git(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    repo = _repo_for(candidate, base, env)
    text = candidate.text
    if repo is None:
        return None                                              # not a repository: git will fail
    folder = env.resolve(candidate.data["repo"], base) if candidate.data.get("repo") else base
    kind = candidate.kind
    if kind == "git_reset_hard":
        changes = _status_lines(repo)
        target = candidate.data.get("target", "HEAD")
        _, lost = _git(repo, "log", "--oneline", f"{target}..HEAD")
        lost_commits = [line for line in lost.splitlines() if line.strip()]
        if not changes and not lost_commits:
            return Finding(kind, text, msg(T_UNCOMMITTED, count=0), nothing_lost=True)
        _, stat = _git(repo, "diff", "--stat", "HEAD")
        lines = changes[:PREVIEW_PATHS] + ([stat.strip().splitlines()[-1]] if stat.strip() else [])
        if lost_commits:
            lines += [msg(T_COMMITS_RESET, count=len(lost_commits))] + lost_commits[:PREVIEW_PATHS]
        return Finding(kind, text, msg(T_UNCOMMITTED, count=len(changes)), SEVERITY_FULL, lines, len(changes))
    if kind == "git_discard":
        paths = candidate.data.get("paths") or ["."]
        if not candidate.data.get("explicit"):
            # `git checkout x` without "--": a branch/commit switch unless x is a path of the working tree
            is_path = [p for p in paths if (folder / p).exists() or p == "."]
            code, _ = _git(repo, "rev-parse", "--verify", "--quiet", paths[0])
            if not is_path or (code == 0 and not (folder / paths[0]).exists()):
                return None
            paths = is_path
        changes = _status_lines(repo, paths, folder)
        if not changes:
            return Finding(kind, text, msg(T_UNCOMMITTED, count=0), nothing_lost=True)
        _, stat = _git(folder, "diff", "--stat", "HEAD", "--", *paths)
        lines = changes[:PREVIEW_PATHS] + ([stat.strip().splitlines()[-1]] if stat.strip() else [])
        return Finding(kind, text, msg(T_UNCOMMITTED, count=len(changes)), SEVERITY_FULL, lines, len(changes))
    if kind == "git_clean":
        args = [a for a in candidate.data.get("args", []) if a not in ("--force", "-i", "--interactive")]
        dry = []
        for arg in args:
            if arg.startswith("-") and not arg.startswith("--"):
                flags = arg[1:].replace("f", "").replace("i", "")
                if flags:
                    dry.append("-" + flags)
            else:
                dry.append(arg)
        _, out = _git(folder, "clean", "-n", *dry)
        files = [line.removeprefix("Would remove ").strip() for line in out.splitlines() if line.strip()]
        if not files:
            return Finding(kind, text, msg(T_CLEAN, count=0), nothing_lost=True)
        return Finding(kind, text, msg(T_CLEAN, count=len(files)), SEVERITY_FULL, files[:PREVIEW_PATHS], len(files))
    if kind == "git_branch_delete":
        lines, total = [], 0
        for branch in candidate.data.get("branches", []):
            _, out = _git(repo, "log", "--oneline", f"HEAD..{branch}", "--")
            commits = [line for line in out.splitlines() if line.strip()]
            total += len(commits)
            lines += [f"{branch}: {c}" for c in commits[:PREVIEW_PATHS]]
        if not total:
            return Finding(kind, text, msg(T_BRANCH, branch="", count=0), nothing_lost=True)
        branch = ", ".join(candidate.data.get("branches", []))
        return Finding(kind, text, msg(T_BRANCH, branch=branch, count=total), SEVERITY_FULL, lines, total)
    if kind == "git_stash_drop":
        _, out = _git(repo, "stash", "list")
        stashes = [line for line in out.splitlines() if line.strip()]
        if not stashes:
            return Finding(kind, text, msg(T_STASH, count=0), nothing_lost=True)
        dropped = stashes if candidate.data.get("action") == "clear" else stashes[:1]
        return Finding(kind, text, msg(T_STASH, count=len(dropped)), SEVERITY_FULL, dropped[:PREVIEW_PATHS], len(dropped))
    if kind == "git_push_force":
        return _evaluate_push(candidate, repo, text)
    return None


def _evaluate_push(candidate: Candidate, repo: Path, text: str) -> Finding:
    operands = candidate.data.get("operands", [])
    _, current = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    current = current.strip()
    if operands:
        remote, refspecs = operands[0], operands[1:]
    else:
        _, upstream = _git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        remote = upstream.strip().split("/", 1)[0] if upstream.strip() else "origin"
        refspecs = []
    if not refspecs:
        refspecs = [current]
    lines, total, unknown = [], 0, False
    for spec in refspecs:
        spec = spec.lstrip("+")
        local, _, remote_branch = spec.partition(":")
        remote_branch = remote_branch or local
        if local in ("", "HEAD"):
            local = local or ""
        remote_ref = f"{remote}/{remote_branch.removeprefix('refs/heads/')}"
        code, _ = _git(repo, "rev-parse", "--verify", "--quiet", remote_ref)
        if code != 0:
            unknown = True
            continue
        if not local:                                          # ":branch" deletes the remote branch
            _, out = _git(repo, "log", "--oneline", remote_ref, "-n", "50")
        else:
            _, out = _git(repo, "log", "--oneline", f"{local}..{remote_ref}")
        commits = [line for line in out.splitlines() if line.strip()]
        total += len(commits)
        _, ahead = _git(repo, "log", "--oneline", f"{remote_ref}..{local or 'HEAD'}")
        lines += [f"- {c}" for c in commits[:PREVIEW_PATHS]]
        if ahead.strip():
            lines.append(f"+ {len(ahead.strip().splitlines())} local commit(s) pushed in their place")
    if unknown and not total:
        return Finding("git_push_force", text, msg(T_PUSH_UNKNOWN, remote=remote), SEVERITY_FULL, lines)
    return Finding("git_push_force", text, msg(T_PUSH, count=total), SEVERITY_FULL, lines, total)


def _evaluate_sql(candidate: Candidate, env: GuardEnv, base: Path) -> Finding:
    statements = candidate.data.get("statements", [])
    lines = list(statements[:PREVIEW_PATHS])
    database = candidate.data.get("database")
    if database and candidate.data.get("client") in ("sqlite3", "python"):
        path = env.resolve(database, base)
        if path.is_file():
            lines += _sqlite_counts(path, statements)
    return Finding("sql", candidate.text or statements[0], msg(T_SQL, count=len(statements)), SEVERITY_FULL, lines,
                   len(statements))


def _sqlite_counts(path: Path, statements: list[str]) -> list[str]:
    names = set()
    for statement in statements:
        match = re.search(r"(?:table|from|truncate)\s+(?:if\s+exists\s+)?[\"`\[]?([\w.]+)", statement, re.IGNORECASE)
        if match:
            names.add(match.group(1).split(".")[-1])
    lines = []
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        try:
            for name in sorted(names):
                try:
                    rows = connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                    lines.append(f"{name}: {rows} rows")
                except sqlite3.Error:
                    pass
        finally:
            connection.close()
    except sqlite3.Error:
        pass
    return lines
