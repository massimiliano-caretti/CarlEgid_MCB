"""
Input generation for the runtime probes: what to call a changed function WITH, decided from its source alone.

The engine never imports the project's code: the parameter types come from the function's AST
  1. the annotation        `items: list[int]`, `Optional[str]`, `int | None`, `dict[str, float]`, "list[int]"
  2. the default value     `limit=10` -> int, `sep=","` -> str (a None default: the parameter is left out)
  3. the parameter name    best effort (`n`, `count` -> int; `items`, `values` -> list[int]; `text`, `s` -> str ...)
A required parameter whose type cannot be generated (a custom class, a callable, Any) makes the function skipped.

Types are described as small JSON "shapes" ({"t": "list", "of": {"t": "int"}}) and values as JSON "specs"
({"k": "f", "v": "nan"}, {"k": "sized", "shape": ..., "n": 1000, "seed": 7}): the standalone probe script rebuilds
every value from its spec inside the sandbox (nothing is pickled, every call gets fresh objects, so a function
that mutates its argument cannot influence the next call).

Two families of inputs:
  EDGE    per type: int 0 / 1 / -1 / large, float 0.0 / -0.0 / nan / inf / tiny, str "" / " " / unicode / very long,
          containers empty / one element / duplicates / many / nested None ... Parameters are combined ONE AT A TIME
          from a "normal" base tuple (never the cartesian product), round-robin across the parameters up to a cap.
  SIZED   for complexity: SizedPlan.case(n) sizes every collection parameter to n (random content, fixed seed),
          or an int "size" parameter (n, count, size ...) when there is no collection.
`hypothesis` is not used even when installed: its strategies are neither JSON-describable nor bounded in time the
way these probes need, and a fixed table of edge values is deterministic on every machine.
"""

from __future__ import annotations

import ast
import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

SEED = 7
MANY = 1000                              # "many elements" edge size
LONG_TEXT = 10_000                       # "very long string" edge size
LARGE_INT = 2 ** 31 - 1
LARGE_SIZE_INT = 10_000                  # "large" for an int that names a size (n, count ...): no 2**31 allocations
DEFAULT_MAX_CASES = 24
LABEL_CHARS = 160

# Shapes
INT, FLOAT, STR, BYTES, BOOL, NONE = ({"t": name} for name in ("int", "float", "str", "bytes", "bool", "none"))
SCALARS = {"int", "float", "str", "bytes", "bool", "none"}
COLLECTIONS = {"list", "tuple", "set", "dict"}

_TYPE_NAMES = {
    "int": INT, "float": FLOAT, "str": STR, "bytes": BYTES, "bool": BOOL, "None": NONE,
    "NoneType": NONE, "complex": None,
}
# Only types whose generated value (a list / set / dict / bytes) really IS an instance with the full behaviour the
# function may use. Iterator (next()), deque (appendleft / popleft), defaultdict (missing keys), Counter
# (most_common), OrderedDict (move_to_end), bytearray (mutable), frozenset (hashable), Generator ... cannot be
# produced from these shapes: a function annotated with them is skipped (a generated list would crash it falsely).
_LIST_NAMES = {"list", "List", "Sequence", "MutableSequence", "Iterable", "Collection", "Reversible"}
_SET_NAMES = {"set", "Set", "AbstractSet", "MutableSet"}
_DICT_NAMES = {"dict", "Dict", "Mapping", "MutableMapping"}
_TUPLE_NAMES = {"tuple", "Tuple"}

# Parameter names -> shapes (unannotated parameters, best effort)
SIZE_NAMES = {"n", "k", "m", "count", "size", "length", "num", "number", "limit", "total", "steps", "depth", "width",
              "height", "rows", "cols", "columns", "times", "repeat", "upto", "stop", "end", "start", "index", "i", "j",
              "idx", "pos", "position", "offset", "level", "max_items", "max_count", "capacity", "num_items"}
_NAME_SHAPES = [
    (SIZE_NAMES, INT),
    ({"items", "values", "nums", "numbers", "arr", "array", "data", "seq", "sequence", "lst", "elements", "xs",
      "ints", "scores", "costs", "prices", "weights", "heights", "stack", "nodes"},
     {"t": "list", "of": INT}),
    ({"words", "names", "lines", "strings", "tokens", "keys", "labels", "tags", "parts", "paths"},
     {"t": "list", "of": STR}),
    ({"text", "s", "string", "name", "word", "line", "path", "prefix", "suffix", "sep", "separator", "pattern",
      "query", "key", "label", "title", "message", "msg", "content", "source", "src", "url", "filename", "token",
      "char", "ch", "sentence", "word1", "word2", "s1", "s2", "haystack", "needle"}, STR),
    ({"flag", "verbose", "strict", "enabled", "reverse", "recursive", "force", "quiet", "debug"}, BOOL),
    ({"mapping", "d", "dct", "counts", "table", "config", "options", "params", "attrs", "headers", "index_map"},
     {"t": "dict", "key": STR, "value": INT}),
    ({"matrix", "grid", "board", "rows_data"}, {"t": "list", "of": {"t": "list", "of": INT}}),
    ({"x", "y", "z", "ratio", "rate", "score", "weight", "threshold", "alpha", "beta", "factor", "scale", "amount",
      "price", "value", "val", "a", "b", "lo", "hi", "low", "high", "minimum", "maximum", "temperature", "percent"},
     FLOAT),
]
_BOOL_PREFIXES = ("is_", "has_", "use_", "allow_", "enable_", "should_", "with_", "include_", "skip_")

SOURCE_ANNOTATION, SOURCE_DEFAULT, SOURCE_NAME = "annotation", "default", "name"


# --------------------------------------------------------------------------- #
# Shapes from annotations, defaults and names
# --------------------------------------------------------------------------- #

def _name_of(node: ast.AST) -> str:
    """`typing.List` -> "List", `list` -> "list", anything else -> ""."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _optional(inner: dict | None) -> dict | None:
    if inner is None:
        return None
    if inner.get("t") in ("optional", "none"):
        return inner
    return {"t": "optional", "of": inner}


def _union(options: list[dict | None]) -> dict | None:
    """Union[...] / A | B: Optional when None is one option; None (not generable) when any option is unknown."""
    has_none = any(o is not None and o.get("t") == "none" for o in options)
    rest = [o for o in options if o is None or o.get("t") != "none"]
    if not rest or any(o is None for o in rest):
        return None
    inner = rest[0] if len(rest) == 1 else {"t": "union", "of": rest[:3]}
    return _optional(inner) if has_none else inner


def _subscript_args(node: ast.Subscript) -> list[ast.AST]:
    inner = node.slice
    if isinstance(inner, ast.Index):                                  # Python 3.8
        inner = inner.value  # type: ignore[attr-defined]
    return list(inner.elts) if isinstance(inner, ast.Tuple) else [inner]


def shape_from_annotation(node: ast.AST | None, depth: int = 0) -> dict | None:
    """The shape of an annotation, or None when it cannot be generated (custom classes, Any, Callable ...)."""
    if node is None or depth > 4:
        return None
    if isinstance(node, ast.Constant):
        if node.value is None:
            return NONE
        if isinstance(node.value, str):                               # "list[int]" (forward reference)
            try:
                return shape_from_annotation(ast.parse(node.value, mode="eval").body, depth + 1)
            except SyntaxError:
                return None
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):   # int | None
        return _union(_flatten_bitor(node, depth))
    name = _name_of(node)
    if isinstance(node, (ast.Name, ast.Attribute)):
        if name in _TYPE_NAMES:
            return _TYPE_NAMES[name]
        if name in _LIST_NAMES:
            return {"t": "list", "of": INT}
        if name in _SET_NAMES:
            return {"t": "set", "of": INT}
        if name in _DICT_NAMES:
            return {"t": "dict", "key": STR, "value": INT}
        if name in _TUPLE_NAMES:
            return {"t": "tuple", "of": INT}
        return None
    if isinstance(node, ast.Subscript):
        return _shape_from_subscript(node, depth)
    return None


def _flatten_bitor(node: ast.AST, depth: int) -> list[dict | None]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _flatten_bitor(node.left, depth) + _flatten_bitor(node.right, depth)
    return [shape_from_annotation(node, depth + 1)]


def _shape_from_subscript(node: ast.Subscript, depth: int) -> dict | None:
    name = _name_of(node.value)
    args = _subscript_args(node)
    shapes = [shape_from_annotation(a, depth + 1) for a in args]
    if name == "Optional" and shapes:
        return _optional(shapes[0])
    if name == "Union":
        return _union(shapes)
    if name == "Annotated" and shapes:
        return shapes[0]
    if name == "Literal":
        values = [a.value for a in args if isinstance(a, ast.Constant)
                  and (a.value is None or isinstance(a.value, (str, int, float)))]       # JSON-describable only
        return {"t": "literal", "values": values[:6]} if values and len(values) == len(args) else None
    if name in _TUPLE_NAMES and len(args) == 2 and isinstance(args[1], ast.Constant) and args[1].value is Ellipsis:
        return {"t": "tuple", "of": shapes[0]} if shapes[0] is not None else None     # tuple[int, ...]
    if any(s is None for s in shapes):
        return None
    if name in _LIST_NAMES and shapes:
        return {"t": "list", "of": shapes[0]}
    if name in _SET_NAMES and shapes:
        return {"t": "set", "of": shapes[0]}
    if name in _DICT_NAMES and len(shapes) == 2:
        if shapes[0]["t"] not in SCALARS:                             # unhashable keys cannot be generated
            return None
        return {"t": "dict", "key": shapes[0], "value": shapes[1]}
    if name in _TUPLE_NAMES and shapes:
        return {"t": "tuple", "items": shapes[:6]}
    return None


def shape_from_default(node: ast.AST | None) -> dict | None:
    if not isinstance(node, ast.Constant) or node.value is None:
        return None
    return {bool: BOOL, int: INT, float: FLOAT, str: STR, bytes: BYTES}.get(type(node.value))


def shape_from_name(name: str) -> dict | None:
    lowered = name.lower().lstrip("_")
    if lowered.startswith(_BOOL_PREFIXES):
        return BOOL
    for names, shape in _NAME_SHAPES:
        if lowered in names:
            return shape
    if lowered.endswith(("_count", "_size", "_len", "_index", "_limit", "_num")) or lowered.startswith(("num_", "max_", "min_")):
        return INT
    if lowered.endswith(("_list", "_items", "_values", "_ids")):
        return {"t": "list", "of": INT}
    if lowered.endswith(("_name", "_text", "_str", "_path", "_key", "_line")):
        return STR
    return None


# --------------------------------------------------------------------------- #
# Signatures
# --------------------------------------------------------------------------- #

@dataclass
class Param:
    name: str
    shape: dict | None
    source: str                          # annotation | default | name ("" = left to its default)
    keyword_only: bool = False
    has_default: bool = False

    @property
    def generated(self) -> bool:
        return self.shape is not None and bool(self.source)


@dataclass
class Signature:
    params: list[Param] = field(default_factory=list)
    returns: dict | None = None
    skip_reason: str = ""                # English, "" when inputs can be generated

    @property
    def generated(self) -> list[Param]:
        return [p for p in self.params if p.generated]

    @property
    def guessed(self) -> bool:
        """Some generated parameter was typed from its name only (wrong-type TypeErrors are then ours)."""
        return any(p.source == SOURCE_NAME for p in self.generated)

    def key(self) -> list:
        """Comparable form (the old and new versions take the same arguments)."""
        return [(p.name, p.keyword_only, p.has_default) for p in self.params]


def signature_from_ast(node: ast.FunctionDef | ast.AsyncFunctionDef, *, bound_first: bool = False) -> Signature:
    """
    Parameter shapes of a function. bound_first: the first parameter is bound (cls of a classmethod).
    *args / **kwargs are never passed; a parameter with a default is passed only when its type is known.
    """
    arguments = node.args
    positional = list(getattr(arguments, "posonlyargs", [])) + list(arguments.args)
    if bound_first and positional:
        positional = positional[1:]
    defaults = [None] * (len(positional) - len(arguments.defaults)) + list(arguments.defaults)
    params = [_param(a, d, False) for a, d in zip(positional, defaults[-len(positional):] if positional else [])]
    params += [_param(a, d, True) for a, d in zip(arguments.kwonlyargs, arguments.kw_defaults)]
    signature = Signature(params, shape_from_annotation(node.returns))
    missing = [p.name for p in params if not p.has_default and p.shape is None]
    if missing:
        signature.skip_reason = f"cannot generate a value for parameter `{missing[0]}` (unknown or unsupported type)"
    posonly = params[:max(0, len(getattr(arguments, "posonlyargs", [])) - (1 if bound_first else 0))]
    gap = next((i for i, p in enumerate(posonly) if not p.generated), None)
    if not signature.skip_reason and gap is not None and any(p.generated for p in posonly[gap + 1:]):
        # a positional-only parameter left to its default cannot be skipped by keyword (review 2026-10-29)
        signature.skip_reason = f"positional-only parameter `{posonly[gap].name}` keeps a default we cannot pass"
    return signature


def _param(argument: ast.arg, default: ast.AST | None, keyword_only: bool) -> Param:
    has_default = default is not None
    shape = shape_from_annotation(argument.annotation)
    if shape is not None:
        return Param(argument.arg, shape, SOURCE_ANNOTATION, keyword_only, has_default)
    if argument.annotation is not None:                               # annotated with a type we cannot build
        return Param(argument.arg, None, "", keyword_only, has_default)
    shape = shape_from_default(default)
    if shape is not None:
        return Param(argument.arg, shape, SOURCE_DEFAULT, keyword_only, has_default)
    if has_default:                                                   # `x=None` / an expression: keep the default
        return Param(argument.arg, None, "", keyword_only, has_default)
    shape = shape_from_name(argument.arg)
    return Param(argument.arg, shape, SOURCE_NAME if shape else "", keyword_only, has_default)


# --------------------------------------------------------------------------- #
# Value specs (JSON; rebuilt by probe_script.build)
# --------------------------------------------------------------------------- #

def lit(value) -> dict:
    return {"k": "v", "v": value}


def special_float(text: str) -> dict:
    return {"k": "f", "v": text}


def container(kind: str, items: list[dict]) -> dict:
    return {"k": kind, "items": items}


def sized(shape: dict, n: int | None, seed: int = SEED) -> dict:
    """n random elements of `shape` (n None: filled in by the complexity loop)."""
    return {"k": "sized", "shape": shape, "n": n, "seed": seed}


@dataclass
class Value:
    spec: dict
    label: str
    heavy: bool = False                  # big or slow on purpose: a timeout on it is not a finding


def normal_value(shape: dict) -> Value:
    """The "normal" base value of a shape (the other parameters keep it while one varies)."""
    items = normal_items(shape, 3)
    return items[0]


def normal_items(shape: dict, count: int) -> list[Value]:
    """`count` distinct-ish ordinary values of a shape."""
    kind = shape.get("t")
    if kind == "int":
        values = [3, 1, 2, 5, 4][:count]
        return [Value(lit(v), repr(v)) for v in values]
    if kind == "float":
        return [Value(lit(v), repr(v)) for v in [2.5, 0.5, 1.5, 4.0, 3.25][:count]]
    if kind == "str":
        return [Value(lit(v), repr(v)) for v in ["abc", "b", "cd", "efg", "h"][:count]]
    if kind == "bytes":
        return [Value({"k": "b", "hex": v.hex()}, repr(v)) for v in [b"abc", b"b", b"cd", b"efg", b"h"][:count]]
    if kind == "bool":
        return [Value(lit(v), repr(v)) for v in [True, False, True, False, True][:count]]
    if kind == "none":
        return [Value(lit(None), "None")] * count
    if kind == "literal":
        values = shape.get("values") or [None]
        return [Value(lit(values[i % len(values)]), repr(values[i % len(values)])) for i in range(count)]
    if kind in ("optional",):
        return normal_items(shape["of"], count)
    if kind == "union":
        return normal_items(shape["of"][0], count)
    if kind in ("list", "set", "tuple") and "of" in shape:
        values = [_collection(kind, normal_items(shape["of"], 3))]
        values += [_collection(kind, normal_items(shape["of"], 2)), _collection(kind, normal_items(shape["of"], 4))]
        return (values * count)[:count]
    if kind == "tuple":
        parts = [normal_value(s) for s in shape["items"]]
        return [_collection("tuple", parts)] * count
    if kind == "dict":
        keys, values = normal_items(shape["key"], 2), normal_items(shape["value"], 2)
        return [_mapping(list(zip(keys, values)))] * count
    return [Value(lit(None), "None")] * count


def _collection(kind: str, values: list[Value]) -> Value:
    open_, close = {"list": "[]", "tuple": "()", "set": "{}"}[kind]
    body = ", ".join(v.label for v in values)
    if kind == "tuple" and len(values) == 1:
        body += ","
    if kind == "set" and not values:
        return Value(container("set", []), "set()")
    return Value(container(kind, [v.spec for v in values]), f"{open_}{body}{close}", any(v.heavy for v in values))


def _mapping(pairs: list[tuple[Value, Value]]) -> Value:
    return Value({"k": "dict", "items": [[k.spec, v.spec] for k, v in pairs]},
                 "{" + ", ".join(f"{k.label}: {v.label}" for k, v in pairs) + "}")


def edge_values(shape: dict, name: str = "") -> list[Value]:
    """Edge values of one parameter (the normal value is not repeated)."""
    kind = shape.get("t")
    if kind == "int":
        large = LARGE_SIZE_INT if name.lower() in SIZE_NAMES else LARGE_INT
        return [Value(lit(0), "0"), Value(lit(1), "1"), Value(lit(-1), "-1"), Value(lit(large), str(large), True)]
    if kind == "float":
        return [Value(lit(0.0), "0.0"), Value(special_float("-0.0"), "-0.0"), Value(special_float("nan"), "nan"),
                Value(special_float("inf"), "inf"), Value(special_float("-inf"), "-inf"), Value(lit(5e-324), "5e-324")]
    if kind == "str":
        return [Value(lit(""), "''"), Value(lit(" "), "' '"), Value(lit("àé漢🙂"), "'àé漢🙂'"),
                Value({"k": "rep", "s": "a", "n": LONG_TEXT}, f"'a'*{LONG_TEXT}", True)]
    if kind == "bytes":
        return [Value({"k": "b", "hex": ""}, "b''"), Value({"k": "b", "hex": "00ff"}, "b'\\x00\\xff'"),
                Value({"k": "rep", "s": "a", "n": LONG_TEXT, "bytes": True}, f"b'a'*{LONG_TEXT}", True)]
    if kind == "bool":
        return [Value(lit(False), "False")]
    if kind == "none":
        return []
    if kind == "literal":
        return [Value(lit(v), repr(v)) for v in (shape.get("values") or [])[1:]]
    if kind == "optional":
        return [Value(lit(None), "None")] + edge_values(shape["of"], name)
    if kind == "union":
        values = []
        for option in shape["of"]:
            values += [normal_value(option)] + edge_values(option, name)[:3]
        return values[1:]
    if kind in ("list", "set", "tuple") and "of" in shape:
        return _sequence_edges(kind, shape["of"])
    if kind == "tuple":
        return _fixed_tuple_edges(shape["items"])
    if kind == "dict":
        return _dict_edges(shape)
    return []


def _sequence_edges(kind: str, element: dict) -> list[Value]:
    normal = normal_items(element, 1)[0]
    values = [_collection(kind, []), _collection(kind, [normal])]
    if kind != "set":
        values.append(_collection(kind, [normal, normal, normal]))           # duplicates
    values += [_collection(kind, [e]) for e in edge_values(element)[:3] if not e.heavy and e.label != normal.label]
    if element.get("t") in ("optional", "none"):
        values.append(_collection(kind, [normal, Value(lit(None), "None")]))
    values.append(Value(sized({"t": kind, "of": element}, MANY), f"{kind}({MANY} random {_shape_text(element)})"))
    return values


def _fixed_tuple_edges(items: list[dict]) -> list[Value]:
    base = [normal_value(s) for s in items]
    values = []
    for index, shape in enumerate(items):
        for edge in [e for e in edge_values(shape) if not e.heavy][:2]:
            parts = list(base)
            parts[index] = edge
            values.append(_collection("tuple", parts))
    return values


def _dict_edges(shape: dict) -> list[Value]:
    key, value = normal_value(shape["key"]), normal_value(shape["value"])
    values = [_mapping([]), _mapping([(key, value)])]
    if shape["value"].get("t") in ("optional", "none"):
        values.append(_mapping([(key, Value(lit(None), "None"))]))
    values += [_mapping([(edge, value)]) for edge in edge_values(shape["key"])[:1]]
    values += [_mapping([(key, edge)]) for edge in [e for e in edge_values(shape["value"]) if not e.heavy][:2]]
    values.append(Value(sized(shape, MANY), f"dict({MANY} random items)"))
    return values


def _shape_text(shape: dict) -> str:
    kind = shape.get("t", "?")
    if "of" in shape and kind != "union":
        return f"{kind}[{_shape_text(shape['of'])}]"
    if kind == "dict":
        return f"dict[{_shape_text(shape['key'])}, {_shape_text(shape['value'])}]"
    return kind


# --------------------------------------------------------------------------- #
# Cases (one call each)
# --------------------------------------------------------------------------- #

@dataclass
class Case:
    label: str                           # "first([])": a call the model can reproduce
    args: list[dict]
    kwargs: dict[str, dict]
    varied: str = ""                     # the parameter that holds an edge value ("" = the normal base call)
    source: str = ""                     # how that parameter's type was found (annotation | default | name)
    heavy: bool = False

    def to_dict(self) -> dict:
        return {"label": self.label, "args": self.args, "kwargs": self.kwargs, "varied": self.varied,
                "source": self.source, "heavy": self.heavy}


def _by_keyword(signature: Signature) -> set[str]:
    """Generated parameters passed by name: keyword-only ones, and positional ones after a parameter left to its
    default (passing them positionally would shift them into its slot) (review 2026-10-29)."""
    named, gap = set(), False
    for param in signature.params:
        gap = gap or not param.generated
        if param.generated and (param.keyword_only or gap):
            named.add(param.name)
    return named


def _call_label(function: str, signature: Signature, values: dict[str, Value]) -> str:
    parts, named = [], _by_keyword(signature)
    for param in signature.generated:
        text = values[param.name].label
        parts.append(f"{param.name}={text}" if param.name in named else text)
    label = f"{function}({', '.join(parts)})"
    return label if len(label) <= LABEL_CHARS else label[:LABEL_CHARS - 2] + "…)"


def _case(function: str, signature: Signature, values: dict[str, Value], varied: str = "") -> Case:
    args, kwargs, named = [], {}, _by_keyword(signature)
    for param in signature.generated:
        if param.name in named:
            kwargs[param.name] = values[param.name].spec
        else:
            args.append(values[param.name].spec)
    source = next((p.source for p in signature.generated if p.name == varied), "")
    heavy = bool(varied) and values[varied].heavy
    return Case(_call_label(function, signature, values), args, kwargs, varied, source, heavy)


def edge_cases(signature: Signature, function: str, max_cases: int = DEFAULT_MAX_CASES) -> list[Case]:
    """
    The normal base call first, then one parameter at a time takes each of its edge values (round-robin across
    the parameters so every parameter is covered before the cap). Positional parameters before a keyword-only
    one are passed positionally; parameters left to their default are not passed.
    """
    if signature.skip_reason:
        return []
    params = signature.generated
    base = {p.name: normal_items(p.shape, 3)[i % 3] for i, p in enumerate(params)}   # (3, 1, 2): not all equal
    cases = [_case(function, signature, base)]
    queues = {p.name: edge_values(p.shape, p.name) for p in params}
    while len(cases) < max_cases and any(queues.values()):
        for param in params:
            if not queues[param.name] or len(cases) >= max_cases:
                continue
            values = dict(base)
            values[param.name] = queues[param.name].pop(0)
            cases.append(_case(function, signature, values, param.name))
    return cases


# --------------------------------------------------------------------------- #
# Sized inputs (complexity)
# --------------------------------------------------------------------------- #

@dataclass
class SizedPlan:
    """The arguments of a complexity run: the sized parameters get n random elements, the others their normal value."""
    function: str
    signature: Signature
    sized_params: list[str]

    def _values(self, n: int | None) -> dict[str, Value]:
        values = {}
        for index, param in enumerate(self.signature.generated):
            if param.name not in self.sized_params:
                values[param.name] = normal_items(param.shape, 3)[index % 3]
            elif param.shape.get("t") == "int":
                values[param.name] = Value({"k": "size"} if n is None else lit(n), "n")
            else:
                shape = _strip_optional(param.shape)
                values[param.name] = Value(sized(shape, n), f"{shape['t']}(n)")
        return values

    def case(self, n: int) -> Case:
        """The concrete call for size n (used by tests; the script fills the template itself)."""
        return _case(self.function, self.signature, self._values(n))

    def template(self) -> dict:
        """JSON for the probe script: specs whose size is filled in for each n."""
        case = _case(self.function, self.signature, self._values(None))
        return {"args": case.args, "kwargs": case.kwargs, "params": self.sized_params, "label": case.label}


def _strip_optional(shape: dict) -> dict:
    while shape.get("t") == "optional":
        shape = shape["of"]
    if shape.get("t") == "union":
        return shape["of"][0]
    return shape


def sized_plan(signature: Signature, function: str) -> SizedPlan | None:
    """
    Which parameters grow with n: every collection / str / bytes parameter together (so `x in b for x in a` shows
    its n*m), else the first int parameter that names a size. None: nothing can be sized.
    """
    if signature.skip_reason:
        return None
    collections, ints = [], []
    for param in signature.generated:
        kind = _strip_optional(param.shape).get("t")
        if kind in COLLECTIONS or kind in ("str", "bytes"):
            collections.append(param.name)
        elif kind == "int" and param.name.lower().lstrip("_") in SIZE_NAMES:
            ints.append(param.name)
    chosen = collections or ints[:1]
    return SizedPlan(function, signature, chosen) if chosen else None


def describe_shape(shape: dict | None) -> str:
    return _shape_text(shape) if shape else "?"
