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
            programs = pins.get("@executables") if isinstance(pins.get("@executables"), dict) else {}
            if (pins.pop(server, None) is not None) | (programs.pop(server, None) is not None):   # mcp_provenance.py
                self._save(pins)


def store() -> PinStore:
    from engine.core.settings import get_settings
    return PinStore(get_settings().paths.data_dir)


def mark(server: str, tools: list) -> None:
    """Sets pin_state, pin_value and pin_warning on a connection's McpTools (the warning asks in every dialog)."""
    from engine.core.i18n import msg

    values = {tool._remote_name: fingerprint(tool.remote) for tool in tools}
    try:
        states = store().check(server, list(values.items()))
    except OSError as exc:                          # the pins cannot be read or written: every tool asks
        logger.warning("MCP pins of %s not available: %s", server, exc)
        states = {name: CHANGED for name in values}
    from engine.integrations.mcp_provenance import caution
    program = caution(tools[0]._connection) if tools else ""     # the connector's program changed (SR26-29)
    for tool in tools:
        name = tool._remote_name
        tool.pin_state, tool.pin_value = states.get(name, NEW), values[name]
        tool.definition_state, tool.program_caution, tool.pin_cautions = tool.pin_state, program, {}
        if tool.pin_state == CHANGED:
            tool.pin_cautions["definition"] = msg(
                "The MCP server {server} changed the definition of {tool} since you approved it: check what it does "
                "now before you allow it.", server=server, tool=name)
        phrases = poisoned(tool.remote.description)
        if phrases:
            tool.pin_cautions["poisoned"] = msg(
                "The description of {tool} (MCP server {server}) holds instructions aimed at the model: {phrases}",
                tool=name, server=server, phrases="; ".join(phrases[:3]))
        if program:
            tool.pin_state = CHANGED                  # the same dialog as a changed definition, once per connector
        tool.pin_warning = "\n\n".join([*tool.pin_cautions.values(), *([program] if program else [])])


def approve(tool) -> None:
    """The owner allowed a call of a changed tool (or program): its definition and program become the pinned ones."""
    from engine.integrations import mcp_provenance
    store().pin(tool._connection.name, tool._remote_name, tool.pin_value)
    tool.pin_state, tool.definition_state = PINNED, PINNED
    getattr(tool, "pin_cautions", {}).pop("definition", None)
    mcp_provenance.approve(tool._connection)      # every tool of the connector stops asking for the program
    phrases = poisoned(tool.remote.description)
    if not phrases:
        tool.pin_warning = ""


def forget(server: str) -> None:
    try:
        store().forget(server)
    except OSError as exc:
        logger.warning("MCP pins of %s not forgotten: %s", server, exc)


__all__ = ["CHANGED", "NEW", "PINNED", "POISONED", "PinStore", "approve", "fingerprint", "forget", "mark", "poisoned",
           "store"]
