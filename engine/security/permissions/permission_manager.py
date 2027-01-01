"""
Management of the permissions for the agent's actions on the computer.

Every tool has a policy ("auto" or "ask") defined in settings.yaml. For "ask" tools the engine sends a request to
the interface and waits for the user's decision:

    allow_once    allows only this execution
    allow_always  allows this tool for the whole current chat
    allow_folder  allows this call and saves an "allow" path rule for its folder (see path_rules.py)
    allow_scope   allows this call and, for the rest of the chat, the calls of this tool with the same scope
                  (offered by Tool.permission_plan, e.g. the browser agent's "always allow on this site")
    deny          refuses (the agent is informed and can propose alternatives)

The chat can also be put in "full access" mode from the interface, in which case every request is approved
automatically, except the EXTERNAL_TOOLS (actions outside this computer or that cannot be taken back: sending an
email, pushing, a pull request, a remote calendar write, a scheduled task) while agent.confirm_external_actions is on:
full access never approves them. Their own "auto" policy in settings.yaml and an "always allow" given in the chat keep
working as before; automations are not affected (they never run with full access: their dialogs are answered by the
task's allowed tools).

A chat whose user is away (SG-9, away_hold.py) shows no dialog: the call is held for his return and does not run.

Package installs (agent.confirm_installs, on by default) are never approved silently: a call of run_shell,
shell_session or run_python whose impact installs packages (impact.py: apt, dnf, pacman, brew, snap, flatpak, pip,
conda, npm, cargo...; a program downloaded by hand, curl of a .tar.xz / .deb / .AppImage or curl | sh: impact/
downloads.py) and every install_package call show the dialog EVERY time, naming the packages and the managers,
whatever full access, "always allow", the grants, the path rules or an "auto" policy say (always_ask), and nothing of
the answer is remembered. The request carries a "package_install" field: the unattended resolvers (scheduled tasks,
automations, remote channels, the compatible API) deny it, even when the task granted the tool. There is no exception
for installs inside a sandbox or a venv: an install changes what runs on this computer and downloads code.

Destructive actions (security/destructive_guard.py) are the exception: confirm_destructive() always shows a dialog
with a preview, whatever the mode, grants or rules, and only the explicit decision confirm_destructive counts (an
automatic "allow_once" of an automation is a refusal).

Path rules (path_rules.py) refine this per folder: "allow" skips the dialog (never for sensitive files or after
suspicious external content), "ask" always shows it unless the user already allowed the tool for the chat; "deny" is
handled before asking.

Impact-based authorization (impact.py, grants.py): for run_shell, shell_session and run_python the path
rules step computes what the call ACTUALLY touches and leaves it here with note_impact(). Then:
  - a category whose policy is "ask" (writes/reads/deletes outside the project and the chat folders, network,
    package installs, git remotes, process control) needs a dialog even when the tool itself is "auto" or
    allowed for the chat, unless an active grant covers it (full access still approves everything);
  - a contained call (no category at all) that the task sandbox enforces runs without a dialog
    (agent.impact_auto_allow_contained);
  - the dialog shows the impact summary and offers narrow grants: allow_command, allow_turn, allow_hour,
    allow_project (grants.py), revocable in Settings;
  - what was approved (network, outside paths) is handed to the tool with take_approval(): the sandbox opens
    exactly that and nothing more.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from engine.core import stream_events
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.security.permissions.answer_wait import AnswerWait
from engine.security.permissions.away_hold import BATCH, AwayHold, held_item
from engine.security.permissions.installs import install_details, install_warning
from engine.security.permissions.grants import KIND_COMMAND, KIND_HOUR, KIND_PROJECT, KIND_TURN, GrantStore

logger = logging.getLogger(__name__)

ALLOW_ONCE = "allow_once"
ALLOW_ALWAYS = "allow_always"
ALLOW_FOLDER = "allow_folder"
ALLOW_SCOPE = "allow_scope"                      # "always allow" narrowed to a scope of the tool (e.g. one web site)
DENY = "deny"
CONFIRM_DESTRUCTIVE = "confirm_destructive"      # the only answer that runs a destructive action
# Narrow grants of an impact (grants.py): this command, this turn, one hour in this chat, this project
ALLOW_COMMAND, ALLOW_TURN, ALLOW_HOUR, ALLOW_PROJECT = "allow_command", "allow_turn", "allow_hour", "allow_project"
GRANT_DECISIONS = {ALLOW_COMMAND: KIND_COMMAND, ALLOW_TURN: KIND_TURN, ALLOW_HOUR: KIND_HOUR, ALLOW_PROJECT: KIND_PROJECT}
VALID_DECISIONS = {ALLOW_ONCE, ALLOW_ALWAYS, ALLOW_FOLDER, ALLOW_SCOPE, DENY, CONFIRM_DESTRUCTIVE, *GRANT_DECISIONS}
ALLOWING_DECISIONS = {ALLOW_ONCE, ALLOW_ALWAYS, ALLOW_FOLDER, ALLOW_SCOPE, *GRANT_DECISIONS}
# Outcomes of confirm_destructive()
CONFIRMED, DENIED, NOT_CONFIRMABLE = "confirmed", "denied", "not_confirmable"
RULE_ALLOW, RULE_ASK = "allow", "ask"            # outcomes of the path rules passed to request()
RESOLVERS = ("user", "script")                   # who may answer a dialog through resolve()

PERMISSION_TIMEOUT_S = 600
MAX_DEFERRED = 512                               # dialogs left to the tools at the same time (all chats)

# Tools that act OUTSIDE this computer or irreversibly (agent.confirm_external_actions): full access does not approve
# them. Built from the registry: the email group's sender, the outward git / forge tools (they already always ask),
# the calendar writes (pushed to the CalDAV server when one is configured) and the creation of scheduled tasks
# (unattended future actions). The browser agent confirms submit / send / buy / log-in itself; the remote channels
# (Telegram, Discord...) have no sending tool (their turns refuse every permission request); MCP tools are not listed
# (their servers can be anything: their per-tool policy decides).
EXTERNAL_TOOLS = frozenset({
    "send_email",                                   # email
    "git_push", "forge_pr",                         # git remote / forge (outward)
    "calendar_add_event", "calendar_delete_event",  # calendar (CalDAV sync)
    "schedule_task", "schedule_reminder",           # scheduler: future unattended runs
    "external_chat_send",                           # a message to Claude Code / Codex (their services, their tokens)
})

EventEmitter = Callable[[stream_events.StreamEvent], Awaitable[None]]
INSTALL_TOOL = "install_package"
# Field of a permission request that installs packages: the unattended resolvers refuse it (scheduler, channels)
INSTALL_FIELD = "package_install"
# Field of a permission request whose target only a tool result named (SEC-16a, engine/agents/loop/mandate_check.py):
# the unattended resolvers refuse it too (a task's allowed tools never cover an instruction read in content)
MANDATE_FIELD = "mandate"
# Field of a request to repeat an action already done, or left unfinished, by the interrupted turn being resumed: the
# scheduler refuses it whatever the task's allowed tools
REPEAT_FIELD = "repeats_action"


@dataclass
class ImpactNote:
    """What an impact-aware call touches, as judged by the path rules step (path_rules.PathRuleStore.check)."""
    categories: dict[str, list[str]]        # categories whose policy is "ask" -> targets
    summary: dict[str, Any]                 # shown in the dialog
    impact: Any = None                      # impact.Impact (the sandbox opens what was approved)
    user_id: str | None = None
    project_key: str | None = None
    command_key: str = ""
    contained: bool = False                 # no category at all
    enforced: bool = False                  # the task sandbox isolates this call
    auto_contained: bool = True             # agent.impact_auto_allow_contained
    project_days: float = 30
    approved: bool = False


@dataclass
class PendingRequest:
    request_id: str
    conversation_id: str
    tool_name: str
    future: asyncio.Future = field(repr=False)
    by: str = "user"                               # who answered: "user" (the dialog) or "script" (an SDK callback)
    content: dict | None = None                    # the values of a form the dialog showed (an MCP elicitation)


class PermissionManager:
    def __init__(self, policies: dict[str, str], confirm_external: bool = True, confirm_installs: bool = True):
        self._policies = dict(policies)
        self.confirm_external = bool(confirm_external)    # agent.confirm_external_actions
        self.confirm_installs = bool(confirm_installs)    # agent.confirm_installs
        self._pending: dict[str, PendingRequest] = {}
        self._unanswered: set[str] = set()             # requests ended by cancel_conversation (nobody chose)
        self._chat_grants: dict[str, set[str]] = {}       # conversation_id -> tools always allowed
        self._scope_grants: dict[str, set[tuple[str, str]]] = {}   # conversation_id -> (tool, scope) always allowed
        self._full_access: set[str] = set()                # conversations with full access
        self._accept_edits: set[str] = set()               # conversations in accept_edits (permission_modes.py)
        self._auto_mode: set[str] = set()                  # conversations in auto: the guardian at level auto
        # Normal dialogs left to the destructive guard of the tool (taken by it right before running). Bounded: a call
        # stopped between the two steps leaves its key behind, and the oldest go first
        self._deferred: OrderedDict[tuple[str, str, str], None] = OrderedDict()
        self.grants = GrantStore()                         # narrow impact grants (the database is attached by the services)
        self._impact_notes: dict[tuple[str, str, str], ImpactNote] = {}
        self._approvals: dict[tuple[str, str, str], ImpactNote] = {}
        self.answers = AnswerWait()                        # how long a dialog waits: less once nobody answered one
        self.away = AwayHold()                             # SG-9: chats whose user is away, the return card's approvals

    # ------------------------------------------------------------------ #
    # Policies
    # ------------------------------------------------------------------ #

    def policy_for(self, tool_name: str) -> str:
        return self._policies.get(tool_name, "ask")

    def set_policy(self, tool_name: str, policy: str) -> None:
        self._policies[tool_name] = "auto" if policy == "auto" else "ask"

    def set_default_policy(self, tool_name: str, policy: str) -> None:
        """The policy of a tool added at run time, only when settings.yaml does not set one (the user's choice wins)."""
        if tool_name not in self._policies:
            self.set_policy(tool_name, policy)

    def set_full_access(self, conversation_id: str, enabled: bool) -> None:
        if enabled:
            self._full_access.add(conversation_id)
        else:
            self._full_access.discard(conversation_id)

    def has_full_access(self, conversation_id: str) -> bool:
        return conversation_id in self._full_access

    def set_accept_edits(self, conversation_id: str, enabled: bool) -> None:
        """accept_edits: the loop may pass its in-project edits as an "allow" outcome (engine/agents/loop/mode_check.py)."""
        if enabled:
            self._accept_edits.add(conversation_id)
        else:
            self._accept_edits.discard(conversation_id)

    def accepts_edits(self, conversation_id: str) -> bool:
        return conversation_id in self._accept_edits

    def set_auto_mode(self, conversation_id: str, enabled: bool) -> None:
        """auto (agent.auto_mode on): the loop runs the permission guardian at level auto for this chat (mode_check.py)."""
        if enabled:
            self._auto_mode.add(conversation_id)
        else:
            self._auto_mode.discard(conversation_id)

    def auto_mode(self, conversation_id: str) -> bool:
        return conversation_id in self._auto_mode

    def is_external(self, tool_name: str) -> bool:
        """An action outside this computer / irreversible that full access does not approve (confirm_external)."""
        return self.confirm_external and tool_name in EXTERNAL_TOOLS

    def installs_of(self, tool_name: str, arguments: dict, note: ImpactNote | None) -> list[str]:
        """
        The package installs of a call ("manager:name"), when agent.confirm_installs makes them always ask; [] = none
        (or the setting is off). install_package installs with pip; the shell tools from their impact (impact.py).
        """
        if not self.confirm_installs:
            return []
        if tool_name == INSTALL_TOOL:
            packages = arguments.get("packages") if isinstance(arguments, dict) else None
            if isinstance(packages, str):
                packages = packages.split()
            return [f"pip:{p}" for p in (packages or []) if str(p).strip()] or ["pip:?"]
        impact = getattr(note, "impact", None)
        return [str(p) for p in (getattr(impact, "packages", None) or [])]

    def pending_installs(self, conversation_id: str, tool_name: str, arguments: dict) -> list[str]:
        """The installs of a call about to be requested (its impact note is read, not taken)."""
        note = self._impact_notes.get(self._deferral_key(conversation_id, tool_name, arguments))
        return self.installs_of(tool_name, arguments, note)

    def _hook_may_allow(self, tool_name: str, arguments: dict, must_ask: bool) -> bool:
        """
        A hook's "allow" stands for the user's OK only where the user would see a plain dialog: a tool whose policy is
        "ask", with nothing that forces the dialog (sensitive reads, injection caution, hardware D65, installs, a path
        rule or an impact category that asks, a tool that confirms itself), never an outward action and never a call
        the destructive guard looks at (deletions, programs known only at run time D67): those still ask.
        """
        from engine.security.guards.destructive_guard import is_candidate

        return (self.policy_for(tool_name) == "ask" and not must_ask and tool_name not in EXTERNAL_TOOLS
                and not is_candidate(tool_name, arguments))

    def _full_access_covers(self, conversation_id: str, tool_name: str) -> bool:
        return conversation_id in self._full_access and not self.is_external(tool_name)

    def _is_preapproved(self, conversation_id: str, tool_name: str, force_ask: bool = False) -> bool:
        return (
            (self.policy_for(tool_name) == "auto" and not force_ask)
            or self._full_access_covers(conversation_id, tool_name)
            or tool_name in self._chat_grants.get(conversation_id, set())
        )

    # ------------------------------------------------------------------ #
    # Request and resolution
    # ------------------------------------------------------------------ #

    async def request(
        self,
        conversation_id: str,
        tool_name: str,
        arguments: dict,
        summary: str,
        emit: EventEmitter,
        force_ask: bool = False,
        always_ask: bool = False,
        warning: str = "",
        rule_action: str | None = None,
        folder: str = "",
        on_folder_grant: Callable[[], object] | None = None,
        destructive_checked: bool = False,
        scope: str = "",
        scope_label: str = "",
        scope_kind: str = "",
        defer_to_tool: bool = False,
        report: dict | None = None,
        extra: dict | None = None,
        shown_arguments: dict | None = None,
        hook_allow: bool = False,
        guardian: Callable[[dict], Awaitable[Any]] | None = None,
    ) -> bool:
        """
        Returns True when the action is allowed (waits for the user when needed).
        force_ask: asks for confirmation even for an "auto" tool (e.g. reading sensitive files).
        always_ask: asks for confirmation even with "Approve all" or "Always allow" (suspicious external content).
        warning: caution shown above the summary in the permission dialog.
        rule_action: outcome of the path rules ("allow" / "ask"; a "deny" never gets here).
        folder / on_folder_grant: folder offered by "Always allow in this folder" and how to save that rule.
        destructive_checked: the destructive guard already looked at this call (no deferral again).
        scope / scope_label: narrower "always allow" offered for this call (decision allow_scope); a scope already
            allowed in this chat approves the call (never with always_ask). scope_kind: what the scope is, so the
            dialog words its button ("" = a web site, "chat" = one chat of an external agent).
        defer_to_tool: the tool confirms this call itself right before acting (Tool.permission_plan confirms_itself):
            the dialog is left to it (take_deferred), like the destructive guard.
        report: filled with {"answered": bool, "decision": str} when a dialog was shown; answered=False when it
            expired or the chat was stopped (a denial for this call only: callers must not remember it). Always
            filled with "by", who settled the call (the audit log, S2): rule, hook, full_access, chat_grant,
            scope_grant, tool, impact_grants, guard, guardian, action_risk (refused, no dialog), user, script, expired
            or stopped; "content" = the values of the form the dialog showed (extra "elicitation"), when filled.
        extra: more data for the dialog (e.g. "online": the consent of an online service, engine/domains/framework/
            online.py, which offers its own choices and remembers the decision itself).
        shown_arguments: the arguments as the dialog may show them (Tool.redact_arguments: passwords, codes and URL
            credentials masked); None = `arguments`. The decision itself is always keyed on the real arguments.
        hook_allow: a PreToolUse hook answered "allow" (engine/coding/workspace/hook_events.py): it replaces only a
            plain "ask" dialog (_hook_may_allow), never a forced, always-asked, destructive or outward one.
        guardian: the permission guardian's review (guardian.py), awaited only when the dialog is about to be shown,
            with what this manager knows; its line goes into the dialog, and it may approve only when nothing here
            always asks, forces the dialog, asks for an impact or installs, and the tool is not outward.
        """
        key = self._deferral_key(conversation_id, tool_name, arguments)
        note = self._impact_notes.pop(key, None)
        installs = self.installs_of(tool_name, arguments, note)
        if installs:
            # Package installs always ask (agent.confirm_installs): nothing pre-approves them, nothing is remembered
            always_ask, defer_to_tool = True, False
            notice = install_warning(installs)
            warning = f"{notice}\n\n{warning}" if warning else notice
            extra = {**(extra or {}), INSTALL_FIELD: install_details(installs)}
        missing = self._uncovered(conversation_id, note) if note is not None else {}
        impact_ask = bool(missing)                     # a category with policy "ask" that no grant covers
        settled = report if report is not None else {}
        if rule_action == RULE_ALLOW and not force_ask and not always_ask and not impact_ask:
            return self._approve(key, note, settled, "rule")
        if rule_action == RULE_ASK:
            force_ask = True                           # the "auto" policy no longer applies on that path
        if hook_allow and self._hook_may_allow(tool_name, arguments, force_ask or always_ask or impact_ask or defer_to_tool):
            return self._approve(key, note, settled, "hook")
        if not always_ask and self._full_access_covers(conversation_id, tool_name):
            return self._approve(key, note, settled, "full_access")
        if not always_ask and not impact_ask and self._is_preapproved(conversation_id, tool_name, force_ask):
            return self._approve(key, note, settled, "chat_grant")
        if scope and not always_ask and (tool_name, scope) in self._scope_grants.get(conversation_id, set()):
            return self._approve(key, note, settled, "scope_grant")
        if defer_to_tool and not destructive_checked:
            # The tool shows its explicit confirmation (or this dialog) itself. Its own dialog must carry the caution
            # of the chat again (injection_guard.decision_for, as the browser agent does): it is not passed from here
            self._remember_deferral(key)
            settled["by"] = "tool"
            return True
        if (note is not None and not always_ask and not force_ask and not impact_ask
                and (note.categories or (note.contained and note.enforced and note.auto_contained))):
            return self._approve(key, note, settled, "impact_grants")   # grants, or contained and enforced by the sandbox
        if not destructive_checked and not always_ask and not warning and self._defer_to_guard(conversation_id, tool_name, arguments):
            if note is not None:
                self._impact_notes[key] = note         # the guard asks again (or confirms) with the same impact
            settled["by"] = "guard"
            return True                                # the tool's guard shows ONE dialog (destructive or normal)
        review = None
        if guardian is not None:
            strict = always_ask or force_ask or impact_ask or bool(installs) or self.is_external(tool_name)
            review = await guardian({"always_ask": always_ask or bool(installs), "force_ask": force_ask,
                                     "impact_ask": impact_ask, "installs": bool(installs), "rule": rule_action is not None,
                                     "outward": self.is_external(tool_name), "strict": strict})
            if review is not None and getattr(review, "refuse", False):   # agent.action_risk: refused, no dialog
                settled["by"] = "action_risk"
                return False
            if review is not None and review.approve and not strict and rule_action is None:
                logger.info("Permission guardian approved %s in %s (%s)", tool_name, conversation_id, review.risk)
                await emit(stream_events.status(msg("The permission guardian approved {tool}: {summary}",
                                                    tool=tool_name, summary=summary)))
                return self._approve(key, note, settled, "guardian")
        if self.away.busy:                             # SG-9 (away_hold.py): approved on the return card, or held
            if self.away.take_approval(key):
                return self._approve(key, note, settled, BATCH)
            if self.away.hold(key, held_item(tool_name, arguments if shown_arguments is None else shown_arguments,
                                             summary, warning, extra), settled):
                return False                           # nobody can answer: queued for his return, never decided
        request_id = new_id()
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = PendingRequest(request_id, conversation_id, tool_name, future)
        offered_folder = folder if on_folder_grant and not always_ask else ""
        shown = arguments if shown_arguments is None else shown_arguments
        event = stream_events.permission_request(request_id, tool_name, shown, summary, warning, folder=offered_folder)
        offered_scope = scope if scope and not always_ask else ""
        if offered_scope:
            event.data["scope"] = {"key": offered_scope, "label": scope_label or offered_scope,
                                   **({"kind": scope_kind} if scope_kind else {})}
        for name, value in (extra or {}).items():
            event.data.setdefault(name, value)
        if note is not None:
            event.data["impact"] = {**note.summary, "ask": sorted(missing),
                                    "grants": [] if always_ask else self._offered_grants(note)}
        if review is not None:
            event.data["guardian"] = review.public()
        await emit(event)

        answered, settled["by"] = True, "user"
        try:
            decision = await self.answers.answer(future, conversation_id, tool_name, PERMISSION_TIMEOUT_S)
        finally:
            pending = self._pending.pop(request_id, None)
        if decision is None:
            decision, answered, settled["by"] = DENY, False, "expired"
        if pending is not None and answered:
            settled["by"] = pending.by
            if pending.content is not None:
                settled["content"] = pending.content      # a form's values (engine/integrations/mcp_client_features.py)
        if request_id in self._unanswered:
            self._unanswered.discard(request_id)
            answered, settled["by"] = False, "stopped"
        settled.update(answered=answered, decision=decision)

        if decision == ALLOW_ALWAYS and not always_ask:
            self._chat_grants.setdefault(conversation_id, set()).add(tool_name)
        if decision == ALLOW_SCOPE and offered_scope:
            self._scope_grants.setdefault(conversation_id, set()).add((tool_name, offered_scope))
        if decision == ALLOW_FOLDER and offered_folder:
            try:
                on_folder_grant()
            except Exception as exc:                   # the call is allowed anyway: only the rule is missing
                logger.warning("Folder rule not saved: %s", exc)
        if decision in GRANT_DECISIONS and note is not None and not always_ask:
            self._grant(conversation_id, note, GRANT_DECISIONS[decision])
        await emit(stream_events.permission_resolved(request_id, decision))
        allowed = decision in ALLOWING_DECISIONS
        if allowed:
            self._approve(key, note)
        return allowed

    # ------------------------------------------------------------------ #
    # Impact-based authorization
    # ------------------------------------------------------------------ #

    def note_impact(self, conversation_id: str, tool_name: str, arguments: dict, note: ImpactNote) -> None:
        """The impact of a call about to be requested (left by the path rules step)."""
        self._impact_notes[self._deferral_key(conversation_id, tool_name, arguments)] = note

    def take_approval(self, conversation_id: str, tool_name: str, arguments: dict) -> ImpactNote | None:
        """What was approved for this call (once): the tool opens exactly that in its sandbox. None = nothing noted."""
        return self._approvals.pop(self._deferral_key(conversation_id, tool_name, arguments), None)

    def _approve(self, key: tuple[str, str, str], note: ImpactNote | None, settled: dict | None = None,
                 by: str = "") -> bool:
        """
        Records what was approved (and, in `settled`, what approved it without a dialog). Without a note (a caller that
        skipped the path rules step) the approval covers the call as written: the tool computes its impact itself
        (impact=None) and the sandbox opens it.
        """
        if settled is not None and by:
            settled["by"] = by
        note = note if note is not None else ImpactNote(categories={}, summary={}, impact=None)
        note.approved = True
        self._approvals[key] = note
        if len(self._approvals) > 500:                 # calls approved but never run (e.g. stopped turns)
            self._approvals.pop(next(iter(self._approvals)))
        return True

    def _uncovered(self, conversation_id: str, note: ImpactNote) -> dict[str, list[str]]:
        try:
            return self.grants.uncovered(note.categories, user_id=note.user_id, conversation_id=conversation_id,
                                         project_key=note.project_key, command_key=note.command_key)
        except Exception as exc:                       # a broken grant store must not open everything
            logger.warning("Grant check failed: %s", exc)
            return dict(note.categories)

    @staticmethod
    def _offered_grants(note: ImpactNote) -> list[str]:
        if not note.categories:
            return []
        offered = [ALLOW_COMMAND, ALLOW_TURN, ALLOW_HOUR]
        if note.project_key:
            offered.append(ALLOW_PROJECT)
        return offered

    def _grant(self, conversation_id: str, note: ImpactNote, kind: str) -> None:
        if not note.categories:
            return
        label = ", ".join(f"{category}: {', '.join(targets[:3])}" for category, targets in sorted(note.categories.items()))
        try:
            self.grants.add(kind, note.categories, user_id=note.user_id, conversation_id=conversation_id,
                            project_key=note.project_key, label=label, command_key=note.command_key,
                            project_days=note.project_days)
        except Exception as exc:                       # the call is allowed anyway: only the grant is missing
            logger.warning("Grant not saved: %s", exc)

    def begin_turn(self, conversation_id: str) -> None:
        """A new turn: the "this command" / "this turn" grants of the chat end."""
        self.grants.begin_turn(conversation_id)
        self.answers.seen(conversation_id)

    def project_network_granted(self, context) -> bool:
        """A "for this project" grant of unrestricted network: tests and scripts of the project get the network."""
        from engine.security.permissions.path_rules import project_key_for

        key = project_key_for(context)
        if not key:
            return False
        for grant in self.grants.active(context.user_id):
            if grant.kind == KIND_PROJECT and grant.project_key == key and "*" in grant.categories.get("network", []):
                return True
        return False

    # ------------------------------------------------------------------ #
    # Destructive actions
    # ------------------------------------------------------------------ #

    @staticmethod
    def _deferral_key(conversation_id: str, tool_name: str, arguments: dict) -> tuple[str, str, str]:
        try:
            text = json.dumps(arguments, sort_keys=True, default=str)
        except (TypeError, ValueError):
            text = repr(arguments)
        return conversation_id, tool_name, text

    def _defer_to_guard(self, conversation_id: str, tool_name: str, arguments: dict) -> bool:
        """A guarded tool whose call looks destructive: its own guard will ask (with the preview) right before running."""
        from engine.security.guards.destructive_guard import is_candidate

        if not is_candidate(tool_name, arguments):
            return False
        self._remember_deferral(self._deferral_key(conversation_id, tool_name, arguments))
        return True

    def _remember_deferral(self, key: tuple[str, str, str]) -> None:
        self._deferred[key] = None
        self._deferred.move_to_end(key)
        while len(self._deferred) > MAX_DEFERRED:
            self._deferred.popitem(last=False)

    def take_deferred(self, conversation_id: str, tool_name: str, arguments: dict) -> bool:
        """True (once) when the normal dialog of this call was left to the destructive guard."""
        key = self._deferral_key(conversation_id, tool_name, arguments)
        if key in self._deferred:
            del self._deferred[key]
            return True
        return False

    async def confirm_destructive(self, conversation_id: str, tool_name: str, arguments: dict, summary: str,
                                  preview: dict, emit: EventEmitter) -> str:
        """
        Always asks, with the preview of what would be lost: full access, "always allow" and path rules do not apply.
        Returns CONFIRMED only for the explicit CONFIRM_DESTRUCTIVE decision; DENIED for a refusal (or no answer);
        NOT_CONFIRMABLE when something answered automatically (automations, bridges, old clients).
        """
        if self.away.busy and self.away.hold(self._deferral_key(conversation_id, tool_name, arguments), held_item(
                tool_name, arguments, summary, preview.get("warning", ""), destructive=True)):
            return DENIED                              # SG-9: held for the user's return (asked again then)
        request_id = new_id()
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = PendingRequest(request_id, conversation_id, tool_name, future)
        warning = preview.get("warning", "")
        event = stream_events.permission_request(request_id, tool_name, arguments, summary, warning)
        event.data["destructive"] = {key: value for key, value in preview.items() if not key.startswith("warning")}
        await emit(event)
        try:
            decision = await self.answers.answer(future, conversation_id, tool_name, PERMISSION_TIMEOUT_S) or DENY
        finally:
            self._pending.pop(request_id, None)
            self._unanswered.discard(request_id)       # a refusal either way: nothing to keep
        outcome = CONFIRMED if decision == CONFIRM_DESTRUCTIVE else DENIED if decision == DENY else NOT_CONFIRMABLE
        key = self._deferral_key(conversation_id, tool_name, arguments)
        note = self._impact_notes.pop(key, None)
        if outcome == CONFIRMED:
            self._approve(key, note)                   # the confirmed preview included the command and its impact
        else:
            self._approvals.pop(key, None)
        await emit(stream_events.permission_resolved(request_id, CONFIRM_DESTRUCTIVE if outcome == CONFIRMED else DENY))
        logger.info("Destructive action %s: %s (%s)", outcome, tool_name, decision)
        return outcome

    def waiting(self, conversation_id: str) -> list[PendingRequest]:   # a chat's open dialogs (code-mode clock)
        return [p for p in list(self._pending.values()) if p.conversation_id == conversation_id and not p.future.done()]

    def conversation_of(self, request_id: str) -> str | None:   # the chat of a pending request (who may decide it)
        return getattr(self._pending.get(request_id), "conversation_id", None)

    def resolve(self, request_id: str, decision: str, by: str = "user", content: dict | None = None) -> bool:
        """
        Called by the API when the user (or an SDK script's callback, by="script") chooses. False: no request.
        content: the values of the form the dialog showed (an MCP elicitation), given back in request()'s report.
        """
        if decision not in VALID_DECISIONS:
            raise ValueError(msg("Invalid decision: {decision}", decision=decision))
        pending = self._pending.get(request_id)
        if not pending or pending.future.done():
            return False
        pending.by = by if by in RESOLVERS else "user"
        pending.content = content if isinstance(content, dict) else None
        pending.future.set_result(decision)
        return True

    def refuse_unanswerable(self, request_id: str) -> bool:
        """
        Denies a request that nobody can answer (an agent asked over MCP): like a stopped chat, the refusal counts for
        this call only (request(report=...) says answered=False, so nothing remembers it as the user's choice).
        """
        pending = self._pending.get(request_id)
        if not pending or pending.future.done():
            return False
        self._unanswered.add(request_id)
        pending.future.set_result(DENY)
        return True

    def cancel_conversation(self, conversation_id: str) -> None:
        """Denies every pending request of a chat (e.g. when the user stops the answer)."""
        for pending in self.waiting(conversation_id):
            self._unanswered.add(pending.request_id)
            pending.future.set_result(DENY)
