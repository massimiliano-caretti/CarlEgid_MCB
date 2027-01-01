"""
FEAT-7: the automations kept in a Git repository, off by default (integrations.automation_git.enabled).

On, every save of an automation (create, edit, pause / resume, delete, restore) writes the automation as one YAML file
(automations/<name>-<id8>.yaml: its name, skill text, parameters, schedule, delivery and pre-approved tools, never a
secret, never its run state) into a local repository and commits it under the name of the CarlEgid account that
made the change. So:

    history(settings, task_id)          who changed it, when and how (the commits of its file, newest first)
    version(settings, task_id, sha)     the automation as it was at one commit (restored through the normal edit,
                                        with its checks: the owner-only rules, the schedule, the tools)
    push(settings)                      the commits sent to the owner's remote (integrations.automation_git.remote),
                                        where they can be reviewed by pull request; never without a remote

Git runs as a child process with no hooks, no signing, no pager, no prompt for credentials and no system or global
configuration (a repository CarlEgid writes is never steered by a ~/.gitconfig alias or hook); the repository is
data/automations_git unless `folder` says otherwise. Each save is one `git add` + `git commit` (about 10 ms), run off
the event loop by the caller. A failure is logged and never fails the save of the automation itself.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

import yaml

from engine.core.service_views import MemoryKnowledge

logger = logging.getLogger(__name__)

SECTION = "automation_git"
FOLDER = "automations"
TIMEOUT_S = 30
MAX_HISTORY = 100
SHA = re.compile(r"^[0-9a-f]{7,40}$")
KEPT = ("title", "kind", "schedule_type", "schedule", "enabled", "parameters", "delivery", "allowed_tools",
        "webhooks", "inbound_trigger")
_LOCK = threading.Lock()


class GitProblem(RuntimeError):
    """Git failed or is missing; the message names why (never a credential)."""


def options(settings: Any) -> dict[str, Any]:
    from engine.core.settings import integration_options

    return integration_options(settings, SECTION)


def enabled(settings: Any) -> bool:
    return options(settings).get("enabled") is True


def repo_dir(settings: Any) -> Path:
    folder = str(options(settings).get("folder") or "").strip()
    return Path(folder).expanduser() if folder else Path(settings.paths.data_dir) / "automations_git"


def _environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
                "GIT_PAGER": "cat", "LC_ALL": "C"})
    return env


def git(repo: Path, *arguments: str, check: bool = True) -> str:
    """One git command in `repo` (GitProblem when it fails and `check`)."""
    command = ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "commit.gpgsign=false", "-c", "core.quotepath=off",
               *arguments]
    try:
        done = subprocess.run(command, cwd=repo, env=_environment(), capture_output=True, text=True,
                              timeout=TIMEOUT_S, check=False)
    except FileNotFoundError:
        raise GitProblem("git is not installed") from None
    except subprocess.TimeoutExpired:
        raise GitProblem(f"git {arguments[0]} did not answer in {TIMEOUT_S} s") from None
    if check and done.returncode != 0:
        raise GitProblem(f"git {arguments[0]}: {(done.stderr or done.stdout).strip().splitlines()[-1:] or ['failed']}")
    return done.stdout


def ensure_repo(settings: Any) -> Path:
    repo = repo_dir(settings)
    if not (repo / ".git").is_dir():
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "-q", "-b", "main")
        (repo / FOLDER).mkdir(exist_ok=True)
        (repo / "README.md").write_text("# CarlEgid automations\n\nOne YAML file per automation, written by CarlEgid "
                                        "at every change. Edit them through CarlEgid: a change made here is applied "
                                        "only when it is restored from the automation's history.\n", encoding="utf-8")
        git(repo, "add", "README.md")
        git(repo, "-c", "user.name=CarlEgid", "-c", "user.email=carlegid@localhost", "commit", "-q", "-m",
            "Automations repository")
    return repo


def slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:40]
    return value or "automation"


def file_of(repo: Path, task_id: str) -> Path | None:
    """The file of an automation, whatever its name became (the id's first 8 characters end it)."""
    suffix = f"-{str(task_id)[:8]}.yaml"
    return next((path for path in sorted((repo / FOLDER).glob(f"*{suffix}"))), None)


def document(task: dict[str, Any], skill_text: str) -> dict[str, Any]:
    """What is versioned of an automation: what the owner edits, never its run state or a secret."""
    data = {key: task.get(key) for key in KEPT if key in task}
    data["schedule"] = {key: value for key, value in (task.get("schedule") or {}).items() if key != "allowed_tools"}
    data["skill_text"] = skill_text or ""
    data["id"] = task["id"]
    return data


def _author(name: str) -> tuple[str, str]:
    clean = re.sub(r"[<>\n\r]", "", str(name or "").strip())[:60] or "CarlEgid"
    return clean, f"{slug(clean)}@carlegid.local"


def record(settings: Any, task: dict[str, Any], skill_text: str, author: str, action: str) -> str:
    """Writes the automation's file (removed for `action` "delete") and commits it; the commit's sha, "" when nothing
    changed. Thread-safe; GitProblem when git fails."""
    with _LOCK:
        repo = ensure_repo(settings)
        old = file_of(repo, task["id"])
        target = repo / FOLDER / f"{slug(task.get('title', ''))}-{str(task['id'])[:8]}.yaml"
        if action == "delete":
            if old is None:
                return ""
            git(repo, "rm", "-q", "--", str(old.relative_to(repo)))
        else:
            if old is not None and old != target:
                git(repo, "mv", "--", str(old.relative_to(repo)), str(target.relative_to(repo)))
            target.parent.mkdir(exist_ok=True)
            target.write_text(yaml.safe_dump(document(task, skill_text), allow_unicode=True, sort_keys=False,
                                             width=118), encoding="utf-8")
            git(repo, "add", "--", str(target.relative_to(repo)))
        if not git(repo, "status", "--porcelain").strip():
            return ""
        name, email = _author(author)
        title = str(task.get("title") or task["id"])[:80]
        git(repo, "-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", f"{action}: {title}")
        return git(repo, "rev-parse", "HEAD").strip()


def record_quietly(settings: Any, task: dict[str, Any] | None, skill_text: str, author: str, action: str) -> str:
    """record() when the switch is on; a failure is logged, never raised (the automation is saved anyway)."""
    if not task or not enabled(settings):
        return ""
    try:
        return record(settings, task, skill_text, author, action)
    except (GitProblem, OSError, yaml.YAMLError) as exc:
        logger.warning("Automation %s not versioned: %s", task.get("id"), exc)
        return ""


def author_of(user: dict[str, Any] | None) -> str:
    """The name a change is committed under: the account's display name or user name, "owner" at this computer."""
    user = user or {}
    return str(user.get("display_name") or user.get("username") or "owner")


async def keep_version(services: MemoryKnowledge, task: dict[str, Any] | None, user: dict[str, Any] | None,
                       action: str) -> str:
    """record_quietly() of an automation (a task with a skill) off the event loop, with its current skill text."""
    import asyncio

    if not task or not task.get("skill_id") or not enabled(services.settings):
        return ""
    skill = services.skills.get(task["skill_id"])
    text = skill["code"] if skill and skill.get("user_id") == task.get("user_id") else ""
    return await asyncio.to_thread(record_quietly, services.settings, task, text, author_of(user), action)


def history(settings: Any, task_id: str) -> list[dict[str, str]]:
    """The commits of an automation's file, newest first: sha, author, ISO date, message."""
    repo = repo_dir(settings)
    if not (repo / ".git").is_dir():
        return []
    pattern = f"{FOLDER}/*-{str(task_id)[:8]}.yaml"
    out = git(repo, "log", f"-{MAX_HISTORY}", "--format=%H%x1f%an%x1f%aI%x1f%s", "--", pattern, check=False)
    rows = []
    for line in out.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4:
            rows.append({"sha": parts[0], "author": parts[1], "date": parts[2], "message": parts[3]})
    return rows


def version(settings: Any, task_id: str, sha: str) -> dict[str, Any]:
    """The automation as it was at commit `sha` (GitProblem when that commit has no file of it)."""
    if not SHA.match(str(sha or "")):
        raise GitProblem("not a commit id")
    found = next((row for row in history(settings, task_id) if row["sha"].startswith(sha)), None)
    if found is None:
        raise GitProblem("this commit is not in the automation's history")
    repo = repo_dir(settings)
    names = git(repo, "ls-tree", "-r", "--name-only", found["sha"], "--", FOLDER + "/")
    path = next((name for name in names.splitlines() if name.endswith(f"-{str(task_id)[:8]}.yaml")), None)
    if path is None:
        raise GitProblem("the automation was deleted in this commit: choose an earlier one")
    data = yaml.safe_load(git(repo, "show", f"{found['sha']}:{path}"))
    if not isinstance(data, dict) or data.get("id") != task_id:
        raise GitProblem("the file of this commit is not this automation")
    return data


def edit_data(data: dict[str, Any]) -> dict[str, Any]:
    """A version as the body of the automation's edit (automations.update_automation)."""
    return {"name": data.get("title") or "", "skill_text": data.get("skill_text") or "",
            "parameters": data.get("parameters") or [], "schedule_type": data.get("schedule_type") or "manual",
            "schedule": data.get("schedule") or {}, "allowed_tools": data.get("allowed_tools") or [],
            "delivery": data.get("delivery") or "push", "webhooks": data.get("webhooks") or [],
            "inbound_trigger": bool(data.get("inbound_trigger"))}


def push(settings: Any) -> str:
    """Sends the commits to the owner's remote (the branch `main`); GitProblem without a remote or when refused."""
    remote = str(options(settings).get("remote") or "").strip()
    if not remote:
        raise GitProblem("no remote set (integrations.automation_git.remote)")
    with _LOCK:
        repo = ensure_repo(settings)
        return git(repo, "push", "--porcelain", remote, "HEAD:refs/heads/main").strip()[-300:]


__all__ = ["GitProblem", "author_of", "document", "edit_data", "enabled", "ensure_repo", "file_of", "history",
           "keep_version", "push", "record", "record_quietly", "repo_dir", "version"]
