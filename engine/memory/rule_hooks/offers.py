"""
A saved rule offered as an automatic check, and the user's answer (the same proposal cards as the rules:
engine/memory/proposals.py, kind "rule_hook"). Nothing is ever installed silently:

  offer()        a rule just saved ("from now on...", a rule proposal confirmed) or picked in the memory panel: when it
                 compiles (compiler.py) a pending card "Make this rule an automatic check?" says what the hook would
                 enforce; a rule already enforced, or one that stays a sentence, gets no card
  install()      the card's "Make it a check": the hook is stored (store.py) and acts from the next call. A "run" hook
                 needs a command the user typed or confirmed verbatim (the card's field), never one of the model's,
                 and only a user with access to this computer may install one
  rule_states()  the memory panel: for every rule of the user, its hook (what it enforces, fired when, on / off), or
                 what it would enforce, or why it stays a sentence
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace

from engine.core.service_views import ChatMemory, MemoryKnowledge, ToolCatalogue
from engine.memory.rule_hooks.compiler import Compilation, compile_rule
from engine.memory.rule_hooks.spec import KIND_RUN, MAX_COMMAND, spec_from
from engine.memory.rule_hooks.store import rule_hook_store

logger = logging.getLogger(__name__)

KIND_RULE_HOOK = "rule_hook"
USER_WORDS = re.compile(r'^User\'s words: "(.*)"\s*$', re.MULTILINE)
PROJECT_SCOPE = re.compile(r"^Scope: project .*\((/[^()\n]*)\)\s*$", re.MULTILINE)


class RuleHookError(ValueError):
    """Error to show to the user (created with msg())."""


def is_rule_hook(proposal: dict | None) -> bool:
    return bool(proposal) and proposal.get("kind") == KIND_RULE_HOOK


def tool_names(services: ToolCatalogue) -> frozenset[str]:
    """The names of the registered tools (a rule may name one: "never use web_search")."""
    registry = getattr(services, "tools", None)
    try:
        return frozenset(tool.name for tool in registry.all()) if registry is not None else frozenset()
    except Exception as exc:                              # a help: the rule's words still compile
        logger.debug("Tool names not read for the rule compiler: %s", exc)
        return frozenset()


def compile_memory(memory: dict, names: frozenset[str] = frozenset()) -> Compilation:
    """A feedback memory compiled: the user's own words kept in it first, then its rule."""
    words = USER_WORDS.search(str(memory.get("content") or ""))
    return compile_rule(rule_text(memory), words.group(1) if words else "", names)


def rule_text(memory: dict) -> str:
    """The rule of a feedback memory without its "[project X] " label."""
    description = str(memory.get("description") or "")
    return description.split("] ", 1)[-1] if description.startswith("[project ") else description


# --------------------------------------------------------------------------- #
# The offer
# --------------------------------------------------------------------------- #

def offer(services: ChatMemory, memory: dict | None, user_id: str | None, conversation_id: str | None,
          words: str = "") -> dict | None:
    """The pending "automatic check" card of a saved rule (None: it stays a sentence, or it is already enforced)."""
    from engine.memory.proposals import PENDING, proposal_store

    from engine.memory.long_term_memory.helpers import unverified_document

    if not memory or memory.get("type") not in (None, "feedback") or unverified_document(memory):
        return None                                  # SR26-32: a rule read in a document waits for the user's confirm
    names = tool_names(services)
    compiled = compile_rule(rule_text(memory), words, names) if words else compile_memory(memory, names)
    if compiled.spec is None or rule_hook_store(services).for_memory(user_id, memory["id"]) is not None:
        return None
    store = proposal_store(services)
    pending = next((proposal for proposal in store.list(user_id, PENDING, KIND_RULE_HOOK)
                    if proposal.get("memory_id") == memory["id"]), None)
    if pending is not None:
        return pending
    return store.create(KIND_RULE_HOOK, user_id, conversation_id, str(memory.get("description") or ""),
                        memory_id=memory["id"], spec=compiled.spec.public())


async def offer_after_rule(services: ChatMemory, memory_id: str | None, user_id: str | None, conversation_id: str,
                           words: str, emit) -> dict | None:
    """After a rule was saved in a turn: the card goes with the turn's answer (never raises)."""
    try:
        memory = services.long_term_memory.get(memory_id) if memory_id else None
        proposal = offer(services, memory, user_id, conversation_id, words)
        if proposal is not None:
            from engine.memory.proposals import attach_to_last_answer, proposal_card
            await attach_to_last_answer(services, conversation_id, proposal_card(proposal), emit)
        return proposal
    except Exception as exc:                              # a help: the rule is saved in any case
        logger.warning("Rule not offered as an automatic check: %s", exc)
        return None


# --------------------------------------------------------------------------- #
# The answer
# --------------------------------------------------------------------------- #

def install(services: MemoryKnowledge, proposal_id: str, user_id: str | None, command: str | None,
            restricted: bool) -> tuple[dict, dict]:
    """The card confirmed: (the proposal, the hook installed). command: what the user typed for a "run" hook."""
    from engine.core.i18n import msg
    from engine.memory.proposals import CONFIRMED, PENDING, proposal_store

    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if proposal is None or proposal.get("user_id") != user_id or not is_rule_hook(proposal):
        raise RuleHookError(msg("Proposal not found"))
    if proposal.get("status") != PENDING:
        raise RuleHookError(msg("This proposal is no longer pending ({status})", status=proposal.get("status")))
    spec = spec_from(proposal.get("spec"))
    memory = services.long_term_memory.get(str(proposal.get("memory_id") or ""))
    if spec is None or memory is None or memory.get("user_id") != user_id:
        raise RuleHookError(msg("This rule was removed meanwhile: nothing to keep"))
    if spec.kind == KIND_RUN:
        if restricted:
            raise RuleHookError(msg("This feature is reserved for the owner of CarlEgid"))
        typed = " ".join(str(command or "").split())[:MAX_COMMAND]
        spec = replace(spec, command=typed or spec.command)
        if not spec.command:
            raise RuleHookError(msg("Type the command to run"))
    scope = PROJECT_SCOPE.search(str(memory.get("content") or ""))
    if store.resolve(proposal_id, CONFIRMED) is None:      # double click / another tab: only one hook
        raise RuleHookError(msg("This proposal is no longer pending ({status})", status="confirmed"))
    hook = rule_hook_store(services).add(user_id, memory["id"], str(memory.get("description") or ""), spec,
                                         scope.group(1) if scope else "")
    updated = store.update(proposal_id, hook_id=hook["id"], spec=spec.public()) or proposal
    logger.info("Rule installed as an automatic check (%s, %s): %s", user_id or "guest", spec.kind, hook["rule"])
    return updated, hook


# --------------------------------------------------------------------------- #
# The memory panel
# --------------------------------------------------------------------------- #

def public_hook(record: dict) -> dict:
    return {key: record.get(key) for key in ("id", "memory_id", "rule", "spec", "enabled", "project_root",
                                            "created_at", "fired", "last_fired_at")}


def rule_states(services: ChatMemory, user_id: str | None) -> dict:
    """{hooks: the user's hooks, rules: [{memory_id, hook_id | spec | reason}]} for every feedback memory."""
    store = rule_hook_store(services)
    memories = [m for m in services.long_term_memory.list_all(user_id) if m.get("type") == "feedback"]
    alive = {memory["id"] for memory in memories}
    for record in store.list(user_id):                    # a rule deleted elsewhere takes its hook with it
        if record.get("memory_id") not in alive:
            store.remove(record["id"])
    names = tool_names(services)
    rules = []
    for memory in memories:
        hook = store.for_memory(user_id, memory["id"])
        if hook is not None:
            rules.append({"memory_id": memory["id"], "hook_id": hook["id"]})
            continue
        compiled = compile_memory(memory, names)
        rules.append({"memory_id": memory["id"], "spec": compiled.spec.public() if compiled.spec else None,
                      "reason": compiled.reason})
    return {"hooks": [public_hook(record) for record in store.list(user_id)], "rules": rules}
