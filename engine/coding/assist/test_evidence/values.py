"""
Sample arguments for the observed-behaviour table (agent.test_evidence), in a language-neutral JSON form.

A value is plain JSON (int, float, str, bool, null, list) or a tagged object the harnesses rebuild:
  {"$": "dec", "v": "1000.01"}      decimal.Decimal in Python, a number in JavaScript
  {"$": "obj", "v": {...}}          a dict / a plain object
  {"$": "tuple", "v": [...]}        a tuple (Python; an array in JavaScript)
  {"$": "undef"}                    undefined (JavaScript; None in Python)
  {"$": "date" | "dt" | "time" | "td", ...}   dates, datetimes, times and durations (temporal.py)
  {"$": "new", "cls": "Tariff", "mod": "parking.fees", "path": "parking/fees.py", "args": [...], "kw": {...}}
                                    an object of a class of the project, built by its constructor (or "fn": a
                                    classmethod / static factory) - objects.py
`render(value, language)` writes it as the test would (Decimal('1000.01'), {"email": "a@b.co"}), so the model can copy
a row of the table into an assertion.

Where the samples come from (each source is general, none names a task):
  boundaries   every comparison of a parameter (or its length) with a number in the module: C-u, C, C+u, a value
               half-way (C + 50u for decimals: the rounding case; C + 0.5 for integers: the whole-number check) and,
               for decimals, one more digit than the scale. Mutation testing changes exactly these comparisons.
  names        a few values per kind of parameter name (e-mail, password, age, amount, count, an identifier...):
               a valid one first, then the usual invalid ones
  types        the annotation or the default when the name says nothing
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

PY, JS = "python", "javascript"
MAX_SAMPLES = 9
IDS = ("a", "b")                 # the identifiers a prepared object knows
UNKNOWN_ID = "zz"                # an identifier it does not know
LONG_STRING = 60                 # longer samples are written as a repetition

ID_NAME = re.compile(r"(^|_)(id|key|name|account|user|username|owner|event|topic|channel|source|target|src|dst|"
                     r"sku|code|slug|tag|label|ref|item|product|customer|client|member|who|holder|person|player|team|seat|room|guest|borrower|patron)$|"
                     r"(?-i:Id|Key|Name|Account|User|Event|Source|Target|Code|Slug|Tag)$", re.IGNORECASE)   # camelCase: exact case
EMAIL_NAME = re.compile(r"e-?mail", re.IGNORECASE)
PASSWORD_NAME = re.compile(r"pass(word)?|pwd|secret", re.IGNORECASE)
URL_NAME = re.compile(r"url|uri|link|href", re.IGNORECASE)
PHONE_NAME = re.compile(r"phone|mobile|tel", re.IGNORECASE)
DATE_NAME = re.compile(r"(^|_)(date|day)$|Date$|^when$", re.IGNORECASE)
MONEY_NAME = re.compile(r"amount|price|total|cost|balance|fee|value|sum|cents|salary|budget|"
                        r"(^|_)(discount|tax|rate|percent|score|weight|ratio)$|"
                        r"(?-i:Discount|Tax|Rate|Percent|Score|Weight|Ratio)$", re.IGNORECASE)
AGE_NAME = re.compile(r"(^|_)age$|(?-i:Age)$", re.IGNORECASE)
UNIT_NAME = re.compile(r"(^|_)(kg|g|grams?|kilos?|lbs?|cm|mm|km|metres?|meters?|miles?|ms|secs|mins|eur|usd|pct|"
                       r"width|height|depth|radius|diameter|lat|lon|lng|latitude|longitude|temp|temperature|speed|"
                       r"distance|volume|area|celsius|fahrenheit|kelvin|watts?|volts?|litres?|liters?)$|"
                       r"(?-i:Kg|Cm|Mm|Km|Width|Height|Depth|Radius|Lat|Lon|Lng|Speed|Distance|Volume)$", re.IGNORECASE)
COUNT_NAME = re.compile(r"(^|_)(n|k|count|size|limit|qty|quantity|times|length|len|max|min|level|index|page|"
                        r"per_page|offset|year|month|hour|minutes?|seconds?)$|(?-i:Count|Size|Limit|Length|Index)$",
                        re.IGNORECASE)
BOOL_NAME = re.compile(r"^(is|has|use|allow|enable|should|with|include|skip|strict|verbose|force)(?=_|(?-i:[A-Z])|$)",
                       re.IGNORECASE)                     # "use_cache", "useCache", "strict"; not "user"
LIST_NAME = re.compile(r"(s|_list|items|values|records|rows|entries|data)$", re.IGNORECASE)

STRING_PALETTES = (
    (EMAIL_NAME, ["anna@example.com", "", "anna@", "anna@example.c", "anna example@mail.com"]),
    (PASSWORD_NAME, ["Secret123", "", "secret123", "SecretABC", "Secret 123", "Sec1"]),
    (URL_NAME, ["https://example.com/a", "", "example"]),
    (PHONE_NAME, ["+39 055 1234567", "", "12ab"]),
    (DATE_NAME, ["2026-03-01", "", "2026-02-30"]),
)
GENERIC_STRINGS = ["abc", "", " "]


def dec(text: str) -> dict:
    return {"$": "dec", "v": str(text)}


def obj(mapping: dict) -> dict:
    return {"$": "obj", "v": dict(mapping)}


def tag(value) -> str:
    return value.get("$", "") if isinstance(value, dict) else ""


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def render(value, language: str = PY) -> str:
    """The value as the test's language writes it."""
    kind = tag(value)
    if kind == "dec":
        return f"Decimal('{value['v']}')" if language == PY else str(value["v"])
    if kind == "undef":
        return "None" if language == PY else "undefined"
    if kind == "ret":
        return f"<id {value['v'] + 1} made>"
    if kind == "obj":
        items = value["v"].items()
        if language == PY:
            return "{" + ", ".join(f"{k!r}: {render(v, PY)}" for k, v in items) + "}"
        return "{ " + ", ".join(f"{k}: {render(v, JS)}" for k, v in items) + " }" if value["v"] else "{}"
    if kind in ("date", "dt", "time", "td"):
        from engine.coding.assist.test_evidence.temporal import render as render_time
        return render_time(value, language)
    if kind == "new":
        return _render_new(value, language)
    if kind == "tuple":
        parts = [render(v, language) for v in value["v"]]
        if language == PY:
            return "(" + ", ".join(parts) + ("," if len(parts) == 1 else "") + ")"
        return "[" + ", ".join(parts) + "]"
    if isinstance(value, list):
        return "[" + ", ".join(render(v, language) for v in value) + "]"
    if isinstance(value, str) and len(value) > LONG_STRING:
        return _long_string(value, language)
    if language == PY:
        return repr(value)
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return repr(value)


def _render_new(value: dict, language: str) -> str:
    """Tariff(hourly_rate=Decimal('2.50'), ...) / new Card("alpha", 3) / Rule.from_text('...')."""
    args = [render(a, language) for a in value.get("args") or []]
    args += [f"{k}={render(v, language)}" for k, v in (value.get("kw") or {}).items()]
    name = value["cls"] + (f".{value['fn']}" if value.get("fn") else "")
    if value.get("free"):
        name = value["fn"]
    prefix = "new " if language != PY and not value.get("fn") else ""
    return f"{prefix}{name}({', '.join(args)})"


def _long_string(text: str, language: str) -> str:
    """A long sample written as the test would build it: 'a' * 243 + '@example.com'."""
    match = max(re.finditer(r"(.)\1*", text), key=lambda m: len(m.group(0)))
    run, char = len(match.group(0)), match.group(1)
    head, tail = text[:match.start()], text[match.end():]
    if run < 20:
        return render(text[:LONG_STRING], language) + " ..."
    parts = [render(head, language)] if head else []
    parts.append(f"{render(char, language)} * {run}" if language == PY else f"{render(char, language)}.repeat({run})")
    parts += [render(tail, language)] if tail else []
    return " + ".join(parts)


def render_args(args: list, language: str = PY) -> str:
    return ", ".join(render(a, language) for a in args)


# --------------------------------------------------------------------------- #
# Numbers
# --------------------------------------------------------------------------- #

@dataclass
class Boundary:
    """`subject OP value` in the module: subject is a parameter name; measure "value", "length" or "decimals"."""
    subject: str
    value: str
    measure: str = "value"


@dataclass
class NumberStyle:
    decimal: bool = False        # Decimal (Python) values
    scale: str = "1"             # the smallest step ("0.01" for money in Decimal, "1" for integers)
    floats: bool = False


def _number(text: str) -> Decimal | None:
    try:
        return Decimal(str(text))
    except (InvalidOperation, ValueError):
        return None


def _emit(number: Decimal, style: NumberStyle):
    if style.decimal:
        return dec(format(number, "f"))
    if number == number.to_integral_value() and not style.floats:
        return int(number)
    return float(number)


def boundary_numbers(boundaries: list[Boundary], style: NumberStyle) -> list:
    """C - u, C, C + u, half-way (the rounding or whole-number case) and, for decimals, one more digit."""
    unit = _number(style.scale) or Decimal(1)
    found: list = []
    for boundary in boundaries:
        if boundary.measure != "value":
            continue
        value = _number(boundary.value)
        if value is None:
            continue
        candidates = [value - unit, value, value + unit]
        candidates.append(value + unit * 50 if style.decimal and unit < 1 else value + Decimal("0.5"))
        for number in candidates:
            item = _emit(number, style)
            if item not in found:
                found.append(item)
    return found


def decimals_samples(boundaries: list[Boundary], style: NumberStyle, base) -> list:
    """A `x has more than N decimals` check: a value with N and one with N + 1 decimals."""
    found = []
    for boundary in boundaries:
        if boundary.measure != "decimals":
            continue
        places = _number(boundary.value)
        if places is None or places < 0 or places > 6:
            continue
        whole = Decimal(1) if base is None else (_number(base.get("v")) if tag(base) == "dec" else _number(base)) or 1
        for digits in (int(places), int(places) + 1):
            number = whole + Decimal(1).scaleb(-digits) if digits else whole
            item = dec(format(number, "f")) if style.decimal else float(number)
            if item not in found:
                found.append(item)
    return found


def name_numbers(name: str, style: NumberStyle) -> list:
    if AGE_NAME.search(name):
        plain = [30, 0, -1]
    elif MONEY_NAME.search(name):
        plain = [100, 0, -1]
    elif COUNT_NAME.search(name):
        plain = [3, 0, -1]
    else:
        plain = [1, 0, -1]
    return [_emit(Decimal(n), style) for n in plain]


def big_number(boundaries: list[Boundary], style: NumberStyle, plain):
    """The amount of a "rich" prepared object: ten times the largest boundary (None without boundaries)."""
    values = [_number(b.value) for b in boundaries if b.measure == "value"]
    values = [v for v in values if v is not None and v > 0]
    if not values:
        return None
    big = _emit(max(values) * 10, style)
    return None if big == plain else big


# --------------------------------------------------------------------------- #
# Strings
# --------------------------------------------------------------------------- #

def _sized(text: str, length: int) -> str:
    """A version of `text` with exactly `length` characters (the local part of an e-mail is padded or cut)."""
    if length < 0 or length > 5000:
        return text
    if "@" in text:
        local, domain = text.split("@", 1)
        room = length - len(domain) - 1
        if room >= 1:
            return (local + "a" * room)[:room] + "@" + domain
    return (text + "a" * length)[:length]


def string_samples(name: str, boundaries: list[Boundary]) -> list:
    return [text for text, _ in string_samples_marked(name, boundaries)]


def string_samples_marked(name: str, boundaries: list[Boundary], valid: str | None = None) -> list[tuple[str, bool]]:
    """string_samples with a flag: True for a sample built on a length boundary (always worth a line). valid: the
    text the length samples are built from (default: the palette's first)."""
    palette = next((list(values) for pattern, values in STRING_PALETTES if pattern.search(name)), None)
    if palette is None:
        palette = list(GENERIC_STRINGS) if valid is None else []
    valid = palette[0] if valid is None else valid
    found = list(palette)                       # the palette first: a length boundary never pushes it out
    edges: set[str] = set()
    for boundary in boundaries:
        if boundary.measure != "length":
            continue
        limit = _number(boundary.value)
        if limit is None:
            continue
        for length in (int(limit) - 1, int(limit), int(limit) + 1):
            if length >= 0:
                text = _sized(valid, length)
                if text not in found:
                    found.append(text)
                    edges.add(text)
    return [(text, text in edges) for text in found]


# --------------------------------------------------------------------------- #
# One parameter
# --------------------------------------------------------------------------- #

@dataclass
class ParamSamples:
    name: str
    values: list = field(default_factory=list)       # the first one is the "normal" value
    identifier: bool = False                         # an identifier of a stored thing ("account", "key")
    numeric: bool = False
    big: object = None                               # the amount of the rich prepared object (numbers only)
    edges: list = field(default_factory=list)        # samples built on a boundary (always worth a line)
    by_id: dict = field(default_factory=dict)        # objects: identifier -> the normal object with that identifier
    explore: dict | None = None                      # how the harness may walk it between two samples
    choice: int = 0                                  # the first `choice` values are the literals the code accepts


def kind_of(name: str, annotation: str = "", default=None) -> str:
    """str | number | bool | list | dict | callable | any, from the annotation, then the default, then the name."""
    text = (annotation or "").replace("typing.", "").strip("'\" ")
    if re.search(r"\b(Callable|function)\b", text):
        return "callable"
    for pattern, kind in ((r"\bstr\b|string", "str"), (r"\b(int|float|Decimal|number|Number)\b", "number"),
                          (r"\bbool\b|boolean", "bool"), (r"\b(list|List|Sequence|Iterable|tuple)\b|\[\]", "list"),
                          (r"\b(dict|Dict|Mapping)\b|object", "dict")):
        if text and re.search(pattern, text):
            return kind
    if isinstance(default, bool):
        return "bool"
    if isinstance(default, (int, float)) or tag(default) == "dec":
        return "number"
    if isinstance(default, str):
        return "str"
    if re.search(r"(^|_)(fn|func|callback|cb|handler|listener|hook)$|(Fn|Callback|Handler|Listener)$", name):
        return "callable"
    if BOOL_NAME.match(name):
        return "bool"
    if AGE_NAME.search(name) or MONEY_NAME.search(name) or COUNT_NAME.search(name) or UNIT_NAME.search(name):
        return "number"
    if ID_NAME.search(name) or any(p.search(name) for p, _ in STRING_PALETTES):
        return "str"
    if re.search(r"(form|data|record|options|opts|config|payload|params|body|row|entry)$", name, re.IGNORECASE):
        return "dict"
    if LIST_NAME.search(name) and len(name) > 3:
        return "list"
    return "str"


def param_samples(name: str, kind: str, boundaries: list[Boundary], style: NumberStyle,
                  keys: list[str] | None = None, key_samples: dict | None = None) -> ParamSamples | None:
    """The samples of one parameter, the normal value first (None: a parameter that cannot be generated)."""
    mine = [b for b in boundaries if b.subject == name]
    if kind == "callable":
        return None
    if kind == "number":
        plain = name_numbers(name, style)
        values = [plain[0]] + boundary_numbers(mine, style) + decimals_samples(mine, style, plain[0]) + plain[1:]
        unique = []
        for value in values:
            if value not in unique:
                unique.append(value)
        return ParamSamples(name, unique[:MAX_SAMPLES + 2], numeric=True, big=big_number(mine, style, plain[0]))
    if kind == "bool":
        return ParamSamples(name, [True, False])
    if kind == "list":
        return ParamSamples(name, [[1, 2, 3], [], [2, 2]])
    if kind == "dict":
        return ParamSamples(name, record_samples(keys or [], key_samples or {}))
    if ID_NAME.search(name) and not any(p.search(name) for p, _ in STRING_PALETTES) and \
            not any(b.measure == "length" for b in mine):           # a length limit: text samples, not identifiers
        return ParamSamples(name, [IDS[0], IDS[1], UNKNOWN_ID], identifier=True)
    marked = string_samples_marked(name, mine)[:MAX_SAMPLES * 2]
    return ParamSamples(name, [text for text, _ in marked], edges=[text for text, edge in marked if edge])


def record_samples(keys: list[str], key_samples: dict) -> list:
    """An object read through keys: every key normal, then one key changed at a time, a field that contains another
    text field's value (the "password contains the user name" kind of rule), and the empty object."""
    if not keys:
        return [obj({}), obj({"name": "abc"})]
    normal = {key: key_samples[key][0] for key in keys if key_samples.get(key)}
    found = [obj(normal)]
    for key in keys:
        for value in (key_samples.get(key) or [])[1:4]:
            found.append(obj({**normal, key: value}))
    texts = [key for key in keys if isinstance(normal.get(key), str) and normal[key]]
    if len(texts) >= 2:
        first, second = texts[0], texts[1]
        word = re.split(r"[^A-Za-z0-9]", normal[first])[0]
        if word:
            found.append(obj({**normal, second: word.capitalize() + normal[second]}))
    found.append(obj({}))
    return found[:MAX_SAMPLES + 3]


def cases(params: list[ParamSamples], cap: int) -> list[list]:
    """The normal tuple, then one parameter changed at a time (round-robin over the parameters, up to `cap`)."""
    return [args for args, _ in varied_cases(params, cap)]


def varied_cases(params: list[ParamSamples], cap: int) -> list[tuple[list, int]]:
    """cases() with the index of the parameter each case changed (-1 for the normal tuple)."""
    if not params:
        return [([], -1)]
    base = [p.values[0] for p in params]
    found: list[tuple[list, int]] = [(base, -1)]
    queues = [[v for v in p.values[1:]] for p in params]
    while len(found) < cap and any(queues):
        for index, queue in enumerate(queues):
            if queue and len(found) < cap:
                found.append((base[:index] + [queue.pop(0)] + base[index + 1:], index))
    return found


def edge_flags(params: list[ParamSamples], built: list[tuple[list, int]]) -> list[bool]:
    """Per case of varied_cases: True when its changed value is a length-boundary sample."""
    return [index >= 0 and args[index] in params[index].edges for args, index in built]


def as_number(value) -> float | None:
    """The value as a number for ordering (None for a non-number)."""
    if tag(value) == "dec":
        try:
            return float(value["v"])
        except ValueError:
            return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


__all__ = ["ID_NAME", "Boundary", "IDS", "JS", "NumberStyle", "PY", "ParamSamples", "UNKNOWN_ID", "as_number", "cases",
           "dec", "kind_of", "obj", "param_samples", "record_samples", "render", "render_args", "string_samples",
           "edge_flags", "varied_cases"]
