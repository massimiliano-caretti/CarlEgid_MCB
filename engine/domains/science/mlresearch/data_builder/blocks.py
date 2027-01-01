"""
The block kinds of a recipe: each kind's fields (type, default, whether required), what value it gives the rows, which
of its fields are templates or expressions (the references the graph is built from) and whether its result is kept
in the block cache. validate.py checks a recipe against this table; executor.py runs it.

Value types a block gives (what a template may read from it):
  record  a seed row: its columns (known from the file's first rows)
  text    a string                        number  an int or a float
  list    a list of strings               json    an object of the block's JSON schema (its properties)
  judge   {score, reason}                 check   {ok, reason}
  none    nothing (a filter or a dedupe: they only drop rows)
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Field types
STR, TEMPLATE, EXPR, INT, NUMBER, BOOL, CHOICE = "str", "template", "expr", "int", "number", "bool", "choice"
VALUES, STR_LIST, NUMBER_LIST, SCHEMA, MAPPING, PATH = "values", "str_list", "number_list", "schema", "mapping", "path"

RECORD, TEXT, NUM, LIST, JSON, JUDGE, CHECK, NONE = "record", "text", "number", "list", "json", "judge", "check", "none"
FIELDS_OF = {JUDGE: ("score", "reason"), CHECK: ("ok", "reason")}
MAX_TOKENS = 32_768


@dataclass(frozen=True)
class Field:
    type: str
    required: bool = False
    default: object = None
    choices: tuple = ()
    low: float | None = None              # bounds of a number
    high: float | None = None


@dataclass(frozen=True)
class Kind:
    name: str
    group: str                            # seed | sampler | template | model | check | filter | tool
    output: str
    fields: dict[str, Field] = field(default_factory=dict)
    cached: bool = False                  # its result is kept in the block cache (model calls, checks, tool calls)
    ordered: bool = False                 # rows pass it in their index order (a dedupe compares with earlier rows)

    def references(self) -> list[str]:
        """The fields that read other blocks (templates, expressions, mappings of templates)."""
        return [name for name, spec in self.fields.items() if spec.type in (TEMPLATE, EXPR, MAPPING)]


# --------------------------------------------------------------------------- #
# Fields shared by the model blocks
# --------------------------------------------------------------------------- #

def _model_fields(**extra: Field) -> dict[str, Field]:
    return {"prompt": Field(TEMPLATE, required=True), "system": Field(TEMPLATE, default=""),
            "model": Field(STR, default=""), "temperature": Field(NUMBER, default=0.7, low=0.0, high=2.0),
            "max_tokens": Field(INT, default=512, low=1, high=MAX_TOKENS), **extra}


def _check_fields(**extra: Field) -> dict[str, Field]:
    return {"of": Field(EXPR, required=True), "drop_failed": Field(BOOL, default=True), **extra}


# --------------------------------------------------------------------------- #
# The kinds
# --------------------------------------------------------------------------- #

KINDS: dict[str, Kind] = {kind.name: kind for kind in (
    Kind("seed", "seed", RECORD, {"path": Field(PATH, required=True),
                                  "order": Field(CHOICE, default="cycle", choices=("cycle", "shuffle")),
                                  "limit": Field(INT, default=0, low=0)}),
    Kind("category", "sampler", TEXT, {"values": Field(VALUES, required=True)}),
    Kind("number", "sampler", NUM, {"min": Field(NUMBER, required=True), "max": Field(NUMBER, required=True),
                                    "integer": Field(BOOL, default=True), "decimals": Field(INT, default=2, low=0,
                                                                                            high=10)}),
    Kind("pick", "sampler", TEXT, {"values": Field(STR_LIST, required=True), "weights": Field(NUMBER_LIST),
                                   "count": Field(INT, default=1, low=1, high=50)}),
    Kind("template", "template", TEXT, {"text": Field(TEMPLATE, required=True)}),
    Kind("llm_text", "model", TEXT, _model_fields(), cached=True),
    Kind("llm_json", "model", JSON, _model_fields(schema=Field(SCHEMA, required=True),
                                                  repairs=Field(INT, default=1, low=0, high=3)), cached=True),
    Kind("llm_code", "model", TEXT, _model_fields(language=Field(STR, default="python")), cached=True),
    Kind("llm_judge", "model", JUDGE, _model_fields(rubric=Field(TEMPLATE, required=True),
                                                    scale=Field(NUMBER_LIST, default=[1, 5]),
                                                    repairs=Field(INT, default=1, low=0, high=3)), cached=True),
    Kind("check_python", "check", CHECK, _check_fields(code=Field(STR, required=True),
                                                      timeout_s=Field(NUMBER, default=10, low=1, high=120)),
         cached=True),
    Kind("check_js", "check", CHECK, _check_fields(code=Field(STR, required=True),
                                                  timeout_s=Field(NUMBER, default=10, low=1, high=120)),
         cached=True),
    Kind("check_sql", "check", CHECK, _check_fields(setup=Field(STR, default=""),
                                                   expect_rows=Field(BOOL, default=False)), cached=True),
    Kind("check_schema", "check", CHECK, _check_fields(schema=Field(SCHEMA, required=True)), cached=True),
    Kind("filter", "filter", NONE, {"when": Field(EXPR, required=True)}),
    Kind("dedupe", "filter", NONE, {"of": Field(EXPR, required=True),
                                    "mode": Field(CHOICE, default="near", choices=("near", "exact")),
                                    "threshold": Field(NUMBER, default=0.8, low=0.05, high=1.0)}, ordered=True),
    Kind("mcp", "tool", TEXT, {"tool": Field(STR, required=True), "arguments": Field(MAPPING, default={})},
         cached=True),
)}

# Keys every block has besides its kind's fields
COMMON = ("id", "kind", "note", "cache")
RESERVED_IDS = frozenset({"row", "loop", "true", "false", "none", "range", "dict", "namespace", "self", "meta"})


def describe() -> list[dict]:
    """The kinds as the page shows them (names, groups, output, fields with type / default / bounds)."""
    return [{"kind": kind.name, "group": kind.group, "output": kind.output, "cached": kind.cached,
             "fields": [{"name": name, "type": spec.type, "required": spec.required, "default": spec.default,
                         "choices": list(spec.choices), "min": spec.low, "max": spec.high}
                        for name, spec in kind.fields.items()]}
            for kind in KINDS.values()]
