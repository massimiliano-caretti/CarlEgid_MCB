"""
GitLab through the `glab` CLI (its own sign-in), via `glab api` and the :id placeholder of the current project.

Bodies (MR descriptions, notes) are written to a private temporary file passed as @file, never on the command line.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from urllib.parse import quote

from engine.integrations.forge.base import (CANCELLED, FAIL, PASS, PENDING, SKIPPED, Check, ForgeClient, ForgeError, Issue,
                                            PullRequest, ReviewThread)

JOB_STATES = {"success": PASS, "failed": FAIL, "canceled": CANCELLED, "cancelled": CANCELLED, "skipped": SKIPPED,
              "manual": SKIPPED, "created": PENDING, "pending": PENDING, "running": PENDING, "preparing": PENDING,
              "waiting_for_resource": PENDING, "scheduled": PENDING}
COMMIT_ID = re.compile(r"[0-9a-fA-F]{7,64}")
DRAFT_PREFIX = re.compile(r"^\s*(?:\[draft\]|\(draft\)|draft:|draft\s-|wip:)\s*", re.IGNORECASE)


@contextmanager
def body_file(text: str):
    handle, path = tempfile.mkstemp(prefix="carlegid-forge-", suffix=".md")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        yield path
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _user(value) -> str:
    return str((value or {}).get("username") or "") if isinstance(value, dict) else str(value or "")


def parse_mr(data: dict) -> PullRequest:
    return PullRequest(number=int(data.get("iid") or 0), url=str(data.get("web_url") or ""), title=str(data.get("title") or ""),
                       state=str(data.get("state") or ""), draft=bool(data.get("draft") or data.get("work_in_progress")),
                       head=str(data.get("source_branch") or ""), base=str(data.get("target_branch") or ""),
                       head_sha=str(data.get("sha") or ""))


def parse_jobs(data) -> list[Check]:
    checks = []
    for job in data or []:
        if isinstance(job, dict):
            checks.append(Check(name=str(job.get("name") or ""), state=JOB_STATES.get(str(job.get("status") or ""), PENDING),
                                workflow=str(job.get("stage") or ""), link=str(job.get("web_url") or ""),
                                job_id=str(job.get("id") or ""), description=str(job.get("failure_reason") or "")))
    return checks


def parse_discussions(data) -> list[ReviewThread]:
    threads = []
    for discussion in data or []:
        notes = [n for n in discussion.get("notes") or [] if isinstance(n, dict) and not n.get("system")]
        if not notes or not any(n.get("resolvable") for n in notes):
            continue
        position = notes[0].get("position") or {}
        threads.append(ReviewThread(
            id=str(discussion.get("id") or ""), path=str(position.get("new_path") or position.get("old_path") or ""),
            line=position.get("new_line") or position.get("old_line"), resolved=all(n.get("resolved") for n in notes
                                                                                  if n.get("resolvable")),
            comments=[{"id": n.get("id"), "author": _user(n.get("author")), "body": str(n.get("body") or ""), "url": ""}
                      for n in notes]))
    return threads


def parse_note_event(data: dict) -> dict | None:
    """A "commented on" project event: its note on a merge request or an issue (None for other notes)."""
    note = data.get("note") if isinstance(data.get("note"), dict) else {}
    kind = str(note.get("noteable_type") or "")
    if kind not in ("MergeRequest", "Issue") or note.get("system"):
        return None
    return {"id": str(note.get("id") or data.get("id") or ""), "number": int(note.get("noteable_iid") or data.get("target_iid") or 0),
            "is_pr": kind == "MergeRequest", "author": _user(data.get("author") or note.get("author")),
            "body": str(note.get("body") or ""), "url": "", "created": str(note.get("created_at") or data.get("created_at") or "")}


def _day_before(since: str) -> str:
    """GitLab's events take a date, exclusive: the day before the cursor (the poller drops what it saw)."""
    try:
        moment = datetime.fromisoformat(since.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return (moment - timedelta(days=1)).date().isoformat()


class GitLabClient(ForgeClient):
    kind = "gitlab"
    cli_name = "glab"
    closing_keyword = "Closes"
    pr_word = "MR"

    async def api(self, path: str, *fields: str, method: str = "GET", file_fields: tuple[str, ...] = ()):
        """fields are sent as raw strings (-f); file_fields ("key=@path" of our private body files) with -F."""
        args = ["api", path] if method == "GET" else ["api", "-X", method, path]
        for field in fields:
            args += ["-f", field]               # never -F: a value starting with "@" would read that local file
        for field in file_fields:
            args += ["-F", field]
        return await self.run_json(*args)

    async def issue(self, number: int) -> Issue:
        data = await self.api(f"projects/:id/issues/{int(number)}")
        try:
            notes = await self.api(f"projects/:id/issues/{int(number)}/notes?sort=asc&per_page=50")
        except ForgeError:
            notes = []
        try:
            related = await self.api(f"projects/:id/issues/{int(number)}/related_merge_requests")
        except ForgeError:
            related = []
        return Issue(number=int(data.get("iid") or number), title=str(data.get("title") or ""),
                     body=str(data.get("description") or ""), state=str(data.get("state") or ""),
                     url=str(data.get("web_url") or ""), author=_user(data.get("author")),
                     labels=[str(label) for label in data.get("labels") or []],
                     comments=[{"author": _user(n.get("author")), "body": str(n.get("body") or ""), "created": n.get("created_at", "")}
                               for n in notes or [] if isinstance(n, dict) and not n.get("system")],
                     linked_prs=[{"number": m.get("iid"), "url": m.get("web_url", ""), "state": m.get("state", ""),
                                  "title": m.get("title", "")} for m in related or [] if isinstance(m, dict)])

    async def pr_view(self, number: int) -> PullRequest:
        return parse_mr(await self.api(f"projects/:id/merge_requests/{int(number)}"))

    async def pr_diff(self, number: int) -> str:
        return await self.run("mr", "diff", str(int(number)), "--color", "never")

    async def pr_for_branch(self, branch: str) -> PullRequest | None:
        data = await self.api(f"projects/:id/merge_requests?state=opened&source_branch={quote(branch, safe='')}")
        return parse_mr(data[0]) if isinstance(data, list) and data else None

    async def pr_create(self, title: str, body: str, base: str, head: str, draft: bool) -> PullRequest:
        title = f"Draft: {title}" if draft and not title.lower().startswith("draft:") else title
        with body_file(body) as path:
            data = await self.api("projects/:id/merge_requests", f"source_branch={head}", f"target_branch={base}",
                                  f"title={title}", file_fields=(f"description=@{path}",), method="POST")
        return parse_mr(data)

    async def pr_edit(self, number: int, title: str | None, body: str | None) -> None:
        fields = [f"title={title}"] if title else []
        with body_file(body or "") as path:
            files = (f"description=@{path}",) if body is not None else ()
            await self.api(f"projects/:id/merge_requests/{int(number)}", *fields, file_fields=files, method="PUT")

    async def pr_comment(self, number: int, body: str) -> str:
        with body_file(body) as path:
            data = await self.api(f"projects/:id/merge_requests/{int(number)}/notes", file_fields=(f"body=@{path}",),
                                  method="POST")
        return str((data or {}).get("id") or "")

    async def checks(self, number: int) -> list[Check]:
        pipelines = await self.api(f"projects/:id/merge_requests/{int(number)}/pipelines")
        if not pipelines:
            return []
        latest = pipelines[0]
        jobs = await self.api(f"projects/:id/pipelines/{latest.get('id')}/jobs?per_page=100")
        checks = parse_jobs(jobs)
        for check in checks:
            check.run_id = str(latest.get("id") or "")
        return checks

    async def failed_log(self, check: Check) -> str:
        if not check.job_id:
            return ""
        return await self.run("api", f"projects/:id/jobs/{check.job_id}/trace", timeout_s=180)

    async def review_threads(self, number: int) -> tuple[list[ReviewThread], list[dict]]:
        data = await self.api(f"projects/:id/merge_requests/{int(number)}/discussions?per_page=100")
        return parse_discussions(data), []

    async def reply_thread(self, number: int, thread: ReviewThread, body: str) -> None:
        with body_file(body) as path:
            await self.api(f"projects/:id/merge_requests/{int(number)}/discussions/{thread.id}/notes",
                           file_fields=(f"body=@{path}",), method="POST")

    async def resolve_thread(self, number: int, thread: ReviewThread) -> None:
        await self.api(f"projects/:id/merge_requests/{int(number)}/discussions/{thread.id}", "resolved=true", method="PUT")

    async def merge(self, number: int, method: str, head_sha: str = "") -> str:
        fields = (["squash=true"] if method == "squash" else []) + ([f"sha={head_sha}"] if head_sha else [])
        data = await self.api(f"projects/:id/merge_requests/{int(number)}/merge", *fields, method="PUT")
        return str((data or {}).get("web_url") or "merged")

    async def pr_list_open(self, limit: int) -> list[PullRequest]:
        data = await self.api(f"projects/:id/merge_requests?state=opened&per_page={max(1, min(100, int(limit)))}")
        return [parse_mr(item) for item in data or [] if isinstance(item, dict)]

    async def pr_review(self, number: int, body: str, comments: list[dict], commit_sha: str) -> str:
        """One discussion per line comment (positioned on the MR's diff refs), then the summary as a note."""
        merge_request = await self.api(f"projects/:id/merge_requests/{int(number)}")
        refs = (merge_request or {}).get("diff_refs") or {}
        for comment in comments:
            payload = {"body": comment["body"], "position": {
                "position_type": "text", "base_sha": refs.get("base_sha", ""), "start_sha": refs.get("start_sha", ""),
                "head_sha": refs.get("head_sha") or commit_sha, "new_path": comment["path"],
                "old_path": comment.get("old_path") or comment["path"], "new_line": int(comment["line"])}}
            if comment.get("old_line") is not None:         # an unchanged line needs both sides (review 2026-10-29)
                payload["position"]["old_line"] = int(comment["old_line"])
            with body_file(json.dumps(payload)) as path:
                await self.run_json("api", "-X", "POST", f"projects/:id/merge_requests/{int(number)}/discussions",
                                    "-H", "Content-Type: application/json", "--input", path)
            comment["posted"] = True                         # read by the watcher when a later one fails
        if body.strip():
            await self.pr_comment(number, body)
        return str((merge_request or {}).get("web_url") or "")

    # Event polling (engine/integrations/forge/events.py)
    async def current_login(self) -> str:
        return _user(await self.api("user"))

    async def comments_since(self, since: str, limit: int) -> list[dict]:
        after = _day_before(since) if since else ""
        query = f"action=commented&sort=asc&per_page={max(1, min(100, int(limit)))}" + (f"&after={after}" if after else "")
        data = await self.api(f"projects/:id/events?{query}")
        return [found for item in data or [] if isinstance(item, dict) and (found := parse_note_event(item))]

    async def review_requested(self, limit: int) -> list[PullRequest]:
        login = await self.current_login()
        data = await self.api(f"projects/:id/merge_requests?state=opened&reviewer_username={quote(login, safe='')}"
                              f"&per_page={max(1, min(100, int(limit)))}")
        return [parse_mr(item) for item in data or [] if isinstance(item, dict)]

    async def branch_runs(self, branch: str, limit: int) -> list[dict]:
        data = await self.api(f"projects/:id/pipelines?ref={quote(branch, safe='')}&per_page={max(1, min(100, int(limit)))}")
        return [{"id": str(item.get("id") or ""), "state": JOB_STATES.get(str(item.get("status") or ""), PENDING),
                 "sha": str(item.get("sha") or ""), "name": f"pipeline {item.get('id')}", "url": str(item.get("web_url") or "")}
                for item in data or [] if isinstance(item, dict)]

    async def issues_labeled(self, label: str, limit: int) -> list[Issue]:
        data = await self.api(f"projects/:id/issues?state=opened&labels={quote(label, safe='')}"
                              f"&per_page={max(1, min(100, int(limit)))}")
        return [Issue(number=int(item.get("iid") or 0), title=str(item.get("title") or ""),
                      body=str(item.get("description") or ""), state=str(item.get("state") or ""),
                      url=str(item.get("web_url") or ""), author=_user(item.get("author")),
                      labels=[str(name) for name in item.get("labels") or []])
                for item in data or [] if isinstance(item, dict)]

    async def issue_comment(self, number: int, body: str) -> str:
        with body_file(body) as path:
            data = await self.api(f"projects/:id/issues/{int(number)}/notes", file_fields=(f"body=@{path}",), method="POST")
        return str((data or {}).get("id") or "")

    # PC-8.15
    async def commit_checks(self, sha: str) -> list[Check]:
        """The jobs of the latest pipeline of one commit ([] when it has none)."""
        if not COMMIT_ID.fullmatch(sha or ""):
            raise ForgeError(f"not a commit id: {str(sha)[:60]!r}")
        pipelines = await self.api(f"projects/:id/pipelines?sha={sha}&per_page=1")
        if not isinstance(pipelines, list) or not pipelines:
            return []
        latest = pipelines[0]
        checks = parse_jobs(await self.api(f"projects/:id/pipelines/{latest.get('id')}/jobs?per_page=100"))
        for check in checks:
            check.run_id = str(latest.get("id") or "")
        return checks

    async def pr_ready(self, number: int) -> None:
        """An MR is a draft by its title ("Draft:", "[Draft]", "WIP:"): the prefix goes."""
        mr = await self.pr_view(number)
        title = DRAFT_PREFIX.sub("", mr.title)
        if title != mr.title and title.strip():
            await self.api(f"projects/:id/merge_requests/{int(number)}", f"title={title}", method="PUT")
