"""
The installed rule hooks (data/rule_hooks.json, small; one lock per process), each tied to the feedback memory of its
rule. Read once, then served from memory: what a turn asks for (the guards' permission rules, the checks, the commands
of a user) is compiled when the hooks change and looked up per call in a dict, so a user with no hook costs one lookup.

A record: id, user_id, memory_id, rule (the rule's text when installed), spec (spec.py, validated when read), enabled,
project_root (a project-scoped rule acts only in that project's chats), created_at, fired (how many times it acted),
last_fired_at.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.ids import new_id
from engine.core.service_views import MemoryKnowledge
from engine.memory.rule_hooks.spec import KIND_CHECK, KIND_GUARD, KIND_RUN, HookSpec, spec_from
from engine.security.permissions.permission_rules import LEARNED_SOURCE, parse_rule

logger = logging.getLogger(__name__)

FILE_NAME = "rule_hooks.json"
MAX_HOOKS_PER_USER = 100
SOURCE_RULE_CHARS = 80


@dataclass
class _Compiled:
    """One user's enabled hooks, ready for the calls of a turn."""
    rules: list[tuple[Any, str]] = field(default_factory=list)          # (permission Rule, project_root)
    checks: list[tuple[HookSpec, dict, str]] = field(default_factory=list)   # (spec, record, project_root)
    runs: list[tuple[HookSpec, dict, str]] = field(default_factory=list)


def _root(path: str | None) -> str:
    try:
        return os.path.realpath(path) if path else ""
    except (OSError, ValueError):
        return str(path or "")


class RuleHookStore:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._records: dict[str, dict] = self._load()
        self._compiled: dict[str | None, _Compiled] = {}
        self._owners: dict[tuple[str, str], str] = {}                   # (rule text, source) -> hook id
        self._rebuild()

    # ------------------------------------------------------------------ storage
    def _load(self) -> dict[str, dict]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("Rule hooks not read (%s): none applies until they are saved again", exc)
            return {}
        hooks = data.get("hooks") if isinstance(data, dict) else None
        return {str(key): value for key, value in (hooks or {}).items() if isinstance(value, dict)}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"hooks": self._records}, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self._path)

    def _rebuild(self) -> None:
        """The per-user lookups of the enabled hooks (a record whose spec is not valid is ignored)."""
        compiled: dict[str | None, _Compiled] = {}
        owners: dict[tuple[str, str], str] = {}
        for record in self._records.values():
            spec = spec_from(record.get("spec"))
            if spec is None or not record.get("enabled", True):
                continue
            entry = compiled.setdefault(record.get("user_id"), _Compiled())
            root = _root(record.get("project_root"))
            if spec.kind == KIND_GUARD:
                source = f'{LEARNED_SOURCE} "{" ".join(str(record.get("rule") or "").split())[:SOURCE_RULE_CHARS]}"'
                for text in spec.rules:
                    rule = parse_rule(text, spec.effect, source)
                    if rule is not None:
                        entry.rules.append((rule, root))
                        owners[(rule.text, rule.source)] = record["id"]
            elif spec.kind == KIND_CHECK:
                entry.checks.append((spec, record, root))
            elif spec.kind == KIND_RUN and spec.command:
                entry.runs.append((spec, record, root))
        self._compiled, self._owners = compiled, owners

    # ------------------------------------------------------------------ what a turn reads
    def _in_scope(self, root: str, project_root: str | None) -> bool:
        return not root or (bool(project_root) and _root(project_root) == root)

    def permission_rules(self, user_id: str | None, project_root: str | None) -> list:
        entry = self._compiled.get(user_id)
        if entry is None or not entry.rules:
            return []
        return [rule for rule, root in entry.rules if self._in_scope(root, project_root)]

    def active(self, user_id: str | None, kind: str, project_root: str | None) -> list[tuple[HookSpec, dict]]:
        """The enabled check / run hooks of a user in this chat's project."""
        entry = self._compiled.get(user_id)
        if entry is None:
            return []
        found = entry.checks if kind == KIND_CHECK else entry.runs if kind == KIND_RUN else []
        return [(spec, record) for spec, record, root in found if self._in_scope(root, project_root)]

    def owner_of(self, rule: Any) -> str | None:
        """The hook a permission rule of a turn came from (None: not a learned rule)."""
        return self._owners.get((getattr(rule, "text", ""), getattr(rule, "source", "")))

    # ------------------------------------------------------------------ the panel and the offers
    def list(self, user_id: str | None) -> list[dict]:
        found = [dict(record) for record in self._records.values() if record.get("user_id") == user_id]
        return sorted(found, key=lambda record: -float(record.get("created_at") or 0))

    def get(self, hook_id: str) -> dict | None:
        record = self._records.get(str(hook_id or ""))
        return dict(record) if record else None

    def for_memory(self, user_id: str | None, memory_id: str) -> dict | None:
        return next((dict(record) for record in self._records.values()
                     if record.get("user_id") == user_id and record.get("memory_id") == memory_id), None)

    def add(self, user_id: str | None, memory_id: str, rule: str, spec: HookSpec, project_root: str = "") -> dict:
        record = {"id": new_id(), "user_id": user_id, "memory_id": memory_id, "rule": " ".join(rule.split())[:300],
                  "spec": spec.public(), "enabled": True, "project_root": project_root or "",
                  "created_at": time.time(), "fired": 0, "last_fired_at": None}
        with self._lock:
            mine = [r for r in self._records.values() if r.get("user_id") == user_id]
            if len(mine) >= MAX_HOOKS_PER_USER:
                raise ValueError("too many rule hooks")
            for old in [r for r in mine if r.get("memory_id") == memory_id]:   # one hook per rule: the new one wins
                self._records.pop(old["id"], None)
            self._records[record["id"]] = record
            self._save()
            self._rebuild()
        return dict(record)

    def set_enabled(self, hook_id: str, enabled: bool) -> dict | None:
        with self._lock:
            record = self._records.get(str(hook_id or ""))
            if record is None:
                return None
            record["enabled"] = bool(enabled)
            self._save()
            self._rebuild()
            return dict(record)

    def remove(self, hook_id: str) -> bool:
        with self._lock:
            if self._records.pop(str(hook_id or ""), None) is None:
                return False
            self._save()
            self._rebuild()
            return True

    def remove_for_memory(self, memory_id: str) -> int:
        """The hooks of a deleted rule go with it."""
        with self._lock:
            gone = [key for key, record in self._records.items() if record.get("memory_id") == memory_id]
            for key in gone:
                self._records.pop(key, None)
            if gone:
                self._save()
                self._rebuild()
            return len(gone)

    def fired(self, hook_id: str) -> None:
        """The hook acted (blocked, asked, found a problem, ran its command): when and how many times."""
        with self._lock:
            record = self._records.get(str(hook_id or ""))
            if record is None:
                return
            record["fired"] = int(record.get("fired") or 0) + 1
            record["last_fired_at"] = time.time()
            try:
                self._save()
            except OSError as exc:                       # a counter: never breaks the call that fired it
                logger.warning("Rule hook firing not saved: %s", exc)


# data folder -> its store: a read-only service view (an isolated run's proxy) finds the same one
_stores: dict[str, RuleHookStore] = {}


def rule_hook_store(services: MemoryKnowledge) -> RuleHookStore:
    """The store of the engine (created on first use, kept on the services)."""
    store = getattr(services, "rule_hooks", None)
    if store is None:
        path = services.settings.paths.data_dir / FILE_NAME
        store = _stores.get(str(path))
        if store is None:
            store = _stores[str(path)] = RuleHookStore(path)
        try:
            services.rule_hooks = store
        except AttributeError:                           # read-only service views (tests, isolated runs)
            pass
    return store
