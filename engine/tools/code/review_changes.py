"""
review_changes: the review and the security review of the slash commands (/review, /review-branch, /security-review)
as a tool the model calls in the middle of a turn, over the same functions, so the chat shows the same card.

  target   working (the uncommitted changes, default) | branch (the checked-out branch against its base) |
           commit:<sha> (one commit against its parent) | repo (the whole project; security only)
  kind     code      the review panel's reviewers: correctness, security, simplification
                     (engine/coding/strategies/review_panel.py), findings re-checked and ranked
           security  the security reviewer plus the security gate's scanners (secrets, SAST, dependency audit,
                     licenses) on the reviewed files; with target repo, the scanners on every file of the project
                     (engine/coding/strategies/repo_security_scan.py: deduplicated, ranked, capped)

Read-only: nothing is edited, no code runs (the reviewers are not offered run_tests) and the running turn's
model-queue ticket covers the reviewers (no second ticket). The result lists the findings for the model, highest
first, as file:line, severity, why and a suggested fix; the model fixes the real ones with the normal edit tools.
The card (kind "review") is the dialog of the slash commands drawn in the chat, its "Apply the fix" a new message.
Keyword-only (the selector offers it when the request mentions a review, security or an audit): the default prompt
does not grow. With agent.review_adversarial (off by default) each finding is first given to verifiers asked to refute
it, as many as the turn's effort says (engine/agents/review/adversarial.py); the votes and the failure scenario of the
findings kept are listed.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

logger = logging.getLogger(__name__)

WORKING, BRANCH, REPO, COMMIT_PREFIX = "working", "branch", "repo", "commit:"
PR_PREFIX = "pr:"                # a pull / merge request by number: the @carlegid bot's reviews (not advertised: the
                                 # schema stays as it was; the bot's note names it), its diff fenced as untrusted data
CODE, SECURITY = "code", "security"
KINDS = (CODE, SECURITY)
MAX_LISTED = 15
FIX_BY_CATEGORY = {
    "simplification": "replace it with the simpler equivalent named in the finding (same behaviour)",
    "security": "validate or escape the input at that line, or use the safe API for it",
}
DEFAULT_FIX = "make the smallest change that handles this case, and add a test that would have caught it"


# --------------------------------------------------------------------------- #
# Arguments
# --------------------------------------------------------------------------- #

def parse_target(raw: object) -> tuple[str, str]:
    """(review_targets kind or "repo", ref) of the target argument; ValueError for anything else."""
    from engine.coding.strategies.review_targets import BRANCH as BRANCH_KIND, COMMIT, PULL_REQUEST, WORKING_TREE

    text = str(raw or WORKING).strip()
    lowered = text.lower()
    if lowered in (WORKING, "uncommitted", "working_tree", "diff"):
        return WORKING_TREE, ""
    if lowered == BRANCH:
        return BRANCH_KIND, ""
    if lowered == REPO:
        return REPO, ""
    if lowered.startswith(COMMIT_PREFIX) and text[len(COMMIT_PREFIX):].strip():
        return COMMIT, text[len(COMMIT_PREFIX):].strip()
    if lowered.startswith(PR_PREFIX) and text[len(PR_PREFIX):].strip().lstrip("#!").isdigit():
        return PULL_REQUEST, text[len(PR_PREFIX):].strip().lstrip("#!")
    raise ValueError(f"unknown target {text!r}: use working, branch, commit:<sha> or repo")


def _relative(path: str, root: Path) -> str:
    try:
        return str(Path(path).relative_to(root)) if path else ""
    except ValueError:
        return path


# --------------------------------------------------------------------------- #
# What the model reads and what the chat shows
# --------------------------------------------------------------------------- #

def suggested_fix(row: dict) -> str:
    """The canonical fix of a security tool's finding, else a short one by category."""
    return str(row.get("remedy") or FIX_BY_CATEGORY.get(row.get("category") or "", DEFAULT_FIX))


def findings_text(result: dict, kind: str) -> str:
    """The prioritised findings for the model: one block per finding, highest severity first."""
    from engine.agents.review.adversarial import vote_summary

    root = Path(result.get("root") or ".")
    target = result.get("target") or {}
    label = target.get("label") or "changes"
    head = f"Review of the {label} ({kind}"
    head += f": {', '.join(r['name'] for r in result.get('reviewers') or [])}" if result.get("reviewers") else ""
    head += f", {result.get('seconds', 0)} s)."
    if not result.get("ran"):
        return f"{head} {result.get('summary') or result.get('error') or 'Nothing to review.'}"
    findings = result.get("findings") or []
    lines = [head, f"{len(findings)} finding(s), highest first:" if findings else "No findings to report."]
    for index, row in enumerate(findings[:MAX_LISTED], 1):
        where = _relative(row.get("file") or "", root)
        where = f"{where}:{row['line']}" if where and row.get("line") else (where or row.get("evidence") or "-")
        checked = "confirmed" if row.get("verification") == "confirmed" else "not checked"
        if votes := row.get("votes"):
            checked = f"upheld by {votes['upheld']} of {votes['verifiers']} verifiers"
        lines.append(f"{index}. [{row.get('severity')}, {checked}] {where} - {row.get('message')}")
        if row.get("failure_scenario"):
            lines.append(f"   fails when: {row['failure_scenario']}")
        lines.append(f"   fix: {suggested_fix(row)}")
    if len(findings) > MAX_LISTED:
        lines.append(f"... and {len(findings) - MAX_LISTED} more (lower severity) in the card shown to the user.")
    if counts := result.get("triage"):
        lines.append(f"Triage: {counts['found']} found, {counts['duplicates']} duplicates merged, "
                     f"{counts['capped']} beyond the cap not listed.")
    if dismissed := result.get("dismissed"):
        lines.append(f"{len(dismissed)} more were refuted by the re-check (not listed).")
    if voted := vote_summary(result.get("adversarial") or {}):
        lines.append(voted)
    if not_run := (result.get("security") or {}).get("not_run"):
        lines.append("Not run: " + "; ".join(f"{item['what']} ({item['why']})" for item in not_run[:6]))
    if result.get("error"):
        lines.append(f"Errors: {result['error']}")
    if findings and not target.get("on_disk", True):
        lines.append("The reviewed code is not the checked-out one: check it out before fixing these findings.")
    lines.append("Nothing was changed. Check each finding against the code; fix the real ones with the edit tools, "
                 "then run the tests.")
    return "\n".join(lines)


def review_card(result: dict, kind: str) -> dict:
    """File-less chat card of kind "review" (interface/js/components/review_dialog.js renderReviewCard)."""
    from engine.core.ids import new_id

    keys = ("target", "ran", "summary", "error", "model", "seconds", "findings", "dismissed", "security", "triage",
            "adversarial")
    return {"id": f"review-{new_id()}", "kind": "review", "name": "review", "review_kind": kind,
            **{key: result.get(key) for key in keys if key in result}}


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

class ReviewChangesTool(Tool):
    name = "review_changes"
    group = "code"
    read_only = True
    owner_only = True
    keyword_only = True
    description = (
        "Reviews code; returns prioritised findings (file:line, severity, why, fix), changes nothing. kind code: "
        "correctness/security/simplification reviewers; security: security reviewer + secret/SAST/dependency/"
        "license scanners."
    )
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "target": {"type": "string", "default": WORKING,
                       "description": "working (uncommitted) | branch (vs base) | commit:<sha> | repo (whole "
                                      "project, security only)"},
            "kind": {"type": "string", "enum": list(KINDS), "default": CODE, "description": "what to review"},
        },
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.strategies.review_on_demand import ReviewOnDemandError

        kind = str(arguments.get("kind") or CODE).strip().lower()
        if kind not in KINDS:
            return ToolResult.failure(f"unknown kind {kind!r}: use code or security")
        try:
            target_kind, ref = parse_target(arguments.get("target"))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        if target_kind == REPO and kind != SECURITY:
            return ToolResult.failure("target repo scans the whole project for security problems: use kind security "
                                      "(a code review needs changes: working, branch or commit:<sha>)")
        root = Path(context.project_root or context.code_root)
        try:
            if target_kind == REPO:
                from engine.coding.strategies.repo_security_scan import scan_repo
                await context.status(msg("Scanning the whole project for security problems"))
                result = await scan_repo(context.services, root)
            else:
                result = await self._review(context, root, target_kind, ref, kind)
        except ReviewOnDemandError as exc:
            return ToolResult.failure(exc.message)
        return ToolResult(findings_text(result, kind), cards=[review_card(result, kind)])

    @staticmethod
    async def _review(context: ToolContext, root: Path, target_kind: str, ref: str, kind: str) -> dict:
        from engine.coding.strategies.review_on_demand import ReviewOnDemandError
        from engine.coding.strategies.review_panel import SECURITY as SECURITY_REVIEWER, review_panel
        from engine.coding.strategies.review_targets import BRANCH as BRANCH_KIND, PULL_REQUEST, current_branch

        if target_kind == BRANCH_KIND:
            ref = await asyncio.to_thread(current_branch, root)
            if not ref or ref == "HEAD":
                raise ReviewOnDemandError("No branch is checked out (detached HEAD): use commit:<sha>", 400)
        await context.status(msg("Reviewing the changes"))
        return await review_panel(context.services, context.conversation_id, str(root), context.user_id,
                                  target_kind=target_kind, ref=ref or None,
                                  reviewers=[SECURITY_REVIEWER] if kind == SECURITY else None,
                                  hold_queue=False, allow_tests=False,
                                  fence_untrusted=target_kind == PULL_REQUEST,    # someone else's diff: data only
                                  effort=getattr(context, "effort", None))       # N verifiers (review_adversarial)
