"""
One turn's dialect over the tools the turn offers: what the model sees and how its calls come back.

CarlEgid keeps ONE canonical form of every call and result (its own tool names and arguments, its own result texts):
the transcript, the database, the interface, the permission path and every name-keyed part of the loop see only that.
The dialect is a view at the wire:

  definitions(tools)   the tool list sent to the model: each CarlEgid tool with a standard counterpart is replaced by
                       the standard tool (once, at the place of its first target), the CarlEgid-specific tools follow
                       unchanged (dual system) or are left out ("standard only": the harness's default set alone). A
                       standard tool appears only when a CarlEgid tool it runs through is offered in this turn, so
                       plan mode, the computer access, a custom agent's allowlist... restrict it exactly as before.
  inbound(call)        a call of the model by a standard name becomes the CarlEgid call (name and arguments), BEFORE
                       anything reads it (argument check, permissions, hooks, the tool itself)
  outbound(messages)   the history about to be sent: the stored calls shown with the standard names and arguments,
                       their results in the harness's text shape (deterministic: the same history renders the same
                       bytes at every step, so the prompt cache holds)
  rewrite(text)        CarlEgid's prompt, notes and error texts with the standard names ("read_file" -> "read") and
                       the harness's parameter words
  framing(cwd)         the harness-style head of the system prompt (preamble, tools, rules, working folder)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from engine.tools.dialects.base import Dialect, StandardTool
from engine.tools.dialects.carlegid_results import is_error
from engine.tools.framework.definition import ToolDefinition, function_tool

MAX_RENDERED = 512                                    # rendered results kept by one view (one turn's tool set)


@dataclass
class DialectView:
    dialect: Dialect
    offered: frozenset                                # the CarlEgid tools offered in this turn
    standard_only: bool = False
    _words: re.Pattern | None = field(default=None, repr=False)
    _replacements: dict = field(default_factory=dict, repr=False)
    _rendered: dict = field(default_factory=dict, repr=False)

    # ------------------------------------------------------------------ the tool list

    def active(self) -> list[StandardTool]:
        """The standard tools of this turn (in the harness's order)."""
        return [tool for tool in self.dialect.tools if (tool.default or not self.standard_only)
                and (not tool.targets or any(target in self.offered for target in tool.targets))]

    def definitions(self, tools: Iterable[Any]) -> list[ToolDefinition]:
        """The definitions the model sees (module docstring)."""
        return [item.definition if isinstance(item, StandardTool) else item.definition() for item in self._listed(tools)]

    def schemas(self, tools: Iterable[Any]) -> list[dict]:
        """The function-calling list (a CarlEgid tool's own schema() unchanged: byte-identical where not replaced)."""
        return [function_tool(item.definition) if isinstance(item, StandardTool) else item.schema()
                for item in self._listed(tools)]

    def _listed(self, tools: Iterable[Any]) -> list[Any]:
        active = {tool.name: tool for tool in self.active()}
        listed: list[Any] = []
        placed: set[str] = set()
        for tool in tools:
            standard = self.dialect.by_target.get(tool.name)
            if standard is not None:
                if standard.name in active and standard.name not in placed:
                    placed.add(standard.name)
                    listed.append(standard)
            elif not self.standard_only:
                listed.append(tool)
        return listed + [tool for tool in active.values() if not tool.targets]   # answered by the loop: last

    def known_names(self, tools: dict) -> set[str]:
        """Names a call written in the text may use: the standard ones and every CarlEgid tool of the turn."""
        return {tool.name for tool in self.active()} | set(tools)

    def known_schemas(self, tools: dict) -> dict:
        return {**{name: tool.definition().input_schema for name, tool in tools.items()},
                **{tool.name: tool.definition.input_schema for tool in self.active()}}

    # ------------------------------------------------------------------ calls in, history out

    def inbound(self, call: dict) -> bool:
        """The call in CarlEgid's form when it uses a standard name (in place); True when it was translated."""
        standard = self.dialect.by_name.get(call.get("name"))
        if standard is None or not standard.targets or call.get("name") in self.offered:
            return False
        arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        call["name"], call["arguments"] = standard.to_carlegid(arguments, self.offered)
        return True

    def outbound(self, messages: list[dict]) -> list[dict]:
        """The history in the harness's form (new dicts where something changed; the input is never written)."""
        shown: list[dict] = []
        pending: list[tuple[str, dict]] = []
        for message in messages:
            role = message.get("role")
            if role == "assistant" and message.get("tool_calls"):
                calls = [self._call_out(call) for call in message["tool_calls"]]
                pending = [((call.get("function") or {}).get("name"), (call.get("function") or {}).get("arguments"))
                           for call in message["tool_calls"]]
                shown.append({**message, "tool_calls": calls})
            elif role == "tool":
                name, arguments = pending.pop(0) if pending else (message.get("tool_name"), {})
                shown.append(self._result_out(message, name or message.get("tool_name") or "", arguments))
            else:
                shown.append(message)
        return shown

    def _call_out(self, call: dict) -> dict:
        function = call.get("function") or {}
        standard = self.dialect.by_target.get(function.get("name"))
        if standard is None:
            return call
        arguments = function.get("arguments") if isinstance(function.get("arguments"), dict) else {}
        return {**call, "function": {**function, "name": standard.name,
                                     "arguments": standard.to_dialect(function["name"], arguments)}}

    def _result_out(self, message: dict, name: str, arguments: Any) -> dict:
        content = str(message.get("content") or "")
        standard = self.dialect.by_target.get(name)
        if is_error(content):
            text = self.rewrite(content)
        elif standard is not None:
            arguments = arguments if isinstance(arguments, dict) else {}
            key = (name, content, tuple((k, v) for k, v in arguments.items() if isinstance(v, (str, int, float))))
            text = self._rendered.get(key)
            if text is None:                          # each result rendered once per turn, not at every step
                text = standard.render(name, arguments, content)
                if len(self._rendered) >= MAX_RENDERED:
                    self._rendered.clear()
                self._rendered[key] = text
        else:
            return message
        renamed = {"tool_name": standard.name} if standard is not None and message.get("tool_name") else {}
        return {**message, "content": text, **renamed}

    # ------------------------------------------------------------------ texts

    def rewrite(self, text: str) -> str:
        """The text with the standard tool names and the harness's parameter words."""
        if not text:
            return text
        if self._words is None:                       # built once per view (the words of its active tools)
            active = {tool.name for tool in self.active()}
            self._replacements = {**dict(self.dialect.vocabulary),
                                  **{old: new for old, new in self.dialect.tool_words() if new in active}}
            self._words = re.compile(r"\b(" + "|".join(sorted(map(re.escape, self._replacements), key=len,
                                                               reverse=True)) + r")\b")
        if not self._replacements:
            return text
        renamed = self._words.sub(lambda match: self._replacements[match.group(1)], text)
        return _DOUBLED.sub(r"\1", renamed) if renamed != text else text

    def framing(self, cwd: str = "") -> str:
        """The harness-style head of the system prompt."""
        active = self.active()
        names = {tool.name for tool in active}
        tools = "\n".join(f"- {tool.name}: {tool.snippet}" for tool in active if tool.snippet) or "(none)"
        rules: list[str] = []
        if self.dialect.shell_tool in names and self.dialect.search_tools \
                and not names & set(self.dialect.search_tools) and self.dialect.shell_search_rule:
            rules.append(self.dialect.shell_search_rule)
        for tool in active:
            rules += [rule for rule in tool.guidelines if rule not in rules]
        rules += [rule for rule in self.dialect.rules if rule not in rules]
        sections = [self.dialect.preamble, f"<tools>\n{tools}\n\nOther tools may be offered as well.\n</tools>"]
        if rules:
            sections.append("<rules>\n" + "\n".join(f"- {rule}" for rule in rules) + "\n</rules>")
        if cwd:
            sections.append(f"<cwd>\n{str(cwd).replace(chr(92), '/')}\n</cwd>")
        return "\n\n".join(sections)


# "edit / edit", "edit or edit" after two CarlEgid names became one standard name
_DOUBLED = re.compile(r"\b(\w+)(?:(?: / |, | or | and )\1\b)+")
