"""
"Review my diff": the uncommitted changes of a project reviewed on demand by the independent
reviewer of the coding turns (engine/agents/review/reviewer.py), outside a chat turn. The IDEs call it (VS Code
command and JetBrains action) and show the findings in their problems panel; the web interface may call it too.

The diff is the working tree against HEAD (untracked files included, binary and huge files skipped), of the project
and of every git repository among the chat's added folders (/add-dir; their paths relative to the project, e.g.
../lib/x.py), each also returned apart with its branch and status ("repos", shown by the web review dialog). The review
uses the chat's model (or the default one) with the steps of the configured verification level, within an
optional time limit; nothing is changed in the project.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import os
import subprocess
from pathlib import Path
from typing import Any
from engine.storage import space_routing
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

MAX_UNTRACKED_FILES = 40
MAX_UNTRACKED_BYTES = 200_000
GIT_TIMEOUT_S = 20
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"     # git's empty tree: the base of a repository without commits
REQUEST_TEXT = ("Review the uncommitted changes of this project (the diff of the working tree against the last commit) "
                "for bugs, regressions, missing tests and risks. Report only what the diff shows.")


class ReviewOnDemandError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _git_env() -> dict[str, str]:
    """The engine's environment minus the secret-looking variables (as the sandbox does), no prompts, C locale."""
    from engine.sandbox.core import SECRET_ENV

    env = {name: value for name, value in os.environ.items() if not SECRET_ENV.search(name)}
    return {**env, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


def _git(root: Path, *args: str) -> str:
    from engine.sandbox.git_safety import git_argv

    try:
        # The repository's own config never runs programs (fsmonitor, hooks, clean filters, external diff, textconv...)
        # Lenient decoding: a latin-1 or binary file in the diff never raises (review 2026-10-29)
        completed = subprocess.run(git_argv(root, "-c", "core.quotepath=off", *args, cwd_option=False), cwd=root,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace",
                                   timeout=GIT_TIMEOUT_S, env=_git_env())
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReviewOnDemandError(f"git failed: {exc}", 500) from exc
    if completed.returncode != 0:
        raise ReviewOnDemandError(f"git failed: {completed.stderr.strip()[:300]}", 400)
    return completed.stdout


def _added_file_diff(relative: str, content: str) -> str:
    """The unified diff that creates `relative` with this content (what git would show once the file is added)."""
    lines = content.splitlines(keepends=True)
    body = difflib.unified_diff([], lines, fromfile="/dev/null", tofile=f"b/{relative}", n=0)
    return f"diff --git a/{relative} b/{relative}\nnew file mode 100644\n" + "".join(body)


def working_tree_diff(root: Path, max_chars: int, prefix: str = "") -> str:
    """
    Unified diff of the working tree against HEAD, untracked text files included (as additions). prefix: put before
    every path (a repository beside the project: "../lib/").
    """
    if not (root / ".git").exists():
        raise ReviewOnDemandError("The project is not a git repository", 400)
    try:
        _git(root, "rev-parse", "--verify", "--quiet", "HEAD")
        base = "HEAD"
    except ReviewOnDemandError:
        base = EMPTY_TREE                                 # a repository without commits yet: everything is new
    names = [f"--src-prefix=a/{prefix}", f"--dst-prefix=b/{prefix}"] if prefix else []
    parts = [_git(root, "diff", base, "--patch", "--no-color", *names)]
    untracked = [line for line in _git(root, "ls-files", "--others", "--exclude-standard").splitlines() if line.strip()]
    for relative in untracked[:MAX_UNTRACKED_FILES]:
        path = root / relative
        try:
            if path.stat().st_size > MAX_UNTRACKED_BYTES:
                continue
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue                                      # binary or unreadable: not reviewed
        parts.append(_added_file_diff(prefix + relative, content))
    diff = "\n".join(part for part in parts if part.strip())
    return diff[:max_chars]


def repositories_diff(root: Path, conversation: dict | None, max_chars: int) -> tuple[str, list[dict]]:
    """
    (the diff of the project and of the added folders' repositories, one section per repository with its branch,
    status and diff). The project must be a repository unless an added folder is.
    """
    from engine.coding.workspace.added_folders import extra_roots_for
    from engine.coding.workspace.repo_changes import open_repositories, repo_state

    extras = [repo for repo in open_repositories(None, extra_roots_for(conversation, main=root)) if repo != root]
    repos = ([root] if (root / ".git").exists() or not extras else []) + extras
    sections, budget = [], max_chars
    for repo in repos:
        prefix = "" if repo == root else os.path.relpath(repo, root) + "/"
        diff = working_tree_diff(repo, max(budget, 0), prefix)
        budget -= len(diff)
        branch, status = repo_state(repo)
        sections.append({"root": str(repo), "name": repo.name, "project": repo == root, "branch": branch,
                         "status": status, "prefix": "", "diff": diff})
    return "\n".join(s["diff"] for s in sections if s["diff"].strip()), [s for s in sections if s["diff"].strip()]


def _finding_row(finding: Any, root: Path) -> dict:
    file = str(getattr(finding, "file", "") or "")
    absolute = str((root / file).resolve()) if file and not Path(file).is_absolute() else file
    return {"severity": getattr(finding, "severity", ""), "message": str(getattr(finding, "message", "")),
            "evidence": str(getattr(finding, "evidence", ""))[:600], "category": getattr(finding, "category", ""),
            "file": absolute, "line": getattr(finding, "line", None), "snippet": str(getattr(finding, "snippet", ""))[:1200]}


def project_for(services: ConversationStorage, conversation_id: str | None, path: str | None,
                user_id: str | None) -> tuple[dict | None, Path]:
    """(the user's own chat or None, the project folder): the chat's code folder unless a path is given."""
    conversation = services.conversations.get_conversation(conversation_id) if conversation_id else None
    if conversation_id and (conversation is None or conversation.get("user_id") != user_id):
        raise ReviewOnDemandError("Chat not found", 404)
    folder = path or (conversation or {}).get("code_folder")
    if not folder:
        raise ReviewOnDemandError("No project folder: open a project in the chat or give its path", 400)
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ReviewOnDemandError(f"Folder not found: {root}", 404)
    return conversation, root


async def review_working_tree(services, conversation_id: str | None, path: str | None, user_id: str | None,
                              max_seconds: float | None = None, session_factory=None) -> dict:
    """
    The review of the project's uncommitted changes: findings with file and line, plus a summary.
    session_factory: the reviewer's session factory (default: an agent session on the chat's model).
    """
    from engine.agents.review import levels
    from engine.agents.review.reviewer import IndependentReviewer, ReviewInputs, default_session_factory
    from engine.coding.strategies.code_verifier import MAX_REVIEW_DIFF_CHARS
    from engine.coding.verification.loop_hooks import verification_level
    from engine.llm.context.context_builder import estimate_text_tokens
    from engine.tools.framework.base import ToolContext

    conversation, root = project_for(services, conversation_id, path, user_id)
    # git off the loop (review 2026-10-29)
    diff, repos = await asyncio.to_thread(repositories_diff, root, conversation, MAX_REVIEW_DIFF_CHARS)
    if not diff.strip():
        return {"ran": False, "findings": [], "diagnostics": [], "summary": "No uncommitted changes to review",
                "model": "", "seconds": 0.0, "error": "", "repos": []}
    # a temporary chat of its own is CarlEgid's (storage.chat_spaces: the system's space, never a person's)
    with space_routing.system_scope(services.database, user_id, conversation is None):
        if conversation is None:
            conversation = services.conversations.create_conversation(user_id=user_id, temporary=True)
            conversation_id = conversation["id"]
        # the chat's model: on Auto ("auto" is no model) the one that wrote its last answer, else the default one
        from engine.agents.chat.compaction import main_model
        model_name = await main_model(services, conversation, services.conversations.list_messages(conversation_id))

        async def emit(event) -> None:
            pass

        context = ToolContext(conversation_id=conversation_id, model_name=model_name, services=services, emit=emit,
                              computer_access=True, user_id=user_id, project_root=root)
        level = verification_level(services.settings)
        if level == levels.OFF:
            level = levels.STANDARD
        plan = levels.plan_review(level, None, estimate_text_tokens(diff) + 1500, max_seconds)
        # Project review checks (.agents/checks): the same extra criteria as the reviewer of coding turns
        from engine.agents.review.checks import changed_paths, load_checks, load_guidelines, restricted_tools, step_limit
        from engine.agents.review.reviewer import REVIEW_TOOLS
        checks = load_checks(root, services.settings)
        guidelines = load_guidelines(root, changed_paths(diff), services.settings)
        factory = session_factory or default_session_factory(context, restricted_tools(checks, REVIEW_TOOLS))
        result = await IndependentReviewer(factory).review(ReviewInputs(REQUEST_TEXT, diff, checks=checks,
                                                                        guidelines=guidelines),
                                                           step_limit(checks, plan.steps))
        rows = [_finding_row(finding, root) for finding in result.findings]
        diagnostics = [{"file": row["file"], "line": row["line"] or 1, "message": row["message"], "severity": row["severity"],
                        "source": "CarlEgid review"} for row in rows if row["file"]]
        return {"ran": result.ran, "model": result.model, "seconds": round(result.seconds, 1), "summary": result.summary,
                "error": result.error, "findings": rows, "diagnostics": diagnostics, "root": str(root), "repos": repos}
