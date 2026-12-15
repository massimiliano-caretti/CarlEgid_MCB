"""
A merge by policy after the forge watcher's review (integrations.forge_watch.auto_merge, off by default).

  when      the watcher reviewed a pull request of a watched repository (engine/integrations/forge/watcher.py) and the
            setting is on; off = this module is never asked (after_review returns None at once: no forge call)
  policy    .carlegid/approvals.yml read with git from the BASE branch as this clone knows it (refs/remotes/<remote>/
            <base>, else the local <base>), never from the pull request: a change to the file itself is refused
  facts     the pull request (head commit, base, draft, state), its diff (gh pr diff / glab), its checks on that head,
            whether the forge recorded a force-push (unknown = ask) and the watcher's review of the SAME head commit
            (its findings and their adversarial votes, RG-7)
  merge     only on "merge": the pull request is read again right before merging; a head commit, a base or a state
            that changed since the facts were read means "ask again" (the next poll reviews the new head). The merge
            is tied to the head commit (gh --match-head-commit, GitLab sha=): the forge refuses it if the branch moved
            in between. Every merge (and every failed attempt) is a row of the audit log with the rule and the head

The result is the decision's dict, kept on the review draft and shown on its card; a merge also lands in the inbox.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.coding.approvals import evaluate as rules
from engine.coding.approvals.policy import POLICY_FILE, parse
from engine.core.i18n import msg
from engine.core.service_views import ForgeReviews, SettingsView

if TYPE_CHECKING:
    from engine.integrations.forge.base import ForgeClient, PullRequest

logger = logging.getLogger(__name__)

AUDIT_TOOL = "approvals:merge"
AUDIT_AGENT = "approvals"
MAX_POLICY_REF_CHARS = 200


def enabled(services: SettingsView) -> bool:
    """integrations.forge_watch.auto_merge (false by default)."""
    from engine.core.settings import integration_options
    return integration_options(services.settings, "forge_watch").get("auto_merge") is True


def read_policy(repo: Path, base: str, remote: str = "origin") -> str | None:
    """The policy file's text on the base branch (None: no such file, or the branch is not in this clone)."""
    from engine.integrations.forge.workflow import git, ref_exists

    if not base or len(base) > MAX_POLICY_REF_CHARS:
        return None
    for ref in (f"refs/remotes/{remote}/{base}", f"refs/heads/{base}"):
        if ref_exists(repo, f"{ref}^{{commit}}"):
            code, out = git(repo, "show", f"{ref}:{POLICY_FILE}")
            return out if code == 0 else None
    return None


def review_of(result: dict) -> rules.Review:
    """The review panel's result as the evaluator reads it (the findings left after the re-check and the vote)."""
    findings = [{"severity": row.get("severity", ""), "message": str(row.get("message") or "")[:300],
                 "file": row.get("file", ""), "votes": dict(row.get("votes") or {})}
                for row in result.get("findings") or [] if isinstance(row, dict)]
    return rules.Review(bool(result.get("ran")), str(result.get("error") or ""), findings)


def _sensitive(files: list[rules.ChangedFile]) -> None:
    from engine.tools.files.files import SENSITIVE_NAME_PATTERN

    for changed in files:
        changed.sensitive = any(SENSITIVE_NAME_PATTERN.search(name.rsplit("/", 1)[-1]) for name in changed.names())


async def gather(client: "ForgeClient", number: int, review: rules.Review) -> tuple[rules.Facts, "PullRequest"]:
    """The facts of the pull request now (the head read first: the diff and checks are of that head or newer)."""
    pr = await client.pr_view(number)
    files = rules.parse_diff(await client.pr_diff(number))
    _sensitive(files)
    checks = [(check.name, check.state) for check in await client.checks(number)]
    force_pushed = await client.force_pushed(number)
    facts = rules.Facts(pr.base, pr.head_sha, files, checks, review, force_pushed, bool(pr.draft),
                        str(pr.state or "").lower() in ("open", "opened"))
    return facts, pr


def _audit(services: ForgeReviews, user_id: str | None, details: dict, outcome: str, summary: str, rule: str) -> None:
    try:
        from engine.maintenance.audit_log import AuditLog
        AuditLog(services.database).record(AUDIT_TOOL, details, outcome, summary, None, user_id, agent=AUDIT_AGENT,
                                           decided_by=f"policy rule {rule} ({POLICY_FILE})")
    except Exception as exc:                              # the merge happened: the log line says it, never undoes it
        logger.warning("Merge by policy not written to the audit log: %s", exc)


async def decide(services: ForgeReviews, client: "ForgeClient", repo: Path, number: int, reviewed_head: str,
                 result: dict) -> tuple[rules.Decision, rules.Facts | None, str]:
    """(decision, facts, merge method) for the pull request; never merges."""
    from engine.integrations.forge.detect import forge_settings

    facts, pr = await gather(client, number, review_of(result))
    if reviewed_head and facts.head_sha != reviewed_head:
        return (rules.Decision(rules.ASK, reasons=["the pull request moved since the review: it is reviewed again"],
                               head_sha=facts.head_sha), facts, "")
    settings = forge_settings(services)
    text = await asyncio.to_thread(read_policy, repo, pr.base, str(settings.get("remote") or "origin"))
    parsed = parse(text)
    decision = rules.evaluate(parsed, facts)
    method = (parsed.policy.method if parsed.policy else "") or str(settings.get("merge_method") or "squash")
    return decision, facts, method


async def merge_if_allowed(services: ForgeReviews, client: "ForgeClient", repo: Path, number: int,
                           reviewed_head: str, result: dict, user_id: str | None = None) -> rules.Decision:
    """The decision on one reviewed pull request, carried out when it is "merge" and the head did not move."""
    decision, facts, method = await decide(services, client, repo, number, reviewed_head, result)
    if decision.action != rules.MERGE or facts is None:
        return decision
    now = await client.pr_view(number)                    # no TOCTOU: the head is read again right before merging
    moved = (now.head_sha != facts.head_sha or now.base != facts.base or bool(now.draft)
             or str(now.state or "").lower() not in ("open", "opened"))
    if moved:
        return rules.Decision(rules.ASK, reasons=["the pull request changed right before the merge: asked again"],
                              head_sha=now.head_sha)
    details = {"repo": str(repo), "number": number, "rule": decision.rule, "head_sha": facts.head_sha,
               "base": facts.base, "method": method, "files": [f.path for f in facts.files[:20]]}
    try:
        output = await client.merge(number, method, head_sha=facts.head_sha)
    except Exception as exc:
        _audit(services, user_id, details, "error", f"Merge by policy of #{number} failed: {exc}"[:500], decision.rule)
        return rules.Decision(rules.ASK, decision.rule, [f"the merge was refused by the forge: {str(exc)[:300]}"],
                              facts.head_sha)
    _audit(services, user_id, details, "ok", f"Merged #{number} into {facts.base} at {facts.head_sha[:12]} by policy "
                                             f"rule '{decision.rule}' ({method}). {str(output)[-200:]}", decision.rule)
    decision.reasons.append(f"merged ({method}) at {facts.head_sha[:12]}")
    try:
        from engine.assistant.scheduler.inbox import COMPLETED, record
        record(services, user_id, msg("Merged by policy: {repo} #{number} (rule {rule})", repo=repo.name, number=number,
                                      rule=decision.rule), "forge_review", COMPLETED, detail="; ".join(decision.reasons))
    except Exception as exc:
        logger.warning("Merge by policy not announced in the inbox: %s", exc)
    return decision


ClientFor = Callable[[str], Awaitable["ForgeClient"]]


async def after_review(services: ForgeReviews, client_for: ClientFor, item: dict, result: dict,
                       user_id: str | None = None) -> dict[str, Any] | None:
    """
    The forge watcher's hook after a review: None when the setting is off; else the decision's dict ("merged": true
    when CarlEgid merged). Never raises: a failure is an "ask" with its reason.
    """
    if not enabled(services):
        return None
    try:
        client = await client_for(item["repo"])
        decision = await merge_if_allowed(services, client, Path(item["repo"]), int(item["number"]),
                                          str(item.get("head_sha") or ""), result, user_id)
        merged = decision.action == rules.MERGE
    except Exception as exc:
        logger.warning("Approval policy of %s #%s not evaluated: %s", item.get("repo"), item.get("number"), exc)
        decision, merged = rules.Decision(rules.ASK, reasons=[f"the policy could not be checked: {str(exc)[:300]}"]), False
    return {**decision.to_dict(), "merged": merged}
