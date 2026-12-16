"""
Path-based permission rules: allow / ask / deny the agent's tools on a folder.

A rule has:
  action   allow (no permission dialog), ask (always the dialog), deny (refused without asking)
  path     folder or file prefix: absolute ("~" allowed) or relative to the project open in the chat
  scope    which use of the path it covers: file reads, file writes, the folder a command runs in
           (shell), or all of them

Every tool that acts on paths declares them (Tool.path_scope and Tool.target_paths).
Paths are compared after resolving the symbolic links (realpath) on BOTH sides: a link
inside an allowed folder that points elsewhere is judged by where it really points.

Choosing the rule for a path: the most specific one wins (the longest matching prefix);
at the same specificity deny beats ask, which beats allow. When a call touches several
paths the strictest outcome wins; an "allow" applies only if EVERY path is allowed.

Impact-aware tools (run_shell, shell_session, run_python; see impact.py) are judged on EVERY path the
call touches, not only on the folder a command starts in: each read is checked against the rules covering
file reads, each write/delete against those covering file writes, the starting folder against the shell
rules; a "shell" rule (or "all") also covers every path its commands touch. So a deny on ~/.ssh refuses
`cat ~/.ssh/id_rsa` whatever folder it runs in, and an allow on the project covers only commands that stay
inside it. check() also leaves the impact to the permission manager (categories, grants, sandbox binds).

Rules never widen what users connected from the network can do: for them only the deny
rules count (the owner checks of access_guard and the computer-access groups stay in force).
They are stored per user and optionally per project (project rules apply only to the chats of that project).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.tools.framework.base import PATH_SCOPE_READ, PATH_SCOPE_SHELL, PATH_SCOPE_WRITE, Tool, ToolContext
from engine.core.service_views import ConversationStorage, SettingsView

if TYPE_CHECKING:
    from engine.storage.database import Database

logger = logging.getLogger(__name__)

ACTION_ALLOW = "allow"
ACTION_ASK = "ask"
ACTION_DENY = "deny"
ACTIONS = (ACTION_ALLOW, ACTION_ASK, ACTION_DENY)
# At the same specificity the strictest action wins
ACTION_STRENGTH = {ACTION_ALLOW: 0, ACTION_ASK: 1, ACTION_DENY: 2}

SCOPE_ALL = "all"
SCOPES = (PATH_SCOPE_WRITE, PATH_SCOPE_READ, PATH_SCOPE_SHELL, SCOPE_ALL)
MAX_RULE_PATH_LENGTH = 1000


@dataclass(frozen=True)
class PathRule:
    id: str
    action: str
    path: str                       # as written by the user (absolute, "~/..." or relative to the project)
    scope: str
    user_id: str | None = None
    project_id: str | None = None
    created_at: str = ""

    def covers(self, scope: str) -> bool:
        return self.scope == SCOPE_ALL or self.scope == scope

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "action": self.action, "path": self.path, "scope": self.scope,
                "project_id": self.project_id, "created_at": self.created_at}


UNKNOWN_IMPACT = object()                       # _impact: the impact parser failed (never "no impact")


@dataclass(frozen=True)
class RuleDecision:
    action: str
    rule: PathRule
    target: Path                    # the path that decided the outcome


@dataclass
class PathCheck:
    """What the path rules say about one tool call, ready for the permission request."""
    refusal: str | None = None                     # deny rule: the call is refused without asking
    rule_action: str | None = None                 # allow / ask from a rule (None = no rule applies)
    folder: str = ""                               # folder offered by "Always allow in this folder" ("" = not offered)
    grant: Callable[[], None] | None = None        # creates the allow rule for `folder`
    impact: Any = None                             # the call's impact (impact.py), for the write-scope check of coding turns


def resolve_rule_path(raw: str, project_root: Path | None) -> Path | None:
    """Real absolute path of a rule; None for a relative rule when no project is open."""
    text = os.path.expanduser((raw or "").strip())
    if not text:
        return None
    if os.path.isabs(text):
        return Path(os.path.realpath(text))
    if project_root is None:
        return None
    return Path(os.path.realpath(Path(project_root) / text))


def _is_under(target: Path, prefix: Path) -> bool:
    return target == prefix or target.is_relative_to(prefix)


def match_rule(rules: list[PathRule], scope: str, target: Path, project_root: Path | None) -> RuleDecision | None:
    """Most specific rule for one (already resolved) path; deny > ask > allow at equal specificity."""
    best: tuple[int, int] | None = None
    chosen: PathRule | None = None
    for rule in rules:
        if not rule.covers(scope) or rule.action not in ACTION_STRENGTH:
            continue
        prefix = resolve_rule_path(rule.path, project_root)
        if prefix is None or not _is_under(target, prefix):
            continue
        key = (len(prefix.parts), ACTION_STRENGTH[rule.action])
        if best is None or key > best:
            best, chosen = key, rule
    return RuleDecision(chosen.action, chosen, target) if chosen else None


def match_rule_scopes(rules: list[PathRule], scopes: set[str], target: Path, project_root: Path | None) -> RuleDecision | None:
    """Like match_rule, for a path used in one of several ways (e.g. read by a shell command: file_read or shell)."""
    best: tuple[int, int] | None = None
    chosen: PathRule | None = None
    for rule in rules:
        if rule.action not in ACTION_STRENGTH or not (rule.scope == SCOPE_ALL or rule.scope in scopes):
            continue
        prefix = resolve_rule_path(rule.path, project_root)
        if prefix is None or not _is_under(target, prefix):
            continue
        key = (len(prefix.parts), ACTION_STRENGTH[rule.action])
        if best is None or key > best:
            best, chosen = key, rule
    return RuleDecision(chosen.action, chosen, target) if chosen else None


def decide_pairs(rules: list[PathRule], pairs: list[tuple[str, Path]], project_root: Path | None) -> RuleDecision | None:
    """
    Outcome for a command that touches several paths in different ways ((scope, path) pairs from impact.py):
    every path is judged by the rules of its scope plus the shell rules; strictest wins, allow only if all allowed.
    """
    if not rules or not pairs:
        return None
    decisions = [match_rule_scopes(rules, {scope, PATH_SCOPE_SHELL}, Path(os.path.realpath(path)), project_root)
                 for scope, path in pairs]
    found = [d for d in decisions if d is not None]
    if not found:
        return None
    strictest = max(found, key=lambda d: ACTION_STRENGTH[d.action])
    if strictest.action == ACTION_ALLOW and len(found) < len(decisions):
        return None
    return strictest


def project_key_for(context: ToolContext) -> str | None:
    """Key of the project grants: the project of the chat, or the open folder (None without a project)."""
    try:
        services: ConversationStorage = context.services
        conversation = services.conversations.get_conversation(context.conversation_id)
        project_id = conversation.get("project_id") if conversation else None
    except Exception:
        project_id = None
    if project_id:
        return f"project:{project_id}"
    if context.project_root is not None:
        return f"folder:{os.path.realpath(context.project_root)}"
    return None


def decide(rules: list[PathRule], scope: str, targets: list[Path], project_root: Path | None) -> RuleDecision | None:
    """
    Outcome for a call that touches several paths: the strictest decision; "allow" only
    when every path is allowed (a path without a rule keeps the normal behaviour).
    """
    if not rules or not targets:
        return None
    decisions = [match_rule(rules, scope, Path(os.path.realpath(target)), project_root) for target in targets]
    found = [d for d in decisions if d is not None]
    if not found:
        return None
    strictest = max(found, key=lambda d: ACTION_STRENGTH[d.action])
    if strictest.action == ACTION_ALLOW and len(found) < len(decisions):
        return None
    return strictest


def suggested_folder(scope: str, targets: list[Path]) -> Path | None:
    """
    Folder for "Always allow in this folder": the folder of the file (or the folder itself,
    or the folder where the command runs). Never the root, a system folder, the whole home folder or a hidden
    folder of the home (~/.ssh, ~/.config...).
    """
    if not targets:
        return None
    folders = []
    for target in targets:
        real = Path(os.path.realpath(target))
        folders.append(real if scope == PATH_SCOPE_SHELL or real.is_dir() else real.parent)
    try:
        common = Path(os.path.commonpath([str(f) for f in folders]))
    except ValueError:
        return None
    from engine.security.permissions.grants import sensitive_target, too_broad

    if too_broad(common) or sensitive_target(common):
        return None                               # never /, /etc, the home or ~/.ssh as a whole
    return common


class PathRuleStore:
    """Rules saved in the database (table permission_rules)."""

    def __init__(self, database: "Database"):
        self._db = database

    # ------------------------------------------------------------------ #
    # Storage
    # ------------------------------------------------------------------ #

    def list(self, user_id: str | None, project_id: str | None = None, include_global: bool = True) -> list[PathRule]:
        """Rules of the user: personal ones (project_id NULL) and/or those of one project."""
        clauses, params = [], [user_id]
        if include_global:
            clauses.append("project_id IS NULL")
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if not clauses:
            return []
        rows = self._db.query(
            f"SELECT * FROM permission_rules WHERE user_id IS ? AND ({' OR '.join(clauses)}) ORDER BY created_at",
            tuple(params))
        return [PathRule(r["id"], r["action"], r["path"], r["scope"], r["user_id"], r["project_id"], r["created_at"]) for r in rows]

    def add(self, user_id: str | None, action: str, path: str, scope: str, project_id: str | None = None) -> PathRule:
        """Saves a rule (ValueError with a msg() text when it is not valid)."""
        path = (path or "").strip()
        if action not in ACTIONS:
            raise ValueError(msg("Invalid rule action: {action}", action=action))
        if scope not in SCOPES:
            raise ValueError(msg("Invalid rule scope: {scope}", scope=scope))
        if not path or len(path) > MAX_RULE_PATH_LENGTH or "\0" in path:
            raise ValueError(msg("Invalid rule path"))
        rule = PathRule(new_id(), action, path, scope, user_id, project_id or None, utc_now_iso())
        with self._db.transaction() as conn:
            # The same path and scope keep only the latest action
            conn.execute("DELETE FROM permission_rules WHERE user_id IS ? AND project_id IS ? AND path = ? AND scope = ?",
                         (user_id, rule.project_id, path, scope))
            conn.execute(
                "INSERT INTO permission_rules (id, user_id, project_id, scope, path, action, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (rule.id, user_id, rule.project_id, scope, path, action, rule.created_at))
        return rule

    def delete(self, rule_id: str, user_id: str | None) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute("DELETE FROM permission_rules WHERE id = ? AND user_id IS ?", (rule_id, user_id))
            return cursor.rowcount > 0

    # ------------------------------------------------------------------ #
    # Evaluation
    # ------------------------------------------------------------------ #

    def rules_for(self, context: ToolContext) -> list[PathRule]:
        """Personal rules of the user + rules of the project the chat belongs to."""
        services: ConversationStorage = context.services
        conversation = services.conversations.get_conversation(context.conversation_id)
        project_id = conversation.get("project_id") if conversation else None
        return self.list(context.user_id, project_id)

    def _impact(self, tool: Tool, arguments: dict, context: ToolContext):
        from engine.security.permissions.impact import impact_for_call

        try:
            return impact_for_call(tool.name, arguments, context)
        except Exception as exc:                  # a parser bug must not break the permission flow
            logger.warning("Impact of %s not determined: %s", tool.name, exc)
            return UNKNOWN_IMPACT

    def evaluate(self, tool: Tool, arguments: dict, context: ToolContext, impact=None) -> RuleDecision | None:
        """Decision of the rules for this call (None = no rule applies: normal permissions)."""
        from engine.tools.framework.call_paths import call_path_scope, call_target_paths, call_write_targets

        scope = call_path_scope(tool, arguments)            # args.path of a tool without a scope: a read
        if not scope and impact is None:
            return None
        impact = impact if impact is not None else self._impact(tool, arguments, context)
        if impact is UNKNOWN_IMPACT:
            # the paths a command touches are unknown: never judged by its folder alone (a deny rule on ~/.ssh
            # skipped, review 2026-10-29): with rules that deny or ask, the owner is asked
            return self._unknown_paths(context)
        if impact is not None:
            decision = decide_pairs(self.rules_for(context), impact.rule_pairs(), context.project_root)
            if decision and context.restricted and decision.action != ACTION_DENY:
                return None
            return decision
        try:
            targets = call_target_paths(tool, arguments, context)     # top-level and inside args (call_paths.py)
        except Exception as exc:                  # a malformed argument must not break the permission flow ...
            logger.warning("Paths of %s not determined: %s", tool.name, exc)
            return self._unknown_paths(context)   # ... nor skip a deny on its other paths (a NUL byte, T14 fuzz)
        decision = decide(self.rules_for(context), scope, targets, context.project_root)
        written = call_write_targets(tool, arguments, context)     # a read tool's destination: judged as a write too
        if written and scope != PATH_SCOPE_WRITE:
            as_write = decide(self.rules_for(context), PATH_SCOPE_WRITE, written, context.project_root)
            if as_write and (decision is None or ACTION_STRENGTH[as_write.action] > ACTION_STRENGTH[decision.action]):
                decision = as_write
        if decision and context.restricted and decision.action != ACTION_DENY:
            return None                           # rules never widen the access of network users
        return decision

    def _unknown_paths(self, context: ToolContext) -> RuleDecision | None:
        """The decision for a call whose paths cannot be worked out: ask when a rule denies or asks, else none."""
        if not [rule for rule in self.rules_for(context) if rule.action != ACTION_ALLOW]:
            return None
        unknown = PathRule(id="impact-unknown", action=ACTION_ASK, path="(the paths of this call are unknown)",
                           scope=SCOPE_ALL)
        return RuleDecision(ACTION_ASK, unknown, Path(context.project_root or context.workspace))

    def check(self, tool: Tool, arguments: dict, context: ToolContext, offer_folder: bool = True) -> PathCheck:
        """Everything the permission step needs: refusal, rule outcome, "Always allow in this folder" offer."""
        return self._check(tool, arguments, context, offer_folder, self._impact(tool, arguments, context))

    async def check_async(self, tool: Tool, arguments: dict, context: ToolContext,
                          offer_folder: bool = True) -> PathCheck:
        """
        check() for the event loop: the impact of a command (it may run git to read the remotes of the repository,
        and parses the whole command line or script) is worked out in a thread.
        """
        impact = await asyncio.to_thread(self._impact, tool, arguments, context)
        return self._check(tool, arguments, context, offer_folder, impact)

    def _check(self, tool: Tool, arguments: dict, context: ToolContext, offer_folder: bool, impact) -> PathCheck:
        decision = self.evaluate(tool, arguments, context, impact=impact)
        if decision and decision.action == ACTION_DENY:
            return PathCheck(refusal=(
                f"a permission rule of the user DENIES {tool.name} on {decision.target} (rule: {decision.rule.scope} "
                f"'{decision.rule.path}'). Do not retry it on that path: propose an alternative."))
        if impact is UNKNOWN_IMPACT:
            impact = None                         # the decision above already asked; nothing to note
        if impact is not None:
            refusal = self._note_impact(tool, arguments, context, impact)
            if refusal:
                return PathCheck(refusal=refusal)
        check = PathCheck(rule_action=decision.action if decision else None, impact=impact)
        if offer_folder and tool.path_scope and not context.restricted and context.computer_access:
            try:
                from engine.tools.framework.call_paths import call_target_paths

                folder = suggested_folder(tool.path_scope, call_target_paths(tool, arguments, context))
            except Exception:
                folder = None
            if folder is not None:
                user_id, scope = context.user_id, tool.path_scope
                check.folder = str(folder)
                check.grant = lambda: self.add(user_id, ACTION_ALLOW, str(folder), scope)
        return check

    # ------------------------------------------------------------------ #
    # Impact (impact.py): categories, policies, note for the permission manager
    # ------------------------------------------------------------------ #

    def _note_impact(self, tool: Tool, arguments: dict, context: ToolContext, impact) -> str | None:
        """Leaves the impact to the permission manager; returns a refusal when a category is denied by policy."""
        from engine.security.permissions.impact import CATEGORY_NO_SANDBOX, POLICY_ASK, POLICY_DENY, policies, zone_for
        from engine.security.permissions.permission_manager import ImpactNote
        from engine.sandbox.core import (PROFILE_OFF, PROFILE_TASK, isolation_available, normalize_profile, runs_unisolated,
                                         sandbox_status)

        services: SettingsView = context.services
        agent = services.settings.agent
        zone = zone_for(context)
        found = impact.categories(zone)
        summary = impact.summary(zone)
        # A sandbox is configured but cannot isolate anything here (bubblewrap missing or unusable): the call is
        # confirmed once per project ("Allow for this project"), with the install hint; host calls ask on their own.
        # A chosen container backend that is not ready refuses the run itself (nothing to confirm)
        if normalize_profile(getattr(agent, "sandbox", "")) != PROFILE_OFF and runs_unisolated(agent) and not impact.needs_host():
            status = sandbox_status(agent)
            found[CATEGORY_NO_SANDBOX] = [f"unisolated:{status.get('warning_code') or 'unknown'}"]   # grants.py
            summary["no_sandbox"] = True
            summary["sandbox_hint"] = status.get("install_hint") or status.get("warning") or ""
        rules = policies(agent)
        denied = [category for category in found if rules.get(category) == POLICY_DENY]
        if denied:
            details = "; ".join(f"{category}: {', '.join(found[category][:3])}" for category in denied)
            return (f"the user's impact policy DENIES this action ({details}). Do not retry it or work around it: "
                    "propose an alternative that stays inside the project and the chat folders.")
        permissions = getattr(context.services, "permissions", None)
        if permissions is None or not hasattr(permissions, "note_impact"):
            return None
        enforced = (tool.name in ("run_shell", "run_python") and normalize_profile(getattr(agent, "sandbox", "")) == PROFILE_TASK
                    and not impact.needs_host() and isolation_available(agent))
        note = ImpactNote(
            categories={category: targets for category, targets in found.items() if rules.get(category) == POLICY_ASK},
            summary=summary, impact=impact, user_id=context.user_id, project_key=project_key_for(context),
            command_key=json.dumps(arguments, sort_keys=True, default=str)[:4000], contained=not found, enforced=enforced,
            auto_contained=bool(getattr(agent, "impact_auto_allow_contained", True)) and not context.restricted,
            project_days=float(getattr(agent, "impact_project_grant_days", 30) or 30))
        permissions.note_impact(context.conversation_id, tool.name, arguments, note)
        return None
