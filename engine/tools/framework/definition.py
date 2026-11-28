"""
The canonical tool definition: ONE model, shaped like the MCP tool descriptor, for every tool CarlEgid has.

  ToolDefinition   what a tool IS for anyone outside its Python code, with exactly the fields of an MCP tool
                   (spec 2025-06-18 and later): name, title, description, input_schema (inputSchema), output_schema
                   (outputSchema), annotations. to_mcp() gives the MCP descriptor dict. Built by Tool.definition()
                   from the tool's declaration (class attributes `name`, `title`, `description`, `input_schema`,
                   `output_schema`, `annotations`); a dynamic tool sets the same attributes on its instance or
                   overrides definition() (the MCP bridge keeps the remote server's own descriptor).
  ToolAnnotations  the MCP behaviour hints (title, readOnlyHint, destructiveHint, idempotentHint, openWorldHint).
                   HINTS ONLY: nothing in CarlEgid trusts them for a decision; the permission path reads the real
                   operational metadata below. A tool may declare them; each hint it leaves unset comes from
                   derived_annotations(), which states only facts (readOnlyHint, openWorldHint for outward /
                   offline-only tools; destructiveHint and idempotentHint never derived).
  ToolOps          CarlEgid's operational metadata of a tool (group, plan-mode safety, path permission scopes,
                   parallel-writer class, keyword-only selection, owner-only, outward...), gathered in one read-only
                   snapshot by Tool.ops(). It is NOT part of the MCP descriptor and is never exported automatically.
                   Tools still DECLARE it as flat class attributes (read by the permission path); ToolOps is the one
                   structure for code that needs the whole picture (exporters, listings, audits).

Adapters (the ONLY places that turn a definition into a wire format):
  function_tool(definition)   the function-calling format of Ollama, llama.cpp's OpenAI-compatible server and the
                              OpenAI API: {"type": "function", "function": {name, description, parameters}} with
                              `parameters` = the input schema. Tool.schema() is this adapter applied to the tool.
  ToolDefinition.to_mcp()     the MCP descriptor (engine/integrations/mcp_server.py, `carlegid mcp-serve`).

Schema dialect: input and output schemas are JSON Schema objects (draft 2020-12 is the dialect the guard test checks,
tests/unit/tools/framework/test_tool_definitions.py); an input schema is always {"type": "object", ...}. Argument checks before
execution live in engine/tools/framework/arguments.py. See docs/TOOL_MODEL.md.

Immutability (AR-7): a ToolDefinition holds its schemas FROZEN (frozen_schema: read-only nested FrozenSchema /
FrozenList, frozen once per declared dict and reused), so editing an exported descriptor raises instead of changing
the tool's class or the next definition(). They are dict / list subclasses: json.dumps, jsonschema and isinstance
checks read them as the plain JSON they were (byte-identical output, no copy at the serialisation boundary);
copy.deepcopy / thawed() give plain mutable dicts. A deliberate variant (settings variants, the delegate_task agent
enum) builds a new dict; a declared schema dict is never written after import.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping


class FrozenSchema(dict):
    """A read-only JSON Schema object (a dict for every reader; every write raises TypeError)."""
    __slots__ = ()

    def _refuse(self, *args: Any, **kwargs: Any) -> Any:
        raise TypeError("a tool's exported schema is read-only: build a new dict (copy.deepcopy or thawed())")

    __setitem__ = __delitem__ = __ior__ = setdefault = update = pop = popitem = clear = _refuse  # type: ignore[assignment]

    def __copy__(self) -> dict[str, Any]:
        return dict(self)

    def __deepcopy__(self, memo: dict) -> dict[str, Any]:
        return thawed(self)

    def __reduce__(self) -> tuple:
        return dict, (thawed(self),)


class FrozenList(list):
    """A read-only JSON array inside a FrozenSchema (a list for every reader; every write raises TypeError)."""
    __slots__ = ()

    _refuse = FrozenSchema._refuse
    __setitem__ = __delitem__ = __iadd__ = __imul__ = append = extend = insert = remove = pop = clear = sort = \
        reverse = _refuse  # type: ignore[assignment]

    def __copy__(self) -> list[Any]:
        return list(self)

    def __deepcopy__(self, memo: dict) -> list[Any]:
        return thawed(self)

    def __reduce__(self) -> tuple:
        return list, (thawed(self),)


def freeze(value: Any) -> Any:
    """A deep read-only copy of a JSON value (mappings -> FrozenSchema, lists -> FrozenList; scalars as they are)."""
    if isinstance(value, FrozenSchema | FrozenList):
        return value
    if isinstance(value, Mapping):
        return FrozenSchema((key, freeze(item)) for key, item in value.items())
    if isinstance(value, list):
        return FrozenList(freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(freeze(item) for item in value)
    return value


def thawed(value: Any) -> Any:
    """A deep plain (mutable) copy of a JSON value, frozen or not."""
    if isinstance(value, Mapping):
        return {key: thawed(item) for key, item in value.items()}
    if isinstance(value, list):
        return [thawed(item) for item in value]
    if isinstance(value, tuple):
        return tuple(thawed(item) for item in value)
    return value


# declared schema dict (by identity) -> its frozen copy: each declaration is frozen once and the SAME frozen object
# comes back for every definition(), so the validator cache (validation._validator) is keyed by the frozen object
_FROZEN: dict[int, tuple[Any, FrozenSchema]] = {}
_FROZEN_MAX = 4096


def frozen_schema(schema: Mapping[str, Any] | None) -> FrozenSchema | None:
    """The read-only form of a schema, frozen once per declared dict (None stays None)."""
    if schema is None or isinstance(schema, FrozenSchema):
        return schema
    cached = _FROZEN.get(id(schema))
    if cached is not None and cached[0] is schema:
        return cached[1]
    frozen = freeze(schema)
    if len(_FROZEN) >= _FROZEN_MAX:
        _FROZEN.clear()
    _FROZEN[id(schema)] = (schema, frozen)
    return frozen


# MCP tool names: 1-128 characters, letters, digits, "_", "-", "." (spec 2025-11-25, "Tool names")
TOOL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
EMPTY_INPUT_SCHEMA: dict[str, Any] = freeze({"type": "object", "properties": {}, "required": []})


@dataclass(frozen=True)
class ToolAnnotations:
    """MCP tool annotations: untrusted behaviour hints for clients, never a substitute for CarlEgid's own checks."""
    title: str | None = None
    read_only_hint: bool | None = None
    destructive_hint: bool | None = None
    idempotent_hint: bool | None = None
    open_world_hint: bool | None = None

    def to_mcp(self) -> dict[str, Any]:
        """The MCP `annotations` object (only the hints that are set)."""
        pairs = (("title", self.title), ("readOnlyHint", self.read_only_hint),
                 ("destructiveHint", self.destructive_hint), ("idempotentHint", self.idempotent_hint),
                 ("openWorldHint", self.open_world_hint))
        return {key: value for key, value in pairs if value is not None}

    def over(self, fallback: "ToolAnnotations | None") -> "ToolAnnotations":
        """These hints, each one that is not set taken from `fallback` (a tool's declaration over the derived hints)."""
        if fallback is None:
            return self
        return ToolAnnotations(*(mine if mine is not None else theirs for mine, theirs in zip(
            (self.title, self.read_only_hint, self.destructive_hint, self.idempotent_hint, self.open_world_hint),
            (fallback.title, fallback.read_only_hint, fallback.destructive_hint, fallback.idempotent_hint,
             fallback.open_world_hint))))

    @classmethod
    def from_mcp(cls, data: Any) -> "ToolAnnotations | None":
        """
        Annotations read from an MCP descriptor (a dict, or the SDK's object with camelCase or snake_case fields);
        None when there are none. A value of the wrong type is dropped (a hint is never guessed).
        """
        if data is None:
            return None

        def read(*keys: str, kind: type = bool):
            for key in keys:
                value = data.get(key) if isinstance(data, Mapping) else getattr(data, key, None)
                if isinstance(value, kind):
                    return value
            return None

        annotations = cls(title=read("title", kind=str), read_only_hint=read("readOnlyHint", "read_only_hint"),
                          destructive_hint=read("destructiveHint", "destructive_hint"),
                          idempotent_hint=read("idempotentHint", "idempotent_hint"),
                          open_world_hint=read("openWorldHint", "open_world_hint"))
        return annotations if annotations.to_mcp() else None


@dataclass(frozen=True)
class ToolDefinition:
    """One tool as the outside world sees it (the MCP descriptor fields, nothing else; schemas frozen, AR-7)."""
    name: str
    description: str
    input_schema: Mapping[str, Any] = field(default_factory=lambda: EMPTY_INPUT_SCHEMA)
    title: str | None = None
    output_schema: Mapping[str, Any] | None = None
    annotations: ToolAnnotations | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_schema", frozen_schema(self.input_schema))
        object.__setattr__(self, "output_schema", frozen_schema(self.output_schema))

    def to_mcp(self) -> dict[str, Any]:
        """The MCP tool descriptor: name, title, description, inputSchema, outputSchema, annotations (unset omitted)."""
        descriptor: dict[str, Any] = {"name": self.name}
        if self.title:
            descriptor["title"] = self.title
        descriptor["description"] = str(self.description or "").strip()
        descriptor["inputSchema"] = self.input_schema
        if self.output_schema is not None:
            descriptor["outputSchema"] = self.output_schema
        hints = self.annotations.to_mcp() if self.annotations is not None else {}
        if hints:
            descriptor["annotations"] = hints
        return descriptor

    @classmethod
    def from_mcp(cls, data: Any, name: str = "", description: str = "") -> "ToolDefinition":
        """
        A definition read from an MCP descriptor (a dict or the MCP SDK's Tool object, snake_case or camelCase
        fields). `name` / `description` replace the remote ones (the bridge prefixes them); a missing or non-object
        input schema becomes {"type": "object", "properties": {}}.
        """
        def read(*keys: str):
            for key in keys:
                value = data.get(key) if isinstance(data, Mapping) else getattr(data, key, None)
                if value is not None:
                    return value
            return None

        schema = read("input_schema", "inputSchema")
        schema = dict(schema) if isinstance(schema, Mapping) else {}
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        output = read("output_schema", "outputSchema")
        title = read("title")
        return cls(name=name or str(read("name") or ""), description=description or str(read("description") or ""),
                   input_schema=schema, title=title if isinstance(title, str) and title else None,
                   output_schema=dict(output) if isinstance(output, Mapping) else None,
                   annotations=ToolAnnotations.from_mcp(read("annotations")))


@dataclass(frozen=True)
class ToolOps:
    """
    CarlEgid's operational metadata of one tool (see Tool in base.py for the meaning of each declaration). Pure data:
    the behaviour (target_paths, permission_plan, requires_confirmation...) stays in the Tool's methods.
    """
    group: str = "general"
    read_only: bool = False
    plan_safe: bool = False
    path_scope: str | None = None
    path_arguments: tuple[str, ...] = ("path",)
    default_path: str | None = None
    paths_from_process_cwd: bool = False
    repairs_read_paths: bool = False
    reads_external_files: bool = False
    keyword_only: bool = False
    owner_only: bool = False
    project_writes: str = ""          # resolved: PROJECT_EDITS / PROJECT_FILES / "" (base.project_writes_of)
    outward: bool = False             # sends data outward (git_push, forge_pr...): always a dialog
    offline_only: bool = False        # a domain tool that must never reach the network (DomainTool.offline_only)


def derived_annotations(ops: ToolOps) -> ToolAnnotations:
    """
    The MCP hints CarlEgid can state from a tool's operational metadata, only where that metadata is a real fact
    (a declared hint always wins: Tool.definition() puts the tool's own `annotations` over these):
      readOnlyHint     True for a read_only tool that writes no project files (project_writes "") and sends nothing
                       outward; False for every other tool (read_only is CarlEgid's own safety declaration)
      destructiveHint  never derived: a tool declares it (MCP's default for a non-read-only tool is true)
      idempotentHint   never derived
      openWorldHint    True for an outward tool (sends data off this computer), False for an offline_only domain
                       tool (DomainTool: never reaches the network); otherwise not stated (MCP's default: true).
                       The group (e.g. "web") is a category, not a fact about the network: it is not used
    """
    read_only = bool(ops.read_only) and not ops.project_writes and not ops.outward
    open_world = True if ops.outward else False if ops.offline_only else None
    return ToolAnnotations(read_only_hint=read_only, open_world_hint=open_world)


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")


def brief_description(text: str, limit: int, more: str = "") -> str:
    """
    A description shortened for a listing on a sentence boundary: the whole text when it fits; else the sentences
    that fit in `limit` (the first one alone may run to 1.5 x limit), else the words that fit plus "...". `more` (e.g.
    "details: find_tools") is added in parentheses when something was left out.
    """
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    ends = [match.start() for match in _SENTENCE_END.finditer(text)]
    fitting = [end for end in ends if end <= limit]
    if fitting:
        cut = text[:fitting[-1]]
    elif ends and ends[0] <= limit * 1.5:
        cut = text[:ends[0]]
    else:
        cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "..."
    return f"{cut} ({more})" if more else cut


def function_tool(definition: ToolDefinition) -> dict[str, Any]:
    """
    THE adapter to the function-calling wire format (Ollama, llama.cpp OpenAI-compatible server, OpenAI API): the
    input schema travels as `function.parameters`. Title, output schema and annotations are not part of that format.
    """
    return {"type": "function",
            "function": {"name": definition.name, "description": definition.description,
                         "parameters": definition.input_schema}}
