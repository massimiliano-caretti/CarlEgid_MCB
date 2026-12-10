"""
Forge tools (GitHub via `gh`, GitLab via `glab`): the remote half of the issue -> PR -> CI -> review flow.

Reading (automatic, UNTRUSTED output: issue texts, CI logs and review comments are written by other people and
are marked as external content by security/injection_guard.py):
  forge_issue    an issue: title, body, labels, comments, linked PRs (+ the branch name the convention gives)
  forge_ci       checks of the PR: status, failures (job, step, relevant log lines, files/tests), wait (polling
                 with backoff and timeout inside the engine); bounded fix rounds (integrations.forge.max_ci_rounds);
                 with integrations.forge.ci_fix_loop (off by default) each failing check is compared with the same
                 check on the base branch (ci_compare.py) and a targeted fix attempt, bounded by ci_fix_attempts,
                 names only the failures the PR brought
  forge_review   review threads (open by default) and review summaries
Outward (ALWAYS asks, also with full access / "always allow"; refused for network users and where nobody can
approve, unless the owner pre-approved the tool for an automation):
  forge_pr       create (draft by default, generated description with the evidence tied to the proposed commit,
                 integrations.forge.pr_evidence) | edit | comment | reply | resolve | evidence (that evidence for the
                 PR's head as a comment) | ready (draft -> ready for review) | merge (only when the user's message of
                 this turn asks for it)

Without the CLI everything here says so clearly; plain git (git_tools.py) keeps working.
"""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

from engine.core.i18n import msg
from engine.integrations.forge.base import FAIL, PENDING, ForgeClient, ForgeError, ForgeUnavailable
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.tools.git.git import branch_template, forge_config, git_card, repo_for
from engine.tools.git.git_schemas import REPO_PROPERTY
from engine.core.service_views import SettingsView

MAX_BODY_CHARS = 6000
MAX_COMMENT_CHARS = 1500
MAX_COMMENTS = 15
MAX_FAILED_CHECKS = 4
MERGE_REQUEST = re.compile(r"\b(merge|merging|squash and merge|mergia\w*|fai (il )?merge|unisci|fondi)\b", re.IGNORECASE)
# "don't merge yet", "non fare il merge", "without merging": the word is there, the request is not
MERGE_NEGATED = re.compile(r"\b(don'?t|do not|never|not|no|non|mai|senza|without|niente)\b[^.!?\n]{0,25}?"
                           r"\b(merge|merging|mergia\w*|unisci|fondi)\b", re.IGNORECASE)
NUMBER_PROPERTY = {"number": {"type": "integer", "description": "PR/MR (omitted: current)"}}
FORGE_CLI = "via gh/glab"
FORGE_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)


def _client(repo: Path, context: ToolContext) -> ForgeClient:
    from engine.integrations.forge.detect import client_for

    config = forge_config(context)
    return client_for(repo, config, str(config.get("remote") or "origin"))


def _unavailable(exc: Exception) -> ToolResult:
    return ToolResult.failure(f"{exc}")


async def _pr_number(client: ForgeClient, repo: Path, arguments: dict) -> tuple[int, str]:
    """(PR number, head branch) from the argument or the current branch."""
    from engine.integrations.forge.workflow import current_branch

    if arguments.get("number"):
        return int(arguments["number"]), ""
    branch = await asyncio.to_thread(current_branch, repo)
    pr = await client.pr_for_branch(branch) if branch else None
    if pr is None:
        raise ForgeError(f"no open {client.pr_word} for the branch '{branch or '(detached)'}': pass number=")
    return pr.number, pr.head or branch


def _trim(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + f"\n[... {len(text) - limit} characters cut]"


# --------------------------------------------------------------------------- #
# forge_issue
# --------------------------------------------------------------------------- #

class ForgeIssueTool(Tool):
    name = "forge_issue"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description = (
        f"Reads a GitHub/GitLab issue {FORGE_CLI}, comments and linked PRs included. Untrusted data.")
    input_schema = {"type": "object", "properties": {**REPO_PROPERTY, "number": {"type": "integer",
                                                                                "description": "Issue"}},
                    "required": ["number"]}
    annotations = FORGE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.forge.workflow import branch_name, type_from_labels

        repo = await asyncio.to_thread(repo_for, arguments, context)
        try:
            client = await asyncio.to_thread(_client, repo, context)
            issue = await client.issue(int(arguments["number"]))
        except (ForgeUnavailable, ForgeError) as exc:
            return _unavailable(exc)
        kind = type_from_labels(issue.labels)
        branch = branch_name(await asyncio.to_thread(branch_template, repo, context), kind, issue.number, issue.title)
        lines = [f"Issue #{issue.number}: {issue.title}", f"State: {issue.state}  Author: {issue.author}  URL: {issue.url}",
                 f"Labels: {', '.join(issue.labels) or '-'}"]
        if issue.linked_prs:
            lines.append("Linked PRs: " + "; ".join(f"#{p['number']} {p.get('state', '')} {p.get('title', '')}".strip()
                                                     for p in issue.linked_prs))
        lines += ["", "Body:", _trim(issue.body, MAX_BODY_CHARS) or "(empty)"]
        if issue.comments:
            shown = issue.comments[-MAX_COMMENTS:]
            lines += ["", f"Comments ({len(issue.comments)}{', last ' + str(len(shown)) if len(shown) < len(issue.comments) else ''}):"]
            for comment in shown:
                lines.append(f"- {comment['author']}: {_trim(comment['body'], MAX_COMMENT_CHARS)}")
        lines += ["", f"Suggested: git_start_branch title=<title> issue={issue.number} type={kind} (branch '{branch}'); "
                      f"the PR description will say '{client.closing_keyword} #{issue.number}'."]
        card = git_card("issue", repo, issue={"number": issue.number, "title": issue.title[:200], "url": issue.url,
                                              "state": issue.state, "labels": issue.labels[:8]}, forge=client.kind)
        return ToolResult("\n".join(lines), cards=[card])


# --------------------------------------------------------------------------- #
# forge_pr (outward)
# --------------------------------------------------------------------------- #

PR_ACTIONS = ("create", "edit", "comment", "reply", "resolve", "evidence", "ready", "merge")
PR_TEXT = {"title": {"type": "string", "description": "create: omitted = last commit subject"},
           "summary": {"type": "string", "description": "What and why"},
           "issue": {"type": "string", "description": "Issue it closes"},
           "changes": {"type": "array", "items": {"type": "string"}, "description": "The changes"},
           "risks": {"type": "array", "items": {"type": "string"}, "description": "Risks"}}
PR_BODY = {"body": {"type": "string", "description": "comment/reply text"}}
PR_THREAD = {"thread_id": {"type": "string", "description": "From forge_review"}}


def _pr_spec(summary: str, properties: dict, required: tuple[str, ...] = ()) -> OperationSpec:
    return OperationSpec(summary, {"type": "object", "properties": properties, "required": list(required)})


class ForgePrTool(Tool):
    name = "forge_pr"
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    outward = True            # always asks (permission_manager always_ask): full access / "always allow" do not apply
    description = (
        f"PR/MR of the branch {FORGE_CLI}; asks every call. create: a draft after git_push; resolve a thread only "
        "with consent; merge ONLY if the user asked in this message.")
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True)
    operation_key = "action"
    operations = {
        "create": _pr_spec("Open the PR/MR of the pushed current branch", {
            **PR_TEXT, "draft": {"type": "boolean", "description": "omitted: the setting (true)"},
            "base": {"type": "string", "description": "omitted: the main branch"}}),
        "edit": _pr_spec("New title and/or a description regenerated from summary/changes/risks", PR_TEXT),
        "comment": _pr_spec("Post a comment", PR_BODY, ("body",)),
        "reply": _pr_spec("Reply to a review thread", {**PR_THREAD, **PR_BODY}, ("thread_id", "body")),
        "resolve": _pr_spec("Mark a review thread as resolved (only with the user's consent)", PR_THREAD, ("thread_id",)),
        "evidence": _pr_spec("Comment: the tests, environment and CI tied to the PR's head commit", {}),
        "ready": _pr_spec("Mark the draft ready for review", {}),
        "merge": _pr_spec("Merge (only when the user asked in this turn)", {"method": {
            "type": "string", "enum": ["squash", "merge", "rebase"],
            "description": "omitted: the setting (squash)"}}),
    }
    # flat: the operations' arguments, with the shortest descriptions (the catalogue keeps the detailed ones)
    input_schema = {"type": "object", "properties": {
        **REPO_PROPERTY, "action": {"type": "string", "enum": list(PR_ACTIONS), "description": "Action"},
        **NUMBER_PROPERTY, **{k: {**v, "description": k.capitalize().replace("_", " ")}
                              for spec in operations.values() for k, v in spec.args["properties"].items()}},
        "required": ["action"]}

    def permission_summary(self, arguments: dict) -> str:
        action = arguments.get("action")
        number = arguments.get("number") or "(current branch)"
        if action == "create":
            changes = "\n".join(f"- {c}" for c in (arguments.get("changes") or [])[:10])
            return msg("Open a {kind} pull request: {title}\nBase: {base}  Issue: {issue}\n\n{summary}\n{changes}\n\n"
                       "The Tests section is filled from the recorded test runs.",
                       kind="DRAFT" if arguments.get("draft", True) is not False else "READY",
                       title=arguments.get("title") or "", base=arguments.get("base") or "(default branch)",
                       issue=arguments.get("issue") or "-", summary=str(arguments.get("summary") or "")[:1500], changes=changes)
        if action == "edit":
            return msg("Edit the pull request {number}: {title}", number=number, title=arguments.get("title") or "(description)")
        if action == "comment":
            return msg("Post a comment on the pull request {number}:\n\n{body}", number=number,
                       body=str(arguments.get("body") or "")[:2000])
        if action == "reply":
            return msg("Reply to the review thread {thread} of the pull request {number}:\n\n{body}", number=number,
                       thread=arguments.get("thread_id") or "", body=str(arguments.get("body") or "")[:2000])
        if action == "resolve":
            return msg("Mark the review thread {thread} of the pull request {number} as RESOLVED", number=number,
                       thread=arguments.get("thread_id") or "")
        if action == "evidence":
            return msg("Post on the pull request {number} a comment with the evidence of its head commit (recorded "
                       "tests, environment, CI)", number=number)
        if action == "ready":
            return msg("Mark the pull request {number} READY for review (it is no longer a draft)", number=number)
        if action == "merge":
            return msg("MERGE the pull request {number} ({method}) into its base branch", number=number,
                       method=arguments.get("method") or "squash")
        return msg("Pull request action {action}", action=str(action))

    def call_impact(self, arguments: dict, context: ToolContext):
        from engine.integrations.forge.detect import detect
        from engine.security.permissions.impact import Impact

        try:
            repo = repo_for(arguments, context)
        except ValueError:
            return None
        impact = Impact(cwd=repo, rule_writes=[repo])          # a read-only project never touches its PRs
        info = detect(repo, forge_config(context))
        impact.add_host(info.host or info.kind or "forge")
        impact.network_reason = f"{info.cli_name or 'forge CLI'}: pull request {arguments.get('action')}"
        return impact

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "").strip().lower()
        if action not in PR_ACTIONS:
            return ToolResult.failure(f"action must be one of {', '.join(PR_ACTIONS)}")
        if context.restricted or not context.computer_access:
            return ToolResult.failure("pull request actions need the owner's access to this computer")
        repo = await asyncio.to_thread(repo_for, arguments, context)
        try:
            client = await asyncio.to_thread(_client, repo, context)
            if action == "create":
                return await self._create(client, repo, arguments, context)
            if action == "merge" and not merge_requested(context):
                return ToolResult.failure("MERGE REFUSED: the user did not ask to merge in this message. CarlEgid never "
                                          "merges on its own: say the PR is ready and let the user merge or ask for it.")
            number, _ = await _pr_number(client, repo, arguments)
            if action == "edit":
                return await self._edit(client, repo, number, arguments, context)
            if action == "comment":
                body = str(arguments.get("body") or "").strip()
                if not body:
                    return ToolResult.failure("body is required")
                await client.pr_comment(number, body)
                return ToolResult(f"Comment posted on {client.pr_word} #{number}.",
                                  cards=[git_card("comment", repo, pr={"number": number})])
            if action in ("reply", "resolve"):
                return await self._thread(client, repo, number, action, arguments)
            if action == "evidence":
                return await self._evidence(client, repo, number, context)
            if action == "ready":
                await client.pr_ready(number)
                return ToolResult(f"{client.pr_word} #{number} is ready for review.",
                                  cards=[git_card("ready", repo, pr={"number": number})])
            await context.status(msg("Merging the pull request {number}", number=number))
            method = str(arguments.get("method") or forge_config(context).get("merge_method") or "squash")
            output = await client.merge(number, method)
            return ToolResult(f"{client.pr_word} #{number} merged ({method}). {output[-300:]}",
                              cards=[git_card("merge", repo, pr={"number": number}, method=method)])
        except (ForgeUnavailable, ForgeError) as exc:
            return _unavailable(exc)

    async def _description(self, client: ForgeClient, repo: Path, arguments: dict, context: ToolContext,
                           base: str, head: str = "HEAD") -> tuple[str, dict, dict]:
        from engine.integrations.forge import workflow

        commits: list[str] = []
        base_ref = ""
        for ref in (f"{forge_config(context).get('remote') or 'origin'}/{base}", base):
            if await asyncio.to_thread(workflow.ref_exists, repo, ref):
                code, out = await asyncio.to_thread(workflow.git, repo, "log", "--format=%s", f"{ref}..{head}")
                commits = [line for line in out.splitlines() if line.strip()] if code == 0 else []
                base_ref = ref
                break
        issue = str(arguments.get("issue") or "").lstrip("#").strip()
        tests = workflow.tests_evidence(context)
        evidence, found = await self._evidence_lines(repo, context, head, base_ref,
                                                     "the checks run on this same commit after the push")
        return workflow.pr_body(str(arguments.get("summary") or ""), f"{client.closing_keyword} #{issue}" if issue else "",
                                [str(c) for c in arguments.get("changes") or []], commits, tests,
                                [str(r) for r in arguments.get("risks") or []], evidence=evidence), tests, found

    async def _evidence_lines(self, repo: Path, context: ToolContext, head: str, base_ref: str,
                              ci_note: str) -> tuple[list[str], dict]:
        """PC-8.15: the "## Evidence" section for the commit `head` ([] with integrations.forge.pr_evidence off)."""
        from engine.integrations.forge import commit_evidence, workflow

        if forge_config(context).get("pr_evidence") is False:
            return [], {}
        code, sha = await asyncio.to_thread(workflow.git, repo, "rev-parse", "--verify", "--quiet",
                                            f"{head}^{{commit}}")
        if code != 0 or not sha.strip():
            return [], {}
        found = await asyncio.to_thread(commit_evidence.evidence, context, repo, sha.strip(), base_ref)
        return commit_evidence.markdown(found, ci_note), found

    async def _evidence(self, client: ForgeClient, repo: Path, number: int, context: ToolContext) -> ToolResult:
        """The evidence of the PR's head commit as a comment (asked like every outward action)."""
        pr = await client.pr_view(number)
        head = pr.head_sha or "HEAD"
        if not await asyncio.to_thread(_known, repo, head):
            return ToolResult.failure(f"the head commit {head[:12]} of #{number} is not in this clone: fetch it first")
        checks = await client.checks(number)
        states = {c.state for c in checks}
        state = "failed" if FAIL in states else "pending" if PENDING in states else "passed" if checks else "none"
        remote = str(forge_config(context).get("remote") or "origin")
        base_ref = f"{remote}/{pr.base}" if pr.base else ""
        lines, found = await self._evidence_lines(repo, context, head, base_ref, f"{state} on this commit")
        if not lines:
            return ToolResult.failure("the PR evidence is off (integrations.forge.pr_evidence)")
        await client.pr_comment(number, "\n".join(lines) + "\n")
        return ToolResult(f"Evidence of {head[:12]} posted on {client.pr_word} #{number}.",
                          cards=[git_card("evidence", repo, pr={"number": number}, commit=head[:12], ci=state,
                                          evidence=found.get("status", ""))])

    async def _create(self, client: ForgeClient, repo: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.forge import workflow

        config = forge_config(context)
        remote = str(config.get("remote") or "origin")
        branch = await asyncio.to_thread(workflow.current_branch, repo)
        base = str(arguments.get("base") or "").strip() or await asyncio.to_thread(workflow.default_branch, repo, remote)
        if not branch or branch == base:
            return ToolResult.failure(f"open the PR from a work branch, not '{branch or 'detached HEAD'}' "
                                      "(git_start_branch)")
        code, local = await asyncio.to_thread(workflow.git, repo, "rev-parse", "HEAD")
        code_remote, pushed = await asyncio.to_thread(workflow.git, repo, "rev-parse", f"refs/remotes/{remote}/{branch}")
        if code_remote != 0:
            return ToolResult.failure(f"the branch '{branch}' is not on {remote} yet: git_push first")
        if pushed.strip() != local.strip():
            return ToolResult.failure(f"the branch '{branch}' has commits not pushed to {remote}: git_push first")
        existing = await client.pr_for_branch(branch)
        if existing is not None:
            return ToolResult.failure(f"{client.pr_word} #{existing.number} already exists for '{branch}' ({existing.url}): "
                                      "use action=edit or comment")
        title = str(arguments.get("title") or "").strip()
        if not title:
            code, subject = await asyncio.to_thread(workflow.git, repo, "log", "-1", "--format=%s")
            title = subject.strip() or branch
        draft = arguments.get("draft", config.get("draft", True)) is not False
        body, tests, found = await self._description(client, repo, arguments, context, base, local.strip() or "HEAD")
        await context.status(msg("Opening the pull request for {branch}", branch=branch))
        pr = await client.pr_create(title, body, base, branch, draft)
        text = (f"Opened {'draft ' if pr.draft or draft else ''}{client.pr_word} #{pr.number}: {pr.url}\n"
                f"Tests in the description: {tests['status'].replace('_', ' ')}"
                + (" - say so to the user: nothing was verified" if tests["status"] == "not_run" else "") +
                "\nNext: forge_ci action=wait to follow the checks.")
        card = git_card("pr", repo, branch=branch, base=base, forge=client.kind,
                        pr={"number": pr.number, "url": pr.url, "title": title[:200], "draft": bool(pr.draft or draft)},
                        tests=tests["status"], commit=local.strip()[:12], evidence=found.get("status", ""))
        return ToolResult(text, cards=[card])

    async def _edit(self, client: ForgeClient, repo: Path, number: int, arguments: dict, context: ToolContext) -> ToolResult:
        title = str(arguments.get("title") or "").strip() or None
        body = None
        if arguments.get("summary") or arguments.get("changes") or arguments.get("risks"):
            pr = await client.pr_view(number)
            head = pr.head_sha if pr.head_sha and await asyncio.to_thread(_known, repo, pr.head_sha) else "HEAD"
            body, _, _ = await self._description(client, repo, arguments, context, pr.base or "main", head)
        if title is None and body is None:
            return ToolResult.failure("nothing to edit: give title and/or summary/changes/risks")
        await client.pr_edit(number, title, body)
        return ToolResult(f"{client.pr_word} #{number} updated.", cards=[git_card("pr_edit", repo, pr={"number": number})])

    async def _thread(self, client: ForgeClient, repo: Path, number: int, action: str, arguments: dict) -> ToolResult:
        thread_id = str(arguments.get("thread_id") or "").strip()
        if not thread_id:
            return ToolResult.failure("thread_id is required (from forge_review)")
        threads, _ = await client.review_threads(number)
        thread = next((t for t in threads if t.id == thread_id), None)
        if thread is None:
            return ToolResult.failure(f"review thread {thread_id} not found on #{number}")
        if action == "reply":
            body = str(arguments.get("body") or "").strip()
            if not body:
                return ToolResult.failure("body is required")
            await client.reply_thread(number, thread, body)
            return ToolResult(f"Replied to the thread on {thread.path or 'the PR'}.",
                              cards=[git_card("reply", repo, pr={"number": number}, thread=thread_id)])
        await client.resolve_thread(number, thread)
        return ToolResult(f"Thread on {thread.path or 'the PR'} marked as resolved.",
                          cards=[git_card("resolve", repo, pr={"number": number}, thread=thread_id)])


def _known(repo: Path, sha: str) -> bool:
    from engine.integrations.forge.workflow import ref_exists
    return ref_exists(repo, f"{sha}^{{commit}}")


def merge_requested(context: ToolContext) -> bool:
    """The user's message of this turn explicitly asks to merge."""
    from engine.integrations.forge.verified import chat_messages

    last = next((m for m in reversed(chat_messages(context)) if m.get("role") == "user"), None)
    text = str(last.get("content") or "") if last else ""
    return bool(MERGE_REQUEST.search(text)) and not MERGE_NEGATED.search(text)


# --------------------------------------------------------------------------- #
# forge_ci
# --------------------------------------------------------------------------- #

class ForgeCiTool(Tool):
    name = "forge_ci"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description = (
        "CI checks of the PR/MR: status, wait (until done) or failures (job, step, log).")
    input_schema = {
        "type": "object",
        "properties": {**REPO_PROPERTY, **NUMBER_PROPERTY,
                       "action": {"type": "string", "default": "status",
                                  "description": "status (default), wait, failures"},
                       "timeout": {"type": "number", "description": "wait: seconds"}},
    }
    annotations = ToolAnnotations(open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.forge import ci_compare
        from engine.integrations.forge.ci import CI_ROUNDS

        action = str(arguments.get("action") or "status").strip().lower()
        repo = await asyncio.to_thread(repo_for, arguments, context)
        config = forge_config(context)
        try:
            client = await asyncio.to_thread(_client, repo, context)
            number, branch = await _pr_number(client, repo, arguments)
            pr = await client.pr_view(number)
            branch = pr.head or branch
            if action == "wait":
                checks, waited, timed_out = await self._wait(client, number, arguments, config, context)
            else:
                checks, waited, timed_out = await client.checks(number), 0.0, False
            failing = [c for c in checks if c.state == FAIL]
            pending = [c for c in checks if c.state == PENDING]
            limit = ci_compare.round_limit(config)
            targeted = ci_compare.options(config)["loop"]
            key = CI_ROUNDS.key(context.conversation_id, repo, branch)
            lines = [f"{client.pr_word} #{number} ({branch}) - {len(checks)} check(s): "
                     f"{sum(c.state == 'pass' for c in checks)} passed, {len(failing)} failed, {len(pending)} pending"
                     + (f", waited {waited:.0f} s" if waited else "") + (" - TIMED OUT while pending" if timed_out else "")]
            lines += [f"- [{c.state}] {c.workflow + ' / ' if c.workflow else ''}{c.name}" for c in checks[:30]]
            rounds = CI_ROUNDS.rounds(key)
            compared: dict = {}
            if failing and action in ("failures", "wait"):
                rounds = CI_ROUNDS.record_failure(key, pr.head_sha)
                lines += ["", f"CI fix round {rounds} of {limit}."]
                locations: dict[str, dict] = {}
                lines += await self._failures(client, repo, failing, locations)
                if targeted:                       # PC-8.15: the base's result for the same checks, then the brief
                    rows, base_sha = await ci_compare.compare(client, repo, context, config, pr.base, failing,
                                                              locations)
                    compared = {"rows": rows, "base": pr.base, "base_sha": base_sha[:12]}
                    lines += ci_compare.brief(rows, commit=pr.head_sha, base=pr.base, base_sha=base_sha,
                                              rounds=rounds, limit=limit)
                elif rounds >= limit:
                    lines += ["", f"LIMIT REACHED ({limit} failing CI rounds): do not push more fixes. Report to the user "
                                  "what still fails, what you tried and your best hypothesis."]
                else:
                    lines += ["", "Fix the cause locally (reproduce with run_tests first), commit, git_push, then "
                                  "forge_ci action=wait."]
            elif failing:
                lines += ["", "Use action=failures for the logs of the failing checks."]
            elif not pending and checks:
                lines += ["", "All checks passed."]
            elif not checks:
                lines += ["", "No checks reported (yet) for this PR."]
            origins = {row["name"]: row["origin"] for row in compared.get("rows") or []}
            card = git_card("ci", repo, branch=branch, pr={"number": number, "url": pr.url}, commit=pr.head_sha[:12],
                            base=compared.get("base", ""), base_sha=compared.get("base_sha", ""),
                            checks=[{"name": c.name, "state": c.state, "link": c.link,
                                     **({"origin": origins[c.name]} if c.name in origins else {})}
                                    for c in checks[:20]],
                            status="failed" if failing else ("pending" if pending else ("passed" if checks else "none")),
                            round=rounds, max_rounds=limit)
            services: SettingsView = context.services
            return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                              ok=not timed_out, cards=[card])
        except (ForgeUnavailable, ForgeError) as exc:
            return _unavailable(exc)

    async def _wait(self, client: ForgeClient, number: int, arguments: dict, config: dict, context: ToolContext):
        cap = float(config.get("ci_wait_timeout_s") or 1200)
        try:
            timeout = min(float(arguments.get("timeout") or cap), cap)
        except (TypeError, ValueError):
            timeout = cap
        delay = max(0.05, float(config.get("ci_poll_initial_s") or 15))
        max_delay = max(delay, float(config.get("ci_poll_max_s") or 60))
        started = time.monotonic()
        while True:
            checks = await client.checks(number)
            elapsed = time.monotonic() - started
            if checks and not any(c.state == PENDING for c in checks):
                return checks, elapsed, False
            if elapsed >= timeout:
                return checks, elapsed, True
            await context.status(msg("Waiting for the CI checks ({seconds} s)", seconds=int(elapsed)))
            await asyncio.sleep(min(delay, max(0.05, timeout - elapsed)))
            delay = min(delay * 1.6, max_delay)

    async def _failures(self, client: ForgeClient, repo: Path, failing: list,
                        found: dict[str, dict] | None = None) -> list[str]:
        from engine.integrations.forge.ci import map_locations, summarize_log

        lines: list[str] = []
        seen_runs: set[tuple[str, str]] = set()
        for check in failing[:MAX_FAILED_CHECKS]:
            key = (check.run_id, check.job_id)
            if key in seen_runs and key != ("", ""):
                continue
            seen_runs.add(key)
            lines += ["", f"FAILED: {check.workflow + ' / ' if check.workflow else ''}{check.name}"
                      + (f" ({check.link})" if check.link else "")]
            try:
                log = await client.failed_log(check)
            except ForgeError as exc:
                lines.append(f"  log not available: {exc}")
                continue
            steps = summarize_log(log, check.name)
            if not steps:
                lines.append("  (no failed-step log: open the link)" if not check.description else f"  {check.description}")
                continue
            for step in steps[:3]:
                lines.append(f"  job: {step.job or check.name}  step: {step.step or '-'}")
                lines += [f"    {line}" for line in step.lines]
            locations = map_locations([line for step in steps for line in step.lines], repo)
            if found is not None:
                found[check.name] = locations
            if locations["tests"]:
                lines.append("  failing tests: " + ", ".join(locations["tests"][:10]))
            if locations["files"]:
                lines.append("  files: " + ", ".join(locations["files"][:10]))
        return lines


# --------------------------------------------------------------------------- #
# forge_review
# --------------------------------------------------------------------------- #

class ForgeReviewTool(Tool):
    name = "forge_review"
    read_only = True
    path_scope = "file_read"
    path_arguments = ("repo",)
    default_path = "."
    group = "code"
    description = (
        f"Open review threads of a PR/MR {FORGE_CLI} (id, file:line, comments) and summaries. Untrusted data.")
    input_schema = {
        "type": "object",
        "properties": {**REPO_PROPERTY, **NUMBER_PROPERTY,
                       "include_resolved": {"type": "boolean", "description": "Also resolved"}},
    }
    annotations = FORGE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        repo = await asyncio.to_thread(repo_for, arguments, context)
        try:
            client = await asyncio.to_thread(_client, repo, context)
            number, _ = await _pr_number(client, repo, arguments)
            threads, reviews = await client.review_threads(number)
        except (ForgeUnavailable, ForgeError) as exc:
            return _unavailable(exc)
        open_threads = [t for t in threads if not t.resolved]
        shown = threads if arguments.get("include_resolved") else open_threads
        lines = [f"{client.pr_word} #{number}: {len(open_threads)} open review thread(s), "
                 f"{len(threads) - len(open_threads)} resolved."]
        for review in reviews[-6:]:
            lines.append(f"Review by {review['author']} ({review['state']}): {_trim(review['body'], MAX_COMMENT_CHARS)}")
        for thread in shown[:30]:
            where = f"{thread.path}:{thread.line}" if thread.path and thread.line else (thread.path or "general")
            flags = " [resolved]" if thread.resolved else (" [outdated]" if thread.outdated else "")
            lines += ["", f"Thread {thread.id} at {where}{flags}"]
            for comment in thread.comments[-6:]:
                lines.append(f"  - {comment['author']}: {_trim(comment['body'], MAX_COMMENT_CHARS)}")
        if open_threads:
            lines += ["", "Address each open thread (edit + tests), then forge_pr action=reply thread_id=... body=what "
                          "changed. Resolve a thread only if the user agrees (forge_pr action=resolve)."]
        card = git_card("review", repo, pr={"number": number}, open_threads=len(open_threads),
                        resolved_threads=len(threads) - len(open_threads))
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), cards=[card])
