"""
Forge events by POLLING (no webhook, no bot account, nothing listening): what happened on a repository since the last
look, through its forge CLI (gh / glab, engine/integrations/forge). Read by the "forge" event trigger
(engine/assistant/scheduler/trigger_kinds.py) and by the @carlegid bot (engine/integrations/forge/bot.py).

  pr_opened         a new open pull / merge request
  pr_updated        a new push to an open one (its head commit changed)
  review_requested  an open one now asks the signed-in account for a review
  mention           an issue / PR comment that mentions the handle ("@carlegid <task>"); the task is the text after it
  ci_failed         a failed CI run on a branch
  issue_labeled     an open issue that carries a label

Dedup and cursor: the caller keeps the returned state (per trigger, per repository) and gives it back: open PRs with
their head commit, the review requests, the seen comment ids with the time cursor of the comment query, the seen CI
runs and issues. The FIRST poll takes a baseline and reports nothing, so each event fires once, never the past.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.integrations.forge.base import ForgeClient

EVENT_KINDS = ("pr_opened", "pr_updated", "review_requested", "mention", "ci_failed", "issue_labeled")
DEFAULT_HANDLE = "@carlegid"
MAX_LISTED = 30                  # PRs, runs and issues listed per poll
MAX_COMMENTS = 100               # comments read per poll
MAX_SEEN = 500                   # comment / run / issue ids remembered
MAX_TASK_CHARS = 2000
FENCE = re.compile(r"(?ms)^\s*(```|~~~).*?^\s*\1")
HANDLE_SHAPE = re.compile(r"^@[A-Za-z0-9][A-Za-z0-9_.-]{0,38}$")


@dataclass
class ForgeEvent:
    key: str                     # unique per repository (the dedup key)
    kind: str
    number: int = 0
    title: str = ""
    url: str = ""
    author: str = ""
    body: str = ""
    branch: str = ""
    is_pr: bool = True
    task: str = ""               # mention: the text after the handle
    sha: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Mentions
# --------------------------------------------------------------------------- #

def clean_handle(handle: str | None) -> str:
    """"@name" (a missing "@" is added); the default for an empty or malformed one."""
    text = str(handle or "").strip()
    text = text if text.startswith("@") else f"@{text}" if text else ""
    return text if HANDLE_SHAPE.match(text) else DEFAULT_HANDLE


def parse_mention(body: str, handle: str = DEFAULT_HANDLE) -> str | None:
    """
    The task of "@carlegid <task>" in a comment (None without the mention). Quoted lines ("> ...") and fenced code are
    not read: a quoted or pasted older mention never fires again. The handle must stand alone (not "@carlegidx", not
    an e-mail address); an empty task is "" (a bare mention).
    """
    handle = clean_handle(handle)
    text = FENCE.sub("", str(body or ""))
    lines = [line for line in text.splitlines() if not line.lstrip().startswith(">")]
    pattern = re.compile(rf"(?<![\w@.]){re.escape(handle)}(?![\w-])", re.IGNORECASE)
    for index, line in enumerate(lines):
        match = pattern.search(line)
        if match is None:
            continue
        rest = [line[match.end():].strip(), *lines[index + 1:]]
        return "\n".join(rest).strip(" \t:,")[:MAX_TASK_CHARS].strip()
    return None


# --------------------------------------------------------------------------- #
# Polling
# --------------------------------------------------------------------------- #

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _moment(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _bounded(items: list[str]) -> list[str]:
    return items[-MAX_SEEN:]


async def _pull_requests(client: "ForgeClient", kinds: set[str], state: dict, events: list[ForgeEvent]) -> None:
    known = state.get("prs")
    current = {str(pr.number): pr for pr in await client.pr_list_open(MAX_LISTED) if pr.number}
    state["prs"] = {number: pr.head_sha for number, pr in current.items()}
    if known is None:
        return                                            # first poll: baseline only
    for number, pr in current.items():
        if number not in known and "pr_opened" in kinds:
            events.append(ForgeEvent(f"pr:{number}:{pr.head_sha}", "pr_opened", pr.number, pr.title, pr.url,
                                     branch=pr.head, sha=pr.head_sha))
        elif number in known and known[number] != pr.head_sha and "pr_updated" in kinds:
            events.append(ForgeEvent(f"push:{number}:{pr.head_sha}", "pr_updated", pr.number, pr.title, pr.url,
                                     branch=pr.head, sha=pr.head_sha))


async def _review_requests(client: "ForgeClient", state: dict, events: list[ForgeEvent]) -> None:
    known = state.get("review")
    current = {str(pr.number): pr for pr in await client.review_requested(MAX_LISTED) if pr.number}
    state["review"] = sorted(current)
    if known is None:
        return
    for number, pr in current.items():
        if number not in known:
            events.append(ForgeEvent(f"review:{number}:{pr.head_sha}", "review_requested", pr.number, pr.title, pr.url,
                                     branch=pr.head, sha=pr.head_sha))


async def _mentions(client: "ForgeClient", handle: str, state: dict, events: list[ForgeEvent]) -> None:
    cursor = state.get("since")
    if not cursor:
        state.update(since=utc_now(), seen_comments=[])   # first poll: from now on
        return
    seen = list(state.get("seen_comments") or [])
    start = _moment(cursor)
    newest = cursor
    for comment in await client.comments_since(cursor, MAX_COMMENTS):
        created = _moment(comment.get("created", ""))
        if not comment.get("id") or comment["id"] in seen or (start and created and created < start):
            continue                                      # already seen, or older than the cursor (day-wide queries)
        seen.append(comment["id"])
        if created and (_moment(newest) or created) < created:
            newest = comment["created"]
        task = parse_mention(comment.get("body", ""), handle)
        if task is None:
            continue
        events.append(ForgeEvent(f"comment:{comment['id']}", "mention", int(comment.get("number") or 0), "",
                                 comment.get("url", ""), comment.get("author", ""), comment.get("body", ""),
                                 is_pr=bool(comment.get("is_pr")), task=task))
    state.update(since=newest, seen_comments=_bounded(seen))


async def _ci_failures(client: "ForgeClient", branch: str, state: dict, events: list[ForgeEvent]) -> None:
    known = state.get("runs")
    runs = await client.branch_runs(branch, MAX_LISTED)
    finished = [run for run in runs if run.get("id") and run.get("state") not in ("pending",)]
    state["runs"] = _bounded(list(dict.fromkeys([*(known or []), *(run["id"] for run in finished)])))
    if known is None:
        return
    for run in finished:
        if run["id"] not in known and run["state"] == "fail":
            events.append(ForgeEvent(f"ci:{run['id']}", "ci_failed", title=run.get("name", ""), url=run.get("url", ""),
                                     branch=branch, is_pr=False, sha=run.get("sha", "")))


async def _labeled_issues(client: "ForgeClient", label: str, state: dict, events: list[ForgeEvent]) -> None:
    known = state.get("issues")
    issues = [issue for issue in await client.issues_labeled(label, MAX_LISTED) if issue.number]
    state["issues"] = _bounded(list(dict.fromkeys([*(known or []), *(str(issue.number) for issue in issues)])))
    if known is None:
        return
    for issue in issues:
        if str(issue.number) not in known:
            events.append(ForgeEvent(f"issue:{issue.number}:{label}", "issue_labeled", issue.number, issue.title, issue.url,
                                     issue.author, issue.body, is_pr=False))


async def poll_events(client: "ForgeClient", spec: dict, state: dict | None) -> tuple[list[ForgeEvent], dict]:
    """
    The new events of one repository: spec {"on": [kinds], "handle", "branch", "label"}; returns (events, the state to
    keep). A ForgeError of the CLI propagates: the caller keeps the old state and tries again at the next check.
    """
    kinds = {kind for kind in spec.get("on") or [] if kind in EVENT_KINDS}
    new_state = {key: value for key, value in dict(state or {}).items() if key != "error"}
    events: list[ForgeEvent] = []
    if kinds & {"pr_opened", "pr_updated"}:
        await _pull_requests(client, kinds, new_state, events)
    if "review_requested" in kinds:
        await _review_requests(client, new_state, events)
    if "mention" in kinds:
        await _mentions(client, clean_handle(spec.get("handle")), new_state, events)
    if "ci_failed" in kinds and spec.get("branch"):
        await _ci_failures(client, str(spec["branch"]), new_state, events)
    if "issue_labeled" in kinds and spec.get("label"):
        await _labeled_issues(client, str(spec["label"]), new_state, events)
    return events, new_state


def describe_event(event: ForgeEvent, pr_word: str = "PR") -> str:
    """One line for the agent (the titles and bodies are other people's text: the caller fences them)."""
    where = f"{pr_word} #{event.number}" if event.is_pr else f"issue #{event.number}"
    link = f" {event.url}" if event.url else ""
    if event.kind == "pr_opened":
        return f"- new {pr_word} #{event.number} \"{event.title}\" (branch {event.branch}){link}"
    if event.kind == "pr_updated":
        return f"- new push to {pr_word} #{event.number} \"{event.title}\" (head {event.sha[:12]}){link}"
    if event.kind == "review_requested":
        return f"- your review is requested on {pr_word} #{event.number} \"{event.title}\"{link}"
    if event.kind == "mention":
        return f"- {event.author} mentioned you on {where}{link}: {event.task or '(no text after the mention)'}"
    if event.kind == "ci_failed":
        return f"- CI failed on branch {event.branch}: {event.title} (commit {event.sha[:12]}){link}"
    return f"- new issue #{event.number} \"{event.title}\" by {event.author}{link}"
