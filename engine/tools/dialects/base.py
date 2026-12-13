"""
The model of a tool dialect: the tool names, input schemas, result texts and prompt framing of an open coding harness,
laid over CarlEgid's own tools (docs/TOOL_DIALECTS.md).

  StandardTool  one tool of a harness (no targets: a tool the loop itself answers, e.g. the lean mode's finish): its exact definition (name, description, input schema: the interface a model
                fine-tuned on that harness was trained on), the CarlEgid tools it runs through (`targets`, preferred
                first), and three pure functions:
                  to_carlegid(arguments, offered) -> (CarlEgid tool, its arguments)   a call of the model, translated
                  to_dialect(tool, arguments) -> the harness arguments                 a stored call, shown back
                  render(tool, arguments, output) -> the harness result text           a stored result, shown back
                A standard tool never executes anything itself: the call runs as the CarlEgid tool, through the loop's
                one path (argument check, plan mode, permissions, path rules, snapshots, sandbox, hooks, audit).
  Dialect       the standard tools of a harness, the words of its prompt (preamble, tool lines, rules), the CarlEgid
                words its texts use instead (vocabulary) and its thinking (pi-adapted was trained with thinking off).
  DialectView   one turn's dialect over the tools the turn offers (dialect_view.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from engine.tools.framework.definition import ToolDefinition

ToCarlEgid = Callable[[dict, frozenset], tuple[str, dict]]
ToDialect = Callable[[str, dict], dict]
Render = Callable[[str, dict, str], str]


def _same(tool: str, arguments: dict, output: str) -> str:
    return output


@dataclass(frozen=True)
class StandardTool:
    """One tool of a harness over the CarlEgid tools it runs through (module docstring)."""
    definition: ToolDefinition
    targets: tuple[str, ...]
    to_carlegid: ToCarlEgid
    to_dialect: ToDialect
    render: Render = _same
    snippet: str = ""                       # its line in the prompt's tool list
    guidelines: tuple[str, ...] = ()        # its rules in the prompt
    default: bool = True                    # in the harness's default active set (the "standard only" mode)

    @property
    def name(self) -> str:
        return self.definition.name


@dataclass(frozen=True)
class Dialect:
    """The standard tools and prompt words of one harness."""
    name: str
    tools: tuple[StandardTool, ...]
    preamble: str
    rules: tuple[str, ...] = ()             # closing rules of the prompt, after the tools' own guidelines
    shell_search_rule: str = ""             # the rule when a shell is offered but no search tool
    search_tools: tuple[str, ...] = ()      # the standard tools that make shell_search_rule unnecessary
    shell_tool: str = ""
    vocabulary: tuple[tuple[str, str], ...] = ()   # CarlEgid parameter words -> the harness's words (texts only)
    thinking: bool | None = None            # the harness's thinking (False: off); None = CarlEgid decides
    provisional: bool = False               # schemas read from the harness's documentation, not its sources
    framed: bool = True                     # its framing heads the system prompt (False: the prompt is its own)
    by_name: dict = field(default_factory=dict, compare=False, repr=False)
    by_target: dict = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        self.by_name.update({tool.name: tool for tool in self.tools})
        for tool in self.tools:
            for target in tool.targets:
                self.by_target.setdefault(target, tool)

    def tool_words(self) -> tuple[tuple[str, str], ...]:
        """CarlEgid tool names -> the standard names (every target of every standard tool)."""
        return tuple((target, tool.name) for tool in self.tools for target in tool.targets)
