"""
Validation of a recipe, before anything runs: every problem found at once, each with its block, field, a code and a
reason in plain words.

  structure       not a recipe's shape (blocks not a list, a block not a mapping, a top-level key unknown)
  bad_id / duplicate_id / unknown_kind / unknown_field / missing_field / bad_value
  missing_input   a template reads a name no block makes (the closest ids suggested)
  cycle           blocks that read each other (the path named)
  type_mismatch   a field read from a value that has none (text, a number, a filter), a field the seed's columns or the
                  JSON schema do not have, a dedupe or SQL check over something that is not text
  seed            the seed file cannot be read
  output          the output mapping (format, its fields, its options)
The result also carries the run order, what each block reads and is read by, and each block's value type: the page's
ordered view of the graph.
"""

from __future__ import annotations

import difflib
import keyword
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.domains.science.mlresearch.data_builder import blocks as kinds
from engine.domains.science.mlresearch.data_builder import graph, recipe as recipes, templates
from engine.domains.science.mlresearch.data_builder.field_checks import field_problem, kind_problems

MAX_ROWS = 1_000_000
MAX_BLOCKS = 200
JINJA_WORDS = frozenset({"and", "or", "not", "in", "is", "if", "else", "elif", "for", "endfor", "true", "false",
                         "none"})
OUTPUT_ID = "output"


@dataclass
class Problem:
    block: str
    field: str
    code: str
    message: str

    def to_dict(self) -> dict:
        return {"block": self.block, "field": self.field, "code": self.code, "message": self.message}


@dataclass
class Checked:
    recipe: dict                                      # normalised (defaults filled in)
    problems: list[Problem] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    needs: dict[str, set[str]] = field(default_factory=dict)
    types: dict[str, str] = field(default_factory=dict)
    columns: dict[str, list[str] | None] = field(default_factory=dict)   # known fields of each block's value
    base: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.problems

    def add(self, block: str, name: str, code: str, message: str) -> None:
        self.problems.append(Problem(block, name, code, message))

    def to_dict(self) -> dict:
        users: dict[str, list[str]] = {}
        for block, read in self.needs.items():
            for need in read:
                users.setdefault(need, []).append(block)
        listed = [b for b in self.recipe.get("blocks") or [] if isinstance(b, dict)]
        return {"ok": self.ok, "problems": [p.to_dict() for p in self.problems], "order": self.order,
                "blocks": [{"id": b.get("id"), "kind": b.get("kind"), "type": self.types.get(str(b.get("id"))),
                            "reads": sorted(self.needs.get(str(b.get("id")), ())),
                            "read_by": sorted(users.get(str(b.get("id")), ()))} for b in listed]}


# --------------------------------------------------------------------------- #
# The entry point
# --------------------------------------------------------------------------- #

def check(data: Any, base: Path | None = None, seed_columns: Callable[[Path], list[str]] | None = None) -> Checked:
    """Every problem of the recipe `data` (a mapping); base: the folder relative seed paths start from."""
    if not isinstance(data, dict):
        result = Checked({})
        result.add("", "", "structure", "a recipe is a mapping (name, blocks, output, ...)")
        return result
    result = Checked(recipes.normalised(data), base=base)
    _top_level(result)
    listed = result.recipe["blocks"] if isinstance(result.recipe["blocks"], list) else []
    valid = _blocks(result, listed, seed_columns)
    if result.recipe["rows"] == 0 and listed and not any(b["kind"] == "seed" for b in valid):
        result.add("", "rows", "bad_value", "rows 0 makes one row per seed row: add a seed block or set rows")
    _references(result, valid)
    if not any(p.code == "missing_input" for p in result.problems):
        ids = [b["id"] for b in valid]
        order = graph.order(ids, result.needs)
        if order is None:
            path = graph.cycle(ids, result.needs)
            result.add(path[0] if path else "", "", "cycle", "these blocks read each other: " + " -> ".join(path))
        else:
            result.order = order
    _output(result)
    return result


# --------------------------------------------------------------------------- #
# Top level and blocks
# --------------------------------------------------------------------------- #

def _top_level(result: Checked) -> None:
    recipe = result.recipe
    for key in sorted(set(recipe) - set(recipes.TOP_LEVEL)):
        result.add("", key, "structure", f"unknown key {key!r} (known: {', '.join(recipes.TOP_LEVEL)})")
    if recipe["name"] and not recipes.valid_name(str(recipe["name"])):
        result.add("", "name", "bad_value", "a name of letters, digits, '-', '_' and '.' (64 at most)")
    for key, high in (("seed", None), ("rows", MAX_ROWS)):
        value = recipe[key]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0 or (high and value > high):
            result.add("", key, "bad_value", f"a whole number from 0{f' to {high}' if high else ''}")
    if not isinstance(recipe["model"], str) or not isinstance(recipe["allow_remote"], bool):
        result.add("", "model", "bad_value", "model is a model name; allow_remote true or false")
    budget = recipe["budget"]
    if not isinstance(budget, dict) or set(budget) - {"tokens", "minutes"} or any(
            not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0 for v in budget.values()):
        result.add("", "budget", "bad_value", "budget: {tokens: whole number >= 0, minutes: number >= 0} (0 = no cap)")
    if not isinstance(recipe["blocks"], list) or not recipe["blocks"]:
        result.add("", "blocks", "structure", "blocks: a list of at least one block")
    elif len(recipe["blocks"]) > MAX_BLOCKS:
        result.add("", "blocks", "structure", f"at most {MAX_BLOCKS} blocks")


def _bad_id(block_id: Any) -> str:
    if not isinstance(block_id, str) or not block_id.isidentifier() or len(block_id) > 40:
        return "an id of letters, digits and '_' that does not start with a digit (40 at most)"
    if keyword.iskeyword(block_id) or block_id.lower() in JINJA_WORDS | kinds.RESERVED_IDS or block_id == OUTPUT_ID:
        return f"{block_id!r} is a reserved word"
    return ""


def _blocks(result: Checked, listed: list, seed_columns) -> list[dict]:
    """The blocks whose id and kind are usable (their fields checked, their value type set)."""
    valid, seen = [], set()
    for index, block in enumerate(listed):
        label = f"#{index + 1}"
        if not isinstance(block, dict):
            result.add(label, "", "structure", "a block is a mapping {id, kind, ...}")
            continue
        block_id = block.get("id")
        problem = _bad_id(block_id)
        if problem:
            result.add(str(block_id or label), "id", "bad_id", problem)
            continue
        if block_id in seen:
            result.add(block_id, "id", "duplicate_id", f"two blocks are called {block_id!r}")
            continue
        seen.add(block_id)
        kind = kinds.KINDS.get(block.get("kind"))
        if kind is None:
            result.add(block_id, "kind", "unknown_kind", f"unknown block kind {block.get('kind')!r} (kinds: "
                       f"{', '.join(kinds.KINDS)})")
            continue
        for key in recipes.unknown_keys(block):
            near = difflib.get_close_matches(key, list(kind.fields), 1)
            result.add(block_id, key, "unknown_field", f"{kind.name} has no field {key!r}"
                       + (f" (did you mean {near[0]!r}?)" if near else ""))
        for name, spec in kind.fields.items():
            if name not in block:
                if spec.required:
                    result.add(block_id, name, "missing_field", f"{kind.name} needs {name!r}")
                continue
            problem = field_problem(block[name], spec)
            if problem:
                result.add(block_id, name, "bad_value", f"{name}: {problem}")
        for name, message in kind_problems(block):
            result.add(block_id, name, "bad_value", message)
        result.types[block_id] = kinds.LIST if kind.name == "pick" and block.get("count", 1) != 1 else kind.output
        result.columns[block_id] = _value_fields(result, block, kind, seed_columns)
        valid.append(block)
    return valid


def _value_fields(result: Checked, block: dict, kind: kinds.Kind, seed_columns) -> list[str] | None:
    """The fields a template may read from this block's value (None: not known, any)."""
    if kind.output in kinds.FIELDS_OF:
        return list(kinds.FIELDS_OF[kind.output])
    if kind.output == kinds.JSON:
        schema = block.get("schema") if isinstance(block.get("schema"), dict) else {}
        properties = schema.get("properties")
        return list(properties) if isinstance(properties, dict) and properties else None
    if kind.name == "seed" and isinstance(block.get("path"), str) and block["path"].strip():
        from engine.domains.science.mlresearch.data_builder import seeds
        from engine.domains.science.mlresearch.dataset_import import ImportSourceError

        path = seeds.resolve(block["path"], result.base)
        try:
            return (seed_columns or seeds.columns)(path) or None
        except (ImportSourceError, OSError, ValueError) as exc:
            result.add(block["id"], "path", "seed", f"the seed cannot be read: {exc}")
    return None


# --------------------------------------------------------------------------- #
# References and types
# --------------------------------------------------------------------------- #

def _sources(block: dict, kind: kinds.Kind) -> list[tuple[str, str, bool]]:
    """(field, source, is_expression) of every template / expression of the block."""
    found = []
    for name in kind.references():
        value = block.get(name)
        spec = kind.fields[name]
        if spec.type == kinds.MAPPING and isinstance(value, dict):
            found += [(f"{name}.{key}", item, False) for key, item in value.items() if isinstance(item, str)]
        elif isinstance(value, str):
            found.append((name, value, spec.type == kinds.EXPR))
    return found


def _read(result: Checked, owner: str, name: str, source: str, expression: bool, known: set[str]) -> set[str]:
    """The blocks one source reads, every problem of its names and fields recorded."""
    try:
        names, fields = templates.references(source, expression)
    except templates.TemplateProblem:
        return set()                                  # already reported as a bad value
    read = set()
    for used in sorted(names - {"row"}):
        if used == owner:
            result.add(owner, name, "cycle", f"{name} reads the block's own value {used!r}")
        elif used not in known:
            near = difflib.get_close_matches(used, sorted(known), 1)
            result.add(owner, name, "missing_input", f"{name} reads {used!r}, which no block makes"
                       + (f" (did you mean {near[0]!r}?)" if near else ""))
        elif result.types.get(used) == kinds.NONE:
            result.add(owner, name, "type_mismatch", f"{name} reads {used!r}, a {used}-type block that gives no "
                       "value (filters and dedupes only drop rows)")
        else:
            read.add(used)
    for used, attribute in sorted(fields):
        _field_read(result, owner, name, used, attribute)
    return read


def _field_read(result: Checked, owner: str, name: str, used: str, attribute: str) -> None:
    kind = "row" if used == "row" else result.types.get(used)
    if kind in (kinds.TEXT, kinds.NUM, kinds.LIST, "row"):
        result.add(owner, name, "type_mismatch", f"{name} reads {used}.{attribute}, but {used} is "
                   f"{'the row number' if kind == 'row' else kind}: it has no fields")
        return
    columns = result.columns.get(used)
    if columns is not None and attribute not in columns:
        near = difflib.get_close_matches(attribute, columns, 1)
        result.add(owner, name, "type_mismatch", f"{name} reads {used}.{attribute}; {used} has the fields "
                   f"{', '.join(columns)}" + (f" (did you mean {near[0]!r}?)" if near else ""))


def _references(result: Checked, valid: list[dict]) -> None:
    known = {block["id"] for block in valid}
    for block in valid:
        kind = kinds.KINDS[block["kind"]]
        reads: set[str] = set()
        for name, source, expression in _sources(block, kind):
            reads |= _read(result, block["id"], name, source, expression, known)
        result.needs[block["id"]] = reads
        if kind.name in ("dedupe", "check_sql") and isinstance(block.get("of"), str):
            _text_only(result, block)


def _text_only(result: Checked, block: dict) -> None:
    """A dedupe compares text and a SQL check runs text: a bare reference to another kind of value is refused."""
    try:
        names, fields = templates.references(block["of"], True)
    except templates.TemplateProblem:
        return
    source = block["of"].strip()
    if source in names and result.types.get(source) not in (kinds.TEXT, None):
        result.add(block["id"], "of", "type_mismatch", f"{block['kind']} works on text; {source} is "
                   f"{result.types[source]} (read one of its text fields, e.g. {source}.<field>)")


# --------------------------------------------------------------------------- #
# Output mapping
# --------------------------------------------------------------------------- #

REQUIRED_OUTPUT = {"messages": ("user", "assistant"), "alpaca": ("instruction", "output"),
                   "prompt_response": ("prompt", "response"), "text": ("text",)}


def _output(result: Checked) -> None:
    output = result.recipe["output"]
    if not isinstance(output, dict):
        result.add(OUTPUT_ID, "", "output", "output: a mapping {format, ...}")
        return
    form = output.get("format")
    if form not in recipes.FORMATS:
        result.add(OUTPUT_ID, "format", "output", f"format: one of {', '.join(recipes.FORMATS)}")
        return
    allowed = set(recipes.OUTPUT_FIELDS[form]) | set(recipes.OUTPUT_OPTIONS)
    for key in sorted(set(output) - allowed):
        result.add(OUTPUT_ID, key, "output", f"format {form} has no field {key!r} (fields: "
                   f"{', '.join(recipes.OUTPUT_FIELDS[form])})")
    turns = output.get("messages")
    if form == "messages" and turns is not None:
        _turns(result, turns)
    else:
        for key in REQUIRED_OUTPUT[form]:
            if not isinstance(output.get(key), str) or not output[key].strip():
                result.add(OUTPUT_ID, key, "output", f"format {form} needs {key!r} (a template)")
    for key in recipes.OUTPUT_FIELDS[form]:
        if isinstance(output.get(key), str):
            _output_template(result, key, output[key])
    _output_options(result, output)


def _turns(result: Checked, turns: Any) -> None:
    roles = [t.get("role") for t in turns if isinstance(t, dict)] if isinstance(turns, list) else []
    if len(roles) != len(turns or []) or not roles or not all(isinstance(t.get("content"), str) for t in turns):
        result.add(OUTPUT_ID, "messages", "output", "messages: a list of {role, content} (content a template)")
        return
    body = roles[1:] if roles[0] == "system" else roles
    if not body or body[0] != "user" or body[-1] != "assistant" or any(a == b for a, b in zip(body, body[1:])) \
            or set(body) - {"user", "assistant"}:
        result.add(OUTPUT_ID, "messages", "output", "messages: system first (optional), then user and assistant "
                   "turns that alternate, the assistant last")
    for index, turn in enumerate(turns):
        _output_template(result, f"messages[{index}]", turn["content"])


def _output_template(result: Checked, name: str, source: str) -> None:
    problem = field_problem(source, kinds.Field(kinds.TEMPLATE))
    if problem:
        result.add(OUTPUT_ID, name, "output", f"{name}: {problem}")
    else:
        _read(result, OUTPUT_ID, name, source, False, set(result.types))


def _output_options(result: Checked, output: dict) -> None:
    ratio, dedupe, sample = output.get("validation_ratio"), output.get("dedupe"), output.get("sample_size")
    if not isinstance(ratio, (int, float)) or isinstance(ratio, bool) or not 0 <= ratio <= 0.5:
        result.add(OUTPUT_ID, "validation_ratio", "output", "validation_ratio: between 0 and 0.5")
    if dedupe not in ("report", "exact", "near"):
        result.add(OUTPUT_ID, "dedupe", "output", "dedupe: report, exact or near")
    if not isinstance(sample, int) or isinstance(sample, bool) or sample < 0:
        result.add(OUTPUT_ID, "sample_size", "output", "sample_size: a whole number >= 0")
    threshold, max_seq = output.get("near_threshold"), output.get("max_seq")
    if not isinstance(threshold, (int, float)) or not 0 < threshold <= 1:
        result.add(OUTPUT_ID, "near_threshold", "output", "near_threshold: in (0, 1]")
    if not isinstance(max_seq, int) or isinstance(max_seq, bool) or max_seq < 1:
        result.add(OUTPUT_ID, "max_seq", "output", "max_seq: a whole number >= 1")
    if not isinstance(output.get("name"), str) or (output["name"] and not recipes.valid_name(output["name"])):
        result.add(OUTPUT_ID, "name", "output", "name: letters, digits, '-', '_' and '.' (64 at most)")
