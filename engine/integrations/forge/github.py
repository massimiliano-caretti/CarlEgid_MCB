"""
GitHub through the `gh` CLI (its own sign-in: CarlEgid never sees or stores the token).

Endpoints use gh's {owner}/{repo} placeholders, filled by gh from the repository the command runs in.
"""

from __future__ import annotations

import json
import re

from engine.integrations.forge.base import (CANCELLED, FAIL, PASS, PENDING, SKIPPED, Check, ForgeClient, ForgeError, Issue,
                                            PullRequest, ReviewThread, parse_json)

ISSUE_FIELDS = "number,title,body,state,url,author,labels,comments"
PR_FIELDS = "number,url,title,state,isDraft,headRefName,baseRefName,headRefOid"
CHECK_FIELDS = "name,state,bucket,link,workflow,description"
RUN_LINK = re.compile(r"/actions/runs/(\d+)(?:/jobs?/(\d+))?")
BUCKETS = {"pass": PASS, "fail": FAIL, "pending": PENDING, "skipping": SKIPPED, "cancel": CANCELLED}
STATES = {"SUCCESS": PASS, "NEUTRAL": PASS, "FAILURE": FAIL, "ERROR": FAIL, "TIMED_OUT": FAIL, "ACTION_REQUIRED": FAIL,
          "STARTUP_FAILURE": FAIL, "CANCELLED": CANCELLED, "SKIPPED": SKIPPED, "STALE": SKIPPED, "PENDING": PENDING,
          "QUEUED": PENDING, "IN_PROGRESS": PENDING, "WAITING": PENDING, "REQUESTED": PENDING, "EXPECTED": PENDING}
THREADS_QUERY = (
    "query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){pullRequest(number:$number){"
    "reviewThreads(first:100){nodes{id isResolved isOutdated path line comments(first:30){nodes{id databaseId "
    "author{login} body url}}}} reviews(last:20){nodes{author{login} state body url}}}}}")
RESOLVE_MUTATION = "mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{id isResolved}}}"
MERGE_METHODS = {"squash": "--squash", "merge": "--merge", "rebase": "--rebase"}
RUN_FIELDS = "databaseId,status,conclusion,headSha,name,url"
RUN_FAILURES = {"failure", "timed_out", "startup_failure", "action_required"}
ISSUE_NUMBER = re.compile(r"/issues/(\d+)$")
COMMIT_ID = re.compile(r"[0-9a-fA-F]{7,64}")


def _login(value) -> str:
    return str((value or {}).get("login") or "") if isinstance(value, dict) else str(value or "")


def parse_issue(data: dict) -> Issue:
    linked = []
    for pr in data.get("closedByPullRequestsReferences") or []:
        linked.append({"number": pr.get("number"), "url": pr.get("url", ""), "state": pr.get("state", ""),
                       "title": pr.get("title", "")})
    return Issue(
        number=int(data.get("number") or 0), title=str(data.get("title") or ""), body=str(data.get("body") or ""),
        state=str(data.get("state") or ""), url=str(data.get("url") or ""), author=_login(data.get("author")),
        labels=[str(label.get("name") if isinstance(label, dict) else label) for label in data.get("labels") or []],
        comments=[{"author": _login(c.get("author")), "body": str(c.get("body") or ""), "created": c.get("createdAt", "")}
                  for c in data.get("comments") or [] if isinstance(c, dict)],
        linked_prs=linked)


def parse_pr(data: dict) -> PullRequest:
    return PullRequest(number=int(data.get("number") or 0), url=str(data.get("url") or ""), title=str(data.get("title") or ""),
                       state=str(data.get("state") or ""), draft=bool(data.get("isDraft")),
                       head=str(data.get("headRefName") or ""), base=str(data.get("baseRefName") or ""),
                       head_sha=str(data.get("headRefOid") or ""))


def parse_checks(data) -> list[Check]:
    checks = []
    for item in data or []:
        if not isinstance(item, dict):
            continue
        state = BUCKETS.get(str(item.get("bucket") or "").lower()) or STATES.get(str(item.get("state") or "").upper(), PENDING)
        link = str(item.get("link") or "")
        match = RUN_LINK.search(link)
        checks.append(Check(name=str(item.get("name") or ""), state=state, workflow=str(item.get("workflow") or ""),
                            link=link, run_id=match.group(1) if match else "",
                            job_id=(match.group(2) or "") if match else "", description=str(item.get("description") or "")))
    return checks


def parse_check_runs(data) -> list[Check]:
    """The check runs of a commit (REST check-runs, filter=latest) as Checks."""
    checks = []
    runs = data.get("check_runs") if isinstance(data, dict) else None
    for item in runs or []:
        if not isinstance(item, dict):
            continue
        state = parse_run({"status": item.get("status"), "conclusion": item.get("conclusion")})["state"]
        link = str(item.get("html_url") or item.get("details_url") or "")
        match = RUN_LINK.search(link)
        checks.append(Check(name=str(item.get("name") or ""), state=state, link=link,
                            run_id=match.group(1) if match else "", job_id=(match.group(2) or "") if match else ""))
    return checks


def parse_threads(data: dict) -> tuple[list[ReviewThread], list[dict]]:
    pull = (((data or {}).get("data") or {}).get("repository") or {}).get("pullRequest") or {}
    threads = []
    for node in (pull.get("reviewThreads") or {}).get("nodes") or []:
        comments = [{"id": c.get("databaseId") or c.get("id"), "node_id": c.get("id", ""), "author": _login(c.get("author")),
                     "body": str(c.get("body") or ""), "url": c.get("url", "")}
                    for c in (node.get("comments") or {}).get("nodes") or []]
        threads.append(ReviewThread(id=str(node.get("id") or ""), path=str(node.get("path") or ""), line=node.get("line"),
                                    resolved=bool(node.get("isResolved")), outdated=bool(node.get("isOutdated")),
                                    comments=comments))
    reviews = [{"author": _login(r.get("author")), "state": r.get("state", ""), "body": str(r.get("body") or ""),
                "url": r.get("url", "")}
               for r in (pull.get("reviews") or {}).get("nodes") or [] if (r.get("body") or "").strip()
               or r.get("state") == "CHANGES_REQUESTED"]
    return threads, reviews


def parse_comment(data: dict) -> dict:
    """An issue / PR comment of the REST API (PR comments are issue comments too: their link names /pull/)."""
    match = ISSUE_NUMBER.search(str(data.get("issue_url") or ""))
    url = str(data.get("html_url") or "")
    return {"id": str(data.get("id") or ""), "number": int(match.group(1)) if match else 0, "is_pr": "/pull/" in url,
            "author": _login(data.get("user")), "body": str(data.get("body") or ""), "url": url,
            "created": str(data.get("created_at") or "")}


def parse_run(data: dict) -> dict:
    status, conclusion = str(data.get("status") or "").lower(), str(data.get("conclusion") or "").lower()
    if status != "completed":
        state = PENDING
    else:
        state = FAIL if conclusion in RUN_FAILURES else PASS if conclusion in ("success", "neutral") else \
            CANCELLED if conclusion == "cancelled" else SKIPPED
    return {"id": str(data.get("databaseId") or ""), "state": state, "sha": str(data.get("headSha") or ""),
            "name": str(data.get("name") or ""), "url": str(data.get("url") or "")}


class GitHubClient(ForgeClient):
    kind = "github"
    cli_name = "gh"
    closing_keyword = "Fixes"
    pr_word = "PR"

    async def issue(self, number: int) -> Issue:
        try:
            data = await self.run_json("issue", "view", str(number), "--json", f"{ISSUE_FIELDS},closedByPullRequestsReferences")
        except ForgeError as exc:
            if "closedByPullRequestsReferences" not in str(exc) and "Unknown JSON field" not in str(exc):
                raise
            data = await self.run_json("issue", "view", str(number), "--json", ISSUE_FIELDS)    # older gh
        return parse_issue(data)

    async def pr_view(self, number: int | str) -> PullRequest:
        return parse_pr(await self.run_json("pr", "view", str(number), "--json", PR_FIELDS))

    async def pr_diff(self, number: int) -> str:
        return await self.run("pr", "diff", str(int(number)), "--color", "never")

    async def pr_for_branch(self, branch: str) -> PullRequest | None:
        try:
            pr = await self.pr_view(branch)
        except ForgeError as exc:
            if re.search(r"no (open )?pull requests? found|could not find", str(exc), re.IGNORECASE):
                return None
            raise
        # `gh pr view <branch>` falls back to the latest MERGED/CLOSED pull request of the branch: only an open one
        # is "the PR of this branch" (a new push needs a new PR, not an edit of a merged one)
        return pr if pr.number and pr.state.upper() == "OPEN" else None

    async def pr_create(self, title: str, body: str, base: str, head: str, draft: bool) -> PullRequest:
        args = ["pr", "create", "--title", title, "--body-file", "-", "--base", base, "--head", head]
        if draft:
            args.append("--draft")
        out = await self.run(*args, stdin=body)
        url = next((line.strip() for line in out.splitlines() if line.strip().startswith("http")), "")
        try:
            return await self.pr_view(url or head)
        except ForgeError:
            match = re.search(r"/pull/(\d+)", url)
            return PullRequest(number=int(match.group(1)) if match else 0, url=url, title=title, draft=draft, head=head, base=base)

    async def pr_edit(self, number: int, title: str | None, body: str | None) -> None:
        args = ["pr", "edit", str(number)]
        if title:
            args += ["--title", title]
        if body is not None:
            args += ["--body-file", "-"]
        await self.run(*args, stdin=body)

    async def pr_comment(self, number: int, body: str) -> str:
        out = await self.run("pr", "comment", str(number), "--body-file", "-", stdin=body)
        return out.strip()

    async def checks(self, number: int) -> list[Check]:
        # exit code 8 = checks pending, 1 = some failed: the JSON is printed anyway
        out = await self.run("pr", "checks", str(number), "--json", CHECK_FIELDS, ok_codes=(0, 1, 8))
        data = parse_json(out)
        if data is None:
            if re.search(r"no checks", out, re.IGNORECASE):
                return []
            raise ForgeError(f"`gh pr checks` returned no JSON: {out.strip()[:300]}")
        return parse_checks(data)

    async def failed_log(self, check: Check) -> str:
        if not check.run_id:
            return ""
        args = ["run", "view", check.run_id, "--log-failed"]
        if check.job_id:
            args += ["--job", check.job_id]
        return await self.run(*args, timeout_s=180)

    async def review_threads(self, number: int) -> tuple[list[ReviewThread], list[dict]]:
        data = await self.run_json("api", "graphql", "-F", "owner={owner}", "-F", "name={repo}", "-F", f"number={int(number)}",
                                   "-f", f"query={THREADS_QUERY}")
        if isinstance(data, dict) and data.get("errors"):
            raise ForgeError(f"GitHub review threads not readable: {str(data['errors'])[:300]}")
        return parse_threads(data)

    async def reply_thread(self, number: int, thread: ReviewThread, body: str) -> None:
        first = next((c for c in thread.comments if str(c.get("id") or "").isdigit()), None)
        if first is None:
            raise ForgeError("this review thread has no comment to reply to")
        await self.run("api", "-X", "POST", f"repos/{{owner}}/{{repo}}/pulls/{int(number)}/comments/{first['id']}/replies",
                       "-F", "body=@-", stdin=body)

    async def resolve_thread(self, number: int, thread: ReviewThread) -> None:
        data = await self.run_json("api", "graphql", "-f", f"id={thread.id}", "-f", f"query={RESOLVE_MUTATION}")
        if isinstance(data, dict) and data.get("errors"):
            raise ForgeError(f"thread not resolved: {str(data['errors'])[:300]}")

    async def merge(self, number: int, method: str, head_sha: str = "") -> str:
        flag = MERGE_METHODS.get(method, "--squash")
        pinned = ("--match-head-commit", head_sha) if head_sha else ()
        return (await self.run("pr", "merge", str(number), flag, *pinned)).strip()

    async def force_pushed(self, number: int) -> bool | None:
        """A head_ref_force_pushed event in the PR's timeline (one page of 100 events: more = cannot tell)."""
        data = await self.run_json("api", f"repos/{{owner}}/{{repo}}/issues/{int(number)}/timeline?per_page=100")
        if not isinstance(data, list):
            return None
        if any(isinstance(event, dict) and event.get("event") == "head_ref_force_pushed" for event in data):
            return True
        return False if len(data) < 100 else None

    async def pr_list_open(self, limit: int) -> list[PullRequest]:
        data = await self.run_json("pr", "list", "--state", "open", "--limit", str(max(1, int(limit))), "--json", PR_FIELDS)
        return [parse_pr(item) for item in data or [] if isinstance(item, dict)]

    async def pr_review(self, number: int, body: str, comments: list[dict], commit_sha: str) -> str:
        """One review of kind COMMENT (never approves or requests changes); the JSON goes through stdin."""
        payload = {"body": body, "event": "COMMENT",
                   "comments": [{"path": c["path"], "line": int(c["line"]), "side": "RIGHT", "body": c["body"]}
                                for c in comments]}
        if commit_sha:
            payload["commit_id"] = commit_sha
        data = await self.run_json("api", "-X", "POST", f"repos/{{owner}}/{{repo}}/pulls/{int(number)}/reviews",
                                   "--input", "-", stdin=json.dumps(payload))
        return str((data or {}).get("html_url") or "") if isinstance(data, dict) else ""

    # Event polling (engine/integrations/forge/events.py)
    async def current_login(self) -> str:
        return _login(await self.run_json("api", "user"))

    async def comments_since(self, since: str, limit: int) -> list[dict]:
        query = f"per_page={max(1, min(100, int(limit)))}&sort=created&direction=asc" + (f"&since={since}" if since else "")
        data = await self.run_json("api", f"repos/{{owner}}/{{repo}}/issues/comments?{query}")
        return [parse_comment(item) for item in data or [] if isinstance(item, dict)]

    async def review_requested(self, limit: int) -> list[PullRequest]:
        data = await self.run_json("pr", "list", "--state", "open", "--search", "review-requested:@me", "--limit",
                                   str(max(1, int(limit))), "--json", PR_FIELDS)
        return [parse_pr(item) for item in data or [] if isinstance(item, dict)]

    async def branch_runs(self, branch: str, limit: int) -> list[dict]:
        data = await self.run_json("run", "list", "--branch", branch, "--limit", str(max(1, int(limit))), "--json", RUN_FIELDS)
        return [parse_run(item) for item in data or [] if isinstance(item, dict)]

    async def issues_labeled(self, label: str, limit: int) -> list[Issue]:
        data = await self.run_json("issue", "list", "--state", "open", "--label", label, "--limit", str(max(1, int(limit))),
                                   "--json", "number,title,body,state,url,author,labels")
        return [parse_issue(item) for item in data or [] if isinstance(item, dict)]

    async def issue_comment(self, number: int, body: str) -> str:
        return (await self.run("issue", "comment", str(int(number)), "--body-file", "-", stdin=body)).strip()

    # PC-8.15
    async def commit_checks(self, sha: str) -> list[Check]:
        if not COMMIT_ID.fullmatch(sha or ""):
            raise ForgeError(f"not a commit id: {str(sha)[:60]!r}")
        return parse_check_runs(await self.run_json(
            "api", f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs?filter=latest&per_page=100"))

    async def pr_ready(self, number: int) -> None:
        await self.run("pr", "ready", str(int(number)))
