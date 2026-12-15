"""
Forge watcher: a local review of each new pull / merge request of the owner's own repositories (off by default).

Only while CarlEgid runs, nothing on the forge side (no webhook, no bot account, no server):

  enabled     integrations.forge_watch.enabled (default false) AND a repository the owner added to the watch list
              (Settings > Integrations > Pull request reviews). Off = the scheduler job returns at once: no forge call,
              no review, no model.
  discovery   every interval_s the open PRs / MRs of each watched repository are listed through its forge CLI
              (gh / glab, engine/integrations/forge). A PR is queued when its head commit was never handled: a new PR
              or a new push to a watched one. Draft PRs only with review_drafts.
  handled     data/forge_watch.json keeps, per repository and PR, the head commit already queued / reviewed: nothing
              is reviewed twice, also across restarts. A failed review is tried again at most MAX_ATTEMPTS times.
  review      one queued PR at a time, only while CarlEgid is idle (no chat turn for residency.idle_seconds), through
              the review panel (engine/coding/strategies/review_panel.py: several reviewers, verified findings) which holds a
              model-queue ticket like a turn. The PR's diff reaches the reviewers fenced as untrusted data and its
              title stays out of the request (review_panel.fenced_inputs); run_tests is never offered for a PR.
  draft       the result is a DRAFT kept here (findings at min_severity or above, default high), announced with a
              notification and shown in the interface. Nothing is written on the forge.
  merge       with integrations.forge_watch.auto_merge (off by default) a reviewed PR that the repository's
              .carlegid/approvals.yml allows is merged by policy (engine/coding/approvals); the decision is on the draft
  posting     only after the owner's explicit click and confirmation (POST .../drafts/{id}/post with confirm=true):
              one review with line comments (ForgeClient.pr_review) for the findings on lines of the PR's diff, the
              others in the review's text; secrets masked. A PR that moved since the review is refused (stale lines).

Owner only: the watch list, the drafts and the posting are reserved for the owner (engine/api/routes/integrations/forge_watch.py).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ForgeAccess, ForgeReviews, SettingsView

if TYPE_CHECKING:
    from engine.integrations.forge.base import ForgeClient, PullRequest

logger = logging.getLogger(__name__)

STORE_NAME = "forge_watch.json"
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
MAX_ATTEMPTS = 2                 # reviews of the same head commit that failed before it is left alone
MAX_DRAFTS = 50                  # drafts remembered (the oldest posted / dismissed go first)
MAX_OPEN_PRS = 30                # open PRs listed per repository and poll
MIN_INTERVAL_S = 60
TICK_INTERVAL_S = 60             # the scheduler job's period; the poll itself follows interval_s
MAX_COMMENT_CHARS = 1500
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")      # old start, new start
QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"
DRAFT, POSTING, POSTED, DISMISSED = "draft", "posting", "posted", "dismissed"


class WatchError(Exception):
    """A watcher operation refused or failed (message for the interface, HTTP status)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def options(services: SettingsView) -> dict[str, Any]:
    from engine.core.settings import integration_options
    return integration_options(services.settings, "forge_watch")


def enabled(services: SettingsView) -> bool:
    return bool(options(services).get("enabled"))


def interval_s(services: SettingsView) -> float:
    try:
        return max(float(MIN_INTERVAL_S), float(options(services).get("interval_s") or 900))
    except (TypeError, ValueError):
        return 900.0


def min_severity(services: SettingsView) -> str:
    value = str(options(services).get("min_severity") or "high").strip().lower()
    return value if value in SEVERITY_RANK else "high"


def pr_key(repo: str, number: int) -> str:
    return f"{repo}#{int(number)}"


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

class WatchStore:
    """data/forge_watch.json: the watched repositories, the handled PRs (head commits), the queue and the drafts."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        for key, empty in (("repos", {}), ("handled", {}), ("queue", []), ("drafts", [])):
            if not isinstance(data.get(key), type(empty)):
                data[key] = empty
        return data

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_name(self._path.name + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self._path)

    def _change(self, change: Callable[[dict], Any]) -> Any:
        with self._lock:
            data = self._read()
            result = change(data)
            self._write(data)
            return result

    def snapshot(self) -> dict:
        with self._lock:
            return self._read()

    # Repositories
    def repos(self) -> dict[str, dict]:
        return self.snapshot()["repos"]

    def add_repo(self, path: str, user_id: str | None, forge: str, baseline: list["PullRequest"] | None = None) -> dict:
        """Watches a repository; baseline = its open PRs taken as already handled (only the new ones get a review)."""
        def change(data: dict) -> dict:
            entry = {"path": path, "user_id": user_id, "forge": forge, "added_at": utc_now_iso(), "last_poll": 0.0,
                     "last_error": ""}
            data["repos"][path] = entry
            for pr in baseline or []:
                data["handled"][pr_key(path, pr.number)] = {"head_sha": pr.head_sha, "state": DONE, "attempts": 0,
                                                            "draft_id": "", "at": utc_now_iso(), "baseline": True}
            return entry
        return self._change(change)

    def remove_repo(self, path: str) -> bool:
        """Stops watching (CarlEgid's own state only: nothing of the repository is touched); its drafts stay."""
        def change(data: dict) -> bool:
            found = data["repos"].pop(path, None) is not None
            data["queue"] = [item for item in data["queue"] if item.get("repo") != path]
            data["handled"] = {key: value for key, value in data["handled"].items() if not key.startswith(f"{path}#")}
            return found
        return self._change(change)

    def set_repo(self, path: str, **fields: Any) -> None:
        def change(data: dict) -> None:
            if path in data["repos"]:
                data["repos"][path].update(fields)
        self._change(change)

    # Handled PRs and the queue
    @staticmethod
    def _needs_review(data: dict, repo: str, pr: "PullRequest") -> bool:
        entry = data["handled"].get(pr_key(repo, pr.number))
        if entry is None or entry.get("head_sha") != pr.head_sha:
            return True
        return entry.get("state") == FAILED and int(entry.get("attempts") or 0) < MAX_ATTEMPTS

    def enqueue_new(self, repo: str, prs: list["PullRequest"]) -> list[int]:
        """Queues the PRs whose head commit was never handled; a newer push replaces the queued older one."""
        def change(data: dict) -> list[int]:
            queued = []
            for pr in prs:
                if not pr.number or not pr.head_sha or not self._needs_review(data, repo, pr):
                    continue
                key = pr_key(repo, pr.number)
                previous = data["handled"].get(key) or {}
                attempts = int(previous.get("attempts") or 0) if previous.get("head_sha") == pr.head_sha else 0
                data["handled"][key] = {"head_sha": pr.head_sha, "state": QUEUED, "attempts": attempts,
                                        "draft_id": "", "at": utc_now_iso()}
                data["queue"] = [item for item in data["queue"] if pr_key(item["repo"], item["number"]) != key]
                data["queue"].append({"repo": repo, "number": pr.number, "head_sha": pr.head_sha, "title": pr.title,
                                      "url": pr.url})
                queued.append(pr.number)
            return queued
        return self._change(change)

    def take_next(self) -> dict | None:
        """The first queued PR, marked running (None when the queue is empty)."""
        def change(data: dict) -> dict | None:
            if not data["queue"]:
                return None
            item = data["queue"].pop(0)
            entry = data["handled"].setdefault(pr_key(item["repo"], item["number"]), {"head_sha": item["head_sha"]})
            entry.update(state=RUNNING, at=utc_now_iso())
            return item
        return self._change(change)

    def finish(self, item: dict, state: str, draft_id: str = "", error: str = "") -> None:
        def change(data: dict) -> None:
            entry = data["handled"].get(pr_key(item["repo"], item["number"]))
            if entry is None or entry.get("head_sha") != item["head_sha"]:
                return                                     # removed from the watch, or a newer push already queued
            entry.update(state=state, draft_id=draft_id, at=utc_now_iso(), error=error[:300])
            if state == FAILED:
                entry["attempts"] = int(entry.get("attempts") or 0) + 1
        self._change(change)

    def recover_interrupted(self) -> None:
        """Reviews cut by a stop of the engine go back to the queue (once per start); a post cut by it can be retried."""
        def change(data: dict) -> None:
            for draft in data["drafts"]:
                if draft.get("status") == POSTING:
                    draft["status"] = DRAFT
            queued = {pr_key(item["repo"], item["number"]) for item in data["queue"]}
            for key, entry in data["handled"].items():
                if entry.get("state") == RUNNING:
                    entry["state"] = FAILED
                    entry["attempts"] = int(entry.get("attempts") or 0) + 1
                    if key not in queued and int(entry["attempts"]) < MAX_ATTEMPTS:
                        repo, _, number = key.rpartition("#")
                        if repo in data["repos"]:
                            entry["state"] = QUEUED
                            data["queue"].append({"repo": repo, "number": int(number), "head_sha": entry["head_sha"],
                                                  "title": "", "url": ""})
        self._change(change)

    # Drafts
    def add_draft(self, draft: dict) -> None:
        def change(data: dict) -> None:
            data["drafts"].insert(0, draft)
            while len(data["drafts"]) > MAX_DRAFTS:
                spare = next((d for d in reversed(data["drafts"]) if d.get("status") not in (DRAFT, POSTING)), None)
                data["drafts"].remove(spare or data["drafts"][-1])
        self._change(change)

    def drafts(self) -> list[dict]:
        return self.snapshot()["drafts"]

    def draft(self, draft_id: str) -> dict | None:
        return next((d for d in self.drafts() if d.get("id") == draft_id), None)

    def claim_draft(self, draft_id: str) -> tuple[dict | None, str]:
        """
        (the draft, its status before): a draft still to post is marked POSTING in the same locked change, so two
        clicks (two tabs, a double click) can never post the same review twice on the forge.
        """
        def change(data: dict) -> tuple[dict | None, str]:
            draft = next((d for d in data["drafts"] if d.get("id") == draft_id), None)
            if draft is None:
                return None, ""
            status = str(draft.get("status") or "")
            if status == DRAFT:
                draft["status"] = POSTING
            return dict(draft), status
        return self._change(change)

    def update_draft(self, draft_id: str, **fields: Any) -> dict | None:
        def change(data: dict) -> dict | None:
            draft = next((d for d in data["drafts"] if d.get("id") == draft_id), None)
            if draft is not None:
                draft.update(fields)
            return draft
        return self._change(change)


def watch_store(services: ForgeAccess) -> WatchStore:
    store = getattr(services, "forge_watch_store", None)
    if store is None:
        store = WatchStore(services.settings.paths.data_dir / STORE_NAME)
        try:
            services.forge_watch_store = store
        except AttributeError:                       # read-only service views (tests, isolated runs)
            pass
    return store


# --------------------------------------------------------------------------- #
# Diff lines and the review to post
# --------------------------------------------------------------------------- #

def diff_positions(diff: str) -> tuple[dict[str, dict[int, int | None]], dict[str, str]]:
    """
    Per file (path in the repository) {new-side line shown by the PR's diff: its old-side line, None when added},
    and each file's old path. GitLab needs old_line for a comment on an unchanged line (review 2026-10-29).
    """
    lines: dict[str, dict[int, int | None]] = {}
    old_paths: dict[str, str] = {}
    current, previous, old, number = "", "", 0, 0
    for text in (diff or "").splitlines():
        if text.startswith("--- "):
            path = text[4:].strip()
            previous = "" if path == "/dev/null" else (path[2:] if path.startswith("a/") else path)
            continue
        if text.startswith("+++ "):
            path = text[4:].strip()
            current = "" if path == "/dev/null" else (path[2:] if path.startswith("b/") else path)
            if current:
                old_paths[current] = previous or current
            continue
        if text.startswith("diff "):
            continue
        match = HUNK.match(text)
        if match:
            old, number = int(match.group(1)), int(match.group(2))
            continue
        if not current or not number or text.startswith("\\"):
            continue
        if text.startswith("+"):
            lines.setdefault(current, {})[number] = None
            number += 1
        elif text.startswith(" "):
            lines.setdefault(current, {})[number] = old
            number, old = number + 1, old + 1
        elif text.startswith("-"):
            old += 1
    return lines, old_paths


def commentable_lines(diff: str) -> dict[str, set[int]]:
    """Per file (path in the repository), the lines of the new side that the PR's diff shows (added or context)."""
    return {path: set(shown) for path, shown in diff_positions(diff)[0].items()}


def _mask(text: str) -> str:
    from engine.coding.verification.security.secret_scan import mask_secrets
    return mask_secrets(text or "")[0]


def comment_text(finding: dict) -> str:
    verified = " (verified)" if finding.get("verification") == "confirmed" else ""
    text = f"**{finding.get('severity', '')}** · {finding.get('category', '')}{verified}: {finding.get('message', '')}"
    return _mask(text)[:MAX_COMMENT_CHARS]


def build_review(draft: dict, chosen: list[dict], diff: str) -> tuple[str, list[dict]]:
    """(review text, line comments): findings on lines of the diff become comments, the others go in the text."""
    shown, old_paths = diff_positions(diff)
    comments, elsewhere = [], []
    for finding in chosen:
        path, line = finding.get("path") or "", finding.get("line")
        if path and isinstance(line, int) and line in shown.get(path, {}):
            comment = {"path": path, "line": line, "body": comment_text(finding), "finding": finding.get("id")}
            if shown[path][line] is not None:              # an unchanged line: its old side too (review 2026-10-29)
                comment["old_line"] = shown[path][line]
            if old_paths.get(path, path) != path:
                comment["old_path"] = old_paths[path]
            comments.append(comment)
        else:
            where = f"`{path}:{line}`" if path and line else (f"`{path}`" if path else "")
            elsewhere.append(f"- {where} {comment_text(finding)}".replace("-  ", "- "))
    head = f"CarlEgid local review of this {draft.get('pr_word') or 'PR'} ({len(chosen)} findings)."
    body = "\n".join([head, *(["", "Not on a line of the diff:", *elsewhere] if elsewhere else [])])
    return body, comments


# --------------------------------------------------------------------------- #
# The watcher
# --------------------------------------------------------------------------- #

ClientFactory = Callable[[Path], Awaitable["ForgeClient"]]
ReviewFunction = Callable[..., Awaitable[dict]]


async def default_client(services: SettingsView, repo: Path) -> "ForgeClient":
    from engine.integrations.forge.detect import client_for, forge_settings

    settings = forge_settings(services)
    return await asyncio.to_thread(client_for, repo, settings, str(settings.get("remote") or "origin"))


class ForgeWatcher:
    """The scheduler job (tick), the discovery (poll), the review of the queue and the posting of a draft."""

    def __init__(self, services: ForgeReviews, client_factory: ClientFactory | None = None,
                 review: ReviewFunction | None = None, clock: Callable[[], float] = time.time):
        self._services = services
        self._client_factory = client_factory or (lambda repo: default_client(services, repo))
        self._review = review
        self._clock = clock
        self._busy = False
        self._recovered = False

    @property
    def store(self) -> WatchStore:
        return watch_store(self._services)

    def idle(self) -> bool:
        residency = getattr(self._services, "residency", None)
        return residency is None or residency.is_idle()

    async def client(self, repo: str) -> "ForgeClient":
        from engine.integrations.forge.base import ForgeError

        try:
            return await self._client_factory(Path(repo))
        except ForgeError as exc:
            raise WatchError(str(exc), 400) from exc

    async def tick(self, wait: bool = False) -> None:
        """Called by the scheduler: off = returns at once; else polls when due and reviews one PR while idle."""
        if not enabled(self._services):
            return
        if not self._recovered:
            self._recovered = True
            self.store.recover_interrupted()
        await self.poll()
        if self._busy or not self.idle() or not self.store.snapshot()["queue"]:
            return
        self._busy = True

        async def guarded() -> None:
            try:
                await self.review_next()
            finally:
                self._busy = False

        scheduler = getattr(self._services, "scheduler", None)
        if wait or scheduler is None or not hasattr(scheduler, "_spawn"):
            await guarded()
        else:
            scheduler._spawn(guarded())

    async def poll(self, force: bool = False) -> dict[str, list[int]]:
        """Lists the open PRs of the watched repositories that are due; returns the PRs queued per repository."""
        from engine.integrations.forge.base import ForgeError

        queued: dict[str, list[int]] = {}
        if not enabled(self._services):
            return queued
        include_drafts = bool(options(self._services).get("review_drafts"))
        now = self._clock()
        for path, entry in self.store.repos().items():
            if not force and now - float(entry.get("last_poll") or 0) < interval_s(self._services):
                continue
            try:
                client = await self.client(path)
                prs = await client.pr_list_open(MAX_OPEN_PRS)
            except (WatchError, ForgeError) as exc:
                self.store.set_repo(path, last_poll=now, last_error=str(exc)[:300])
                continue
            prs = [pr for pr in prs if include_drafts or not pr.draft]
            self.store.set_repo(path, last_poll=now, last_error="")
            queued[path] = self.store.enqueue_new(path, prs)
        return queued

    async def review_next(self) -> dict | None:
        """Reviews the first queued PR (one at a time) and stores its draft; None when nothing was queued."""
        item = self.store.take_next()
        if item is None:
            return None
        repo = self.store.repos().get(item["repo"])
        if repo is None:
            return None
        services = self._services
        scheduler = getattr(services, "scheduler", None)
        running = None
        if scheduler is not None and hasattr(scheduler, "running"):
            from engine.assistant.scheduler.scheduler_service import RunningJob
            running = RunningJob(new_id(), msg("Review of pull request #{number}", number=item["number"]), "forge_review", repo.get("user_id"),
                                 detail=Path(item["repo"]).name)
            scheduler.running[running.id] = running
        try:
            review = self._review
            if review is None:
                from engine.coding.strategies.review_panel import review_panel as review
            result = await review(services, None, item["repo"], repo.get("user_id"), target_kind="pr",
                                  ref=str(item["number"]), fence_untrusted=True)
            draft = self._draft(item, repo, result)
            from engine.coding.approvals.runner import after_review       # RG-6: None while auto_merge is off
            draft["approval"] = await after_review(services, self.client, item, result, repo.get("user_id"))
            self.store.add_draft(draft)
            self.store.finish(item, DONE, draft["id"])
            self._notify(repo, draft)
            from engine.assistant.scheduler.inbox import DRAFT as INBOX_DRAFT, record
            record(services, repo.get("user_id"), msg("Pull request review ready: {repo} #{number}", repo=draft["repo_name"],
                                                      number=draft["number"]), "forge_review", INBOX_DRAFT,
                   detail=draft["summary"], link=draft["url"], payload={"draft_id": draft["id"]})
            return draft
        except Exception as exc:                          # a failed review never stops the watcher
            logger.warning("Forge watcher: review of %s #%s failed: %s", item["repo"], item["number"], exc)
            self.store.finish(item, FAILED, error=f"{type(exc).__name__}: {exc}")
            return None
        finally:
            if running is not None:
                scheduler.running.pop(running.id, None)

    def _draft(self, item: dict, repo: dict, result: dict) -> dict:
        threshold = SEVERITY_RANK[min_severity(self._services)]
        root = Path(item["repo"])
        findings, below = [], 0
        for row in result.get("findings") or []:
            if SEVERITY_RANK.get(str(row.get("severity")), 3) > threshold:
                below += 1
                continue
            path = ""
            if row.get("file"):
                try:
                    path = Path(row["file"]).resolve().relative_to(root.resolve()).as_posix()
                except ValueError:
                    path = str(row["file"])
            findings.append({"id": f"f{len(findings) + 1}", "severity": row.get("severity", ""),
                             "category": row.get("category", ""), "message": _mask(str(row.get("message") or "")),
                             "path": path, "line": row.get("line"), "reviewers": row.get("reviewers") or [],
                             "verification": row.get("verification", ""), "source": row.get("source", "")})
        target = result.get("target") or {}
        return {"id": new_id(), "repo": item["repo"], "repo_name": root.name, "forge": repo.get("forge", ""),
                "number": item["number"], "title": item.get("title") or "", "url": item.get("url") or "",
                "head_sha": item["head_sha"], "pr_word": "MR" if repo.get("forge") == "gitlab" else "PR",
                "created_at": utc_now_iso(), "status": DRAFT, "findings": findings, "below_threshold": below,
                "dismissed": len(result.get("dismissed") or []), "min_severity": min_severity(self._services),
                "summary": _mask(str(result.get("summary") or ""))[:1000], "model": result.get("model", ""),
                "seconds": result.get("seconds", 0), "error": str(result.get("error") or "")[:300],
                "ran": bool(result.get("ran")), "note": str(target.get("note") or "")[:300],
                "posted_at": "", "posted_url": "", "posted_comments": 0}

    def _notify(self, repo: dict, draft: dict) -> None:
        scheduler = getattr(self._services, "scheduler", None)
        tasks = getattr(scheduler, "tasks", None)
        if tasks is None:
            return
        try:
            tasks.notify(repo.get("user_id"), msg("Pull request review ready: {repo} #{number}", repo=draft["repo_name"],
                                                  number=draft["number"]),
                         msg("{count} findings to look at; nothing is posted until you click Post",
                             count=len(draft["findings"])))
        except Exception as exc:                          # a notification is a help: never breaks the review
            logger.warning("Forge watcher: notification not sent: %s", exc)

    async def post(self, draft_id: str, finding_ids: list[str] | None, confirm: bool) -> dict:
        """
        Posts a draft as one review with line comments: ONLY with confirm=True (the owner's click on the confirmation
        dialog). finding_ids: the findings chosen (None = all of the draft).
        """
        from engine.integrations.forge.base import ForgeError

        if not confirm:
            raise WatchError(msg("Posting needs your explicit confirmation"), 400)
        draft = self.store.draft(draft_id)
        if draft is None:
            raise WatchError(msg("Review not found"), 404)
        if draft.get("status") != DRAFT:
            raise WatchError(msg("This review was already posted or dismissed"), 409)
        if draft["repo"] not in self.store.repos():
            raise WatchError(msg("The repository is no longer watched"), 409)
        chosen = [f for f in draft["findings"] if finding_ids is None or f["id"] in set(finding_ids)]
        if not chosen:
            raise WatchError(msg("Choose at least one finding to post"), 400)
        draft, before = self.store.claim_draft(draft_id)         # from here on a second click is refused
        if draft is None or before != DRAFT:
            raise WatchError(msg("This review was already posted or dismissed"), 409)
        comments: list[dict] = []
        try:
            client = await self.client(draft["repo"])
            current = await client.pr_view(int(draft["number"]))
            if current.head_sha and current.head_sha != draft["head_sha"]:
                raise WatchError(msg("The pull request changed after the review: its lines may no longer match. "
                                     "The new version will get its own review."), 409)
            diff = await client.pr_diff(int(draft["number"]))
            body, comments = build_review(draft, chosen, diff)
            already = set(draft.get("partly_posted") or [])          # a retry does not post them twice (review 2026-10-29)
            comments = [comment for comment in comments if comment.get("finding") not in already]
            link = await client.pr_review(int(draft["number"]), body, comments, draft["head_sha"])
        except BaseException as exc:
            posted = [c.get("finding") for c in comments if c.get("posted")]
            self.store.update_draft(draft_id, status=DRAFT,          # not posted: the owner can try again
                                    partly_posted=sorted(set(draft.get("partly_posted") or []) | set(posted)))
            if isinstance(exc, ForgeError):
                raise WatchError(str(exc), 502) from exc
            raise
        return self.store.update_draft(draft_id, status=POSTED, posted_at=utc_now_iso(), posted_url=link,
                                       posted_comments=len(comments), posted_findings=[f["id"] for f in chosen]) or {}

    def dismiss(self, draft_id: str) -> dict:
        draft = self.store.draft(draft_id)
        if draft is None:
            raise WatchError(msg("Review not found"), 404)
        if draft.get("status") != DRAFT:
            raise WatchError(msg("This review was already posted or dismissed"), 409)
        return self.store.update_draft(draft_id, status=DISMISSED) or {}


def forge_watcher(services: ForgeReviews) -> ForgeWatcher:
    watcher = getattr(services, "forge_watcher", None)
    if watcher is None:
        watcher = ForgeWatcher(services)
        try:
            services.forge_watcher = watcher
        except AttributeError:
            pass
    return watcher
