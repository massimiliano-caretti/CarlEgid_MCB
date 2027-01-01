"""Response contracts of the learned rules' automatic checks (engine/api/routes/knowledge/rule_hooks.py, SG-5)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class RuleHook(Contract):
    """An installed hook of a rule (engine/memory/rule_hooks/offers.py public_hook)."""

    id: str
    memory_id: str
    rule: str
    spec: dict[str, Any]                   # what it enforces (engine/memory/rule_hooks/spec.py HookSpec)
    enabled: bool
    fired: int
    last_fired_at: float | None


class RuleHookStates(Contract):
    """The memory panel's view: the user's hooks and, for every rule, its hook, what it would enforce or why not."""

    hooks: list[RuleHook]
    rules: list[dict[str, Any]]            # {memory_id, hook_id} | {memory_id, spec, reason}
