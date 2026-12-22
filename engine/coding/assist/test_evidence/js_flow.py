"""
What a JavaScript module does with its inputs (agent.test_evidence), read at text level on the source with strings,
comments and regular expressions blanked (js_api.blank_js), the literals read back from the original text:

  imports      `import { Card } from "./card.js"`, `const { Card } = require("./card")`: name -> project file
  choices      `kind === "dvd"`, `["a", "b"].includes(x)`, `COLUMNS.includes(x)`, `RATES[zone]`, `case "x":`
  boundaries   `Math.min(255, x)` / `Math.max(0, x)` as well as the comparisons api.py already reads
  dates        a parameter read with Date getters (`d.getUTCDay()`, `t.getHours()`) is a Date; the getters compared
               with numbers (`day === 0 || day === 6`, `getUTCHours() >= cutoffHour`) give the parts to probe; the
               UTC getters make the samples UTC instants
  texts        `s.split(",")`, `const [a, b] = s.split(":")`, `/^#?([0-9a-f]{6})$/i.test(s)`, `s.match(RE)`,
               `parseInt(parts[1], 10)`, `Number(x)`: the format texts.py builds samples from
  classes      getters (read like attributes), `extends Error`, a constructor that checks its arguments
Best effort, never raises.
"""

from __future__ import annotations

import posixpath
import re

from engine.coding.assist.test_evidence.values import Boundary

IDENT = r"[A-Za-z_$][\w$]*"
STRING = r"""(?:"([^"\\\n]*)"|'([^'\\\n]*)')"""
GETTER_PARTS = {"Day": "getday", "Hours": "hour", "Minutes": "minute", "Date": "day", "Month": "month"}
CLOCK_GETTERS = {"Hours", "Minutes", "Seconds", "Time", "Milliseconds"}
CONVERT = {"parseInt": "int", "Number": "float", "parseFloat": "float"}


def _code(blank: str, raw: str, index: int) -> bool:
    """The character at index is code (not inside a string, comment or regex literal)."""
    return 0 <= index < len(blank) and blank[index] == raw[index] and not raw[index].isspace()


def _strings_in(raw: str) -> list[str]:
    return [a or b for a, b in re.findall(STRING, raw)]


def imports(api, blank: str, raw: str) -> None:
    folder = posixpath.dirname(api.path)
    patterns = (rf"import\s*\{{([^}}]*)\}}\s*from\s*{STRING}", rf"import\s+({IDENT})\s+from\s*{STRING}",
                rf"(?:const|let|var)\s*\{{([^}}]*)\}}\s*=\s*require\(\s*{STRING}\s*\)",
                rf"(?:const|let|var)\s+({IDENT})\s*=\s*require\(\s*{STRING}\s*\)")
    for pattern in patterns:
        for match in re.finditer(pattern, raw):
            if not _code(blank, raw, match.start()):
                continue
            source = match.group(2) or match.group(3)
            if not source or not source.startswith("."):
                continue
            target = posixpath.normpath(posixpath.join(folder, source))
            for item in match.group(1).split(","):
                name = re.split(r"\s+as\s+|\s*:\s*", item.strip())[-1].strip()
                if re.fullmatch(IDENT, name):
                    api.imports[name] = target


def _collection(blank: str, raw: str, start: int) -> tuple[list, dict]:
    """(strings of an array literal / keys of an object literal, numbers by position) from the bracket at start."""
    opening = blank[start]
    closing = {"[": "]", "{": "}"}[opening]
    depth, end = 0, -1
    for index in range(start, len(blank)):
        depth += blank[index] == opening
        depth -= blank[index] == closing
        if depth == 0:
            end = index
            break
    if end < 0:
        return [], {}
    body = raw[start + 1:end]
    if opening == "[":
        numbers = {}
        for row in re.findall(r"\[([^\[\]]*)\]", body):
            for position, cell in enumerate(row.split(",")):
                if re.fullmatch(r"\s*-?\d+(?:\.\d+)?\s*", cell):
                    numbers.setdefault(position, []).append(cell.strip())
        return _strings_in(body), numbers
    keys = re.findall(rf"(?:^|[,{{\s])(?:({IDENT})|{STRING})\s*:", body)
    values = re.findall(r":\s*(-?\d+(?:\.\d+)?)\s*(?:,|$)", body)
    return [k[0] or k[1] or k[2] for k in keys], {0: values}


def constants(blank: str, raw: str) -> tuple[dict, dict]:
    """(name -> literal members, name -> {position: numbers}) of array / object / Set constants."""
    members, tables = {}, {}
    for match in re.finditer(rf"(?:const|let|var)\s+({IDENT})\s*=\s*(?:Object\.freeze\(\s*|new Set\(\s*)?([\[{{])",
                             blank):
        found, numbers = _collection(blank, raw, match.end() - 1)
        if found:
            members[match.group(1)] = found
        if any(numbers.values()):
            tables[match.group(1)] = numbers
    return members, tables


def choices(api, blank: str, raw: str, members: dict) -> None:
    def add(name: str, values: list) -> None:
        values = [v for v in values if v not in ("", None)]         # x === "": an emptiness check, not a choice
        if not values:
            return
        mine = api.choices.setdefault(name, [])
        for value in values:
            if value not in mine and len(mine) < 12:
                mine.append(value)

    for match in re.finditer(rf"({IDENT})\s*(?:===|!==|==|!=)\s*{STRING}", raw):
        before = raw[max(0, match.start() - 8):match.start()]
        if _code(blank, raw, match.start()) and not re.search(r"typeof\s*$", before):
            add(match.group(1), [match.group(2) if match.group(2) is not None else match.group(3)])
    for match in re.finditer(rf"{STRING}\s*(?:===|!==|==|!=)\s*({IDENT})", raw):
        if _code(blank, raw, match.start(3)):
            add(match.group(3), [match.group(1) if match.group(1) is not None else match.group(2)])
    for match in re.finditer(rf"(\[[^\]\n]*\]|{IDENT})\.includes\(\s*({IDENT})\s*\)", raw):
        if not _code(blank, raw, match.start(2)):
            continue
        source = match.group(1)
        add(match.group(2), _strings_in(source) if source.startswith("[") else
            [m for m in members.get(source, []) if isinstance(m, str)])
    for match in re.finditer(rf"({IDENT})\s*\[\s*({IDENT})\s*\]", blank):
        if match.group(1) in members:
            add(match.group(2), members[match.group(1)])
    for match in re.finditer(rf"({IDENT})\s+in\s+({IDENT})\b", blank):
        if match.group(2) in members:
            add(match.group(1), members[match.group(2)])
    for match in re.finditer(rf"switch\s*\(\s*({IDENT})\s*\)\s*\{{", blank):
        body_end = blank.find("}", match.end())
        add(match.group(1), [a or b for a, b in re.findall(rf"case\s+{STRING}\s*:", raw[match.end():body_end])])


def lookups(blank: str) -> list[tuple[str, str]]:
    """(parameter, holder) of `x.columns.indexOf(p)` / `.includes(p)` / `.has(p)` / `.get(p)` / `x.columns[p]`."""
    found = re.findall(rf"\.({IDENT})\.(?:indexOf|includes|has|get)\(\s*({IDENT})\s*\)", blank)
    found += re.findall(rf"\.({IDENT})\[\s*({IDENT})\s*\]", blank)
    return [(param, holder) for holder, param in found]


def math_bounds(api, blank: str, defaults: dict) -> None:
    for match in re.finditer(rf"Math\.(?:min|max)\(\s*(-?\d+(?:\.\d+)?|{IDENT})\s*,\s*({IDENT})\s*\)|"
                             rf"Math\.(?:min|max)\(\s*({IDENT})\s*,\s*(-?\d+(?:\.\d+)?|{IDENT})\s*\)", blank):
        pairs = [(match.group(2), match.group(1)), (match.group(3), match.group(4))]
        for subject, bound in pairs:
            if not subject or not bound:
                continue
            number = bound if re.fullmatch(r"-?\d+(\.\d+)?", bound) else defaults.get(bound)
            if number is not None and not re.fullmatch(r"-?\d+(\.\d+)?", subject):
                item = Boundary(subject, str(number))
                if item not in api.boundaries:
                    api.boundaries.append(item)


def dates(api, blank: str, defaults: dict) -> dict[str, str]:
    """name -> "date" / "datetime" for every name read with Date getters; the compared parts into api.time."""
    used: dict[str, set] = {}
    for match in re.finditer(rf"({IDENT})\.(?:get|set)(UTC)?(\w+)\(", blank):
        used.setdefault(match.group(1), set()).add(match.group(3))
        if match.group(2):
            api.time.utc = True
    for match in re.finditer(rf"({IDENT})\.(?:toISOString|valueOf|getTime)\(", blank):
        used.setdefault(match.group(1), set()).add("Time")
    for match in re.finditer(rf"({IDENT})\s+instanceof\s+Date\b", blank):
        used.setdefault(match.group(1), set()).add("Date")
    holders = {}                                                    # const day = d.getUTCDay();
    for match in re.finditer(rf"(?:const|let|var)\s+({IDENT})\s*=\s*{IDENT}\.get(?:UTC)?(Day|Hours|Minutes|Date|Month)"
                             rf"\(\)", blank):
        holders[match.group(1)] = GETTER_PARTS[match.group(2)]
    number = rf"(-?\d+|{IDENT})"
    compared = rf"(?:\.get(?:UTC)?(Day|Hours|Minutes|Date|Month)\(\)|\b({'|'.join(map(re.escape, holders)) or '(?!)'})\b)"
    for match in re.finditer(compared + rf"\s*(?:===|!==|==|!=|<=|>=|<|>)\s*{number}", blank):
        part = GETTER_PARTS.get(match.group(1) or "") or holders.get(match.group(2) or "")
        value = match.group(3)
        value = value if re.fullmatch(r"-?\d+", value) else defaults.get(value)
        if part and value is not None:
            api.time.add_part(part, int(float(value)))
    for match in re.finditer(r"\b(?:get|set)(?:UTC)?Date\(\)\s*[+-]\s*(\d+)", blank):
        api.time.add_duration(int(match.group(1)) * 86400, 86400)
    found = {}
    for name, getters in used.items():
        found[name] = "datetime" if getters & (CLOCK_GETTERS - {"Time"}) or getters == {"Time"} else "date"
    return found


def _regex_source(raw: str, blank: str, index: int) -> tuple[str, str] | None:
    """(pattern, flags) of the regex literal starting at index."""
    if index >= len(raw) or raw[index] != "/":
        return None
    end = index + 1
    while end < len(raw) and not (raw[end] == "/" and blank[end] == "/"):
        end += 1
    if end >= len(raw):
        return None
    flags = re.match(r"[a-z]*", raw[end + 1:]).group(0)
    return raw[index + 1:end].replace("(?<", "(?P<").replace("(?P<=", "(?<=").replace("(?P<!", "(?<!"), flags


def regex_constants(raw: str, blank: str) -> dict[str, str]:
    found = {}
    for match in re.finditer(rf"(?:const|let|var)\s+({IDENT})\s*=\s*/", blank):
        source = _regex_source(raw, blank, match.end() - 1)
        if source:
            found[match.group(1)] = source[0]
    return found


def text_format(name: str, body_blank: str, body_raw: str, regexes: dict) -> dict | None:
    """The format a text parameter is parsed with inside one function body."""
    aliases = {name}
    for match in re.finditer(rf"(?:const|let|var)\s+({IDENT})\s*=\s*({IDENT})\s*\.\s*(?:trim|toLowerCase|"
                             rf"toUpperCase|replace)\(", body_blank):
        if match.group(2) in aliases:
            aliases.add(match.group(1))
    names = "|".join(map(re.escape, aliases))
    for match in re.finditer(rf"(/)?(?:({IDENT}))?\s*\.\s*(?:test|exec)\(\s*(?:{names})\b", body_blank):
        start = match.start()
        literal = None
        if body_raw[start] == "/":                          # the closing slash: the literal starts at the opening one
            opening = body_blank.rfind("/", 0, start)
            literal = _regex_source(body_raw, body_blank, opening) if opening >= 0 else None
        pattern = literal[0] if literal else regexes.get(match.group(2) or "")
        if pattern and (pattern.startswith("^") or pattern.endswith("$")):     # a whole-text format, not "contains"
            return {"t": "re", "re": pattern, "groups": {}}
    for match in re.finditer(rf"\b(?:{names})\b(?:\s*\.\s*(?:trim|toLowerCase|toUpperCase)\(\))*\s*\.\s*"
                             rf"(match|split)\(\s*", body_blank):
        index = match.end()
        argument = body_raw[index:index + 200]
        if match.group(1) == "match":
            literal = _regex_source(body_raw, body_blank, index)
            ident = re.match(IDENT, argument)
            pattern = literal[0] if literal else regexes.get(ident.group(0)) if ident else None
            if pattern and (pattern.startswith("^") or pattern.endswith("$")):
                return {"t": "re", "re": pattern, "groups": {}}
            continue
        literal = re.match(STRING, argument)
        sep = (literal.group(1) or literal.group(2)) if literal else " "
        if sep == "\n" or argument.startswith(("/\\r?\\n/", "/\\n/")):
            return {"t": "lines", "item": {"t": "split", "sep": ",", "fields": [None, None], "names": ["", ""]},
                    "skip": []}
        holder = re.search(rf"(?:const|let|var)\s+(\[[^\]]*\]|{IDENT})\s*=\s*[^;\n]*$", body_blank[:match.start()])
        fields = []
        if holder and holder.group(1).startswith("["):
            field_names = [f.strip() for f in holder.group(1)[1:-1].split(",")]
        else:
            parts = holder.group(1) if holder else ""
            indices = [int(i) for i in re.findall(rf"\b{re.escape(parts)}\[(\d)\]", body_blank)] if parts else []
            field_names = [""] * (max(indices, default=1) + 1)
        for index_field, field in enumerate(field_names):
            kind = None
            for converter, label in CONVERT.items():
                if field and re.search(rf"{converter}\(\s*{re.escape(field)}\b", body_blank) or \
                        holder and not holder.group(1).startswith("[") and \
                        re.search(rf"{converter}\(\s*{re.escape(holder.group(1))}\[{index_field}\]", body_blank):
                    kind = {"t": "num", "kind": label}
            fields.append(kind)
        return {"t": "split", "sep": sep, "fields": fields, "names": field_names}
    for converter, label in CONVERT.items():
        if re.search(rf"{converter}\(\s*(?:{names})\b", body_blank):
            return {"t": "num", "kind": label, "name": name}
    return None


def propagate(functions: list, bodies: dict, blank: str) -> None:
    """A parameter handed to a module function whose parameter is a date / a parsed text is one too (start ->
    startOfDay(start), text -> parseHex(text))."""
    by_name = {f.name: f for f in functions}
    for _ in range(2):
        for func in functions:
            start, end = bodies.get(id(func), (0, 0))
            body = blank[start:end]
            for param in func.params:
                if param.temporal or param.format or param.options:
                    continue
                for call in re.finditer(rf"\b({IDENT})\(([^()]*)\)", body):
                    callee = by_name.get(call.group(1))
                    if callee is None or callee is func:
                        continue
                    args = [a.strip() for a in call.group(2).split(",")]
                    if param.name in args:
                        position = args.index(param.name)
                        if position < len(callee.params):
                            target = callee.params[position]
                            param.temporal = param.temporal or target.temporal
                            param.format = param.format or target.format


__all__ = ["propagate", "choices", "constants", "lookups", "dates", "imports", "math_bounds", "regex_constants",
           "text_format"]
