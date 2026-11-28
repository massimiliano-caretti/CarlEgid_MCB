"""
Pinned MCP tool definitions (2026-11-28, security review gap #2: the "rug pull" of Cursor's MCPoison CVE-2025-54136
and the tool poisoning mcp-scan looks for).

A connected server may change a tool after the owner approved it (notifications/tools/list_changed, or a new
version of the server): the same name, another description or schema telling the model to do something else. Every
tool's definition gets a fingerprint (SHA-256 of its name, title, description, input and output schema and
annotations, canonical JSON):

  - first seen: pinned as it is (the owner added the connector: trust on first use, as mcp-scan);
  - same fingerprint later: nothing changes;
  - another fingerprint: the tool is CHANGED. Every call asks, even with full access or "always allow", and the
    dialog says the definition changed; the owner's OK pins the new one (McpTool.run after the approval).

A description that reads like instructions aimed at the model (injection_guard.suspicious_phrases) is POISONED:
every call asks with that warning, pinned or not. Pins live in <data_dir>/mcp_pins.json (0600, atomic writes), per
connector; removing a connector forgets its pins. Off: integrations.mcp_bridge.pin_tools false (every tool as before).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PINS_FILE = "mcp_pins.json"
_LOCK = threading.Lock()
CHANGED, POISONED, PINNED, NEW = "changed", "poisoned", "pinned", "new"


def fingerprint(definition: Any) -> str:
    """SHA-256 of the parts of a tool definition that tell the model what the tool does."""
    def part(*names: str) -> Any:
        for name in names:
            value = getattr(definition, name, None) if not isinstance(definition, dict) else definition.get(name)
            if value is not None:
                return value.to_mcp() if hasattr(value, "to_mcp") else (
                    value.model_dump(exclude_none=True) if hasattr(value, "model_dump") else value)
        return None
    payload = {"name": part("name"), "title": part("title"), "description": part("description") or "",
               "input": part("input_schema", "inputSchema") or {}, "output": part("output_schema", "outputSchema"),
               "annotations": part("annotations")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def poisoned(description: str) -> list[str]:
    """The phrases of a description that read like instructions to the model ([] = none)."""
    from engine.security.guards.injection_guard import suspicious_phrases
    return suspicious_phrases(description or "")


class PinStore:
    def __init__(self, data_dir: Path | str):
        self.file = Path(data_dir) / PINS_FILE

    def load(self) -> dict[str, dict[str, str]]:
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, pins: dict[str, dict[str, str]]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{self.file.name}.", dir=self.file.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(pins, handle, indent=1, sort_keys=True)
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.file)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def check(self, server: str, tools: list[tuple[str, str]]) -> dict[str, str]:
        """{tool: new | pinned | changed} for (name, fingerprint) pairs; the new ones are pinned now."""
        with _LOCK:
            pins = self.load()
            known = pins.setdefault(server, {})
            states, added = {}, False
            for name, value in tools:
                if name not in known:
                    known[name], states[name], added = value, NEW, True
                else:
                    states[name] = PINNED if known[name] == value else CHANGED
            if added:
                self._save(pins)
        for name, state in states.items():
            if state == CHANGED:
                logger.warning("MCP server %s: the definition of %s changed since it was approved", server, name)
        return states

    def pin(self, server: str, name: str, value: str) -> None:
        """The owner approved the changed definition: it becomes the pinned one."""
        with _LOCK:
            pins = self.load()
            pins.setdefault(server, {})[name] = value
            self._save(pins)

    def forget(self, server: str) -> None:
        with _LOCK:
            pins = self.load()
            if pins.pop(server, None) is not None:
                self._save(pins)


__all__ = ["CHANGED", "NEW", "PINNED", "POISONED", "PinStore", "fingerprint", "poisoned"]
