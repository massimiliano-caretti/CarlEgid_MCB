"""
The public API of a JavaScript module (ES modules and CommonJS), read at text level without running it
(agent.test_evidence; api.py has the shared types and Python). Strings, comments and regular expressions are
blanked before the source is scanned, so `[a-z]{2,}` never counts as a brace; js_flow.py adds the facts (choices,
dates, parsed texts, imports).
"""

from __future__ import annotations

import re

from engine.coding.assist.test_evidence.api_types import Func, Klass, ModuleApi, Param, named_choices
from engine.coding.assist.test_evidence.values import JS, Boundary, obj


_REGEX_BEFORE = set("(,=:[!&|?{};+-*%<>~^") | {""}


def blank_js(text: str) -> str:
    """The source with the inside of strings, template literals, comments and regex literals replaced by spaces."""
    out = list(text)
    i, n, last = 0, len(text), ""
    while i < n:
        c = text[i]
        if c in "\"'`":
            j, kept = i + 1, set()
            while j < n and text[j] != c:
                if c == "`" and text.startswith("${", j):      # a template's ${...} is code: kept
                    depth, k = 1, j + 2
                    while k < n and depth:
                        depth += {"{": 1, "}": -1}.get(text[k], 0)
                        k += 1
                    kept.update(range(j, k))
                    j = k
                    continue
                j += 2 if text[j] == "\\" else 1
            for k in range(i + 1, min(j, n)):
                if k not in kept:
                    out[k] = " " if text[k] != "\n" else "\n"
            i, last = j + 1, c
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out[i:j] = " " * (j - i)
            i = j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out[i:j] = [ch if ch == "\n" else " " for ch in text[i:j]]
            i = j
            continue
        if c == "/" and (last in _REGEX_BEFORE or re.search(r"\b(return|typeof|in|of)\s*$", text[max(0, i - 8):i])):
            j, klass = i + 1, False
            while j < n and text[j] != "\n" and (text[j] != "/" or klass):
                klass = (klass or text[j] == "[") and text[j] != "]"
                j += 2 if text[j] == "\\" else 1
            if j < n and text[j] == "/":
                for k in range(i + 1, j):
                    out[k] = " "
                i, last = j + 1, "/"
                continue
        if not c.isspace():
            last = c
        i += 1
    return "".join(out)


def _matching(blank: str, start: int, opening: str = "{", closing: str = "}") -> int:
    """Index of the bracket closing the one at `start` (-1 when unbalanced)."""
    depth = 0
    for index in range(start, len(blank)):
        if blank[index] == opening:
            depth += 1
        elif blank[index] == closing:
            depth -= 1
            if depth == 0:
                return index
    return -1


def _split_top(text: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for ch in text:
        depth += ch in "([{"
        depth -= ch in ")]}"
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current)
    return [p.strip() for p in parts if p.strip()]


def _js_literal(text: str):
    text = text.strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return float(text) if "." in text else int(text)
    if text in ("true", "false"):
        return text == "true"
    if text == "null":
        return None
    if re.fullmatch(r"\"[^\"]*\"|'[^']*'", text):
        return text[1:-1]
    if text == "[]":
        return []
    if text == "{}":
        return obj({})
    return None


def _js_params(raw: str, blank: str) -> list[Param]:
    """Parameters from the original text (defaults) split on the blanked text (structure)."""
    params = []
    offset = 0
    for piece in _split_top(blank):
        position = blank.find(piece, offset)
        offset = position + len(piece)
        original = raw[position:position + len(piece)] if position >= 0 else piece
        if original.startswith("..."):
            continue
        if original.startswith("{"):
            close = _matching(piece, 0)
            inner = piece[1:close] if close > 0 else piece[1:]
            options = {}
            for item in _split_top(inner):
                name = item.partition("=")[0].partition(":")[0].strip()
                if name:
                    options[name] = _js_literal(_original_default(original, name))
            params.append(Param("options", options=options, has_default=close > 0 and "=" in piece[close + 1:]))
            continue
        name, sep, default = original.partition("=")
        params.append(Param(name.strip(), default=_js_literal(default) if sep else None, has_default=bool(sep),
                            default_none=bool(sep) and default.strip() in ("null", "undefined")))
    return params


def _original_default(original: str, name: str) -> str:
    match = re.search(rf"\b{re.escape(name)}\s*=\s*([^,}}]+)", original)
    return match.group(1) if match else ""


_JS_FUNCTION = re.compile(r"(?:^|\n)\s*(export\s+(?:default\s+)?)?(async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(")
_JS_ARROW = re.compile(r"(?:^|\n)\s*(export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(async\s+)?"
                       r"(?:function\s*\*?\s*[\w$]*\s*)?\(")
_JS_CLASS = re.compile(r"(?:^|\n)\s*(export\s+(?:default\s+)?)?class\s+([A-Za-z_$][\w$]*)[^{]*\{")
_JS_METHOD = re.compile(r"(?:^|\n)\s*(static\s+)?(async\s+)?(#?[A-Za-z_$][\w$]*)\s*\(")
_JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "function", "with", "else"}
_JS_COMPARE = re.compile(r"([A-Za-z_$][\w$]*(?:\.length)?)\s*(<=|>=|<|>|===|!==)\s*(-?\d+(?:\.\d+)?|[A-Za-z_$][\w$]*)")
_JS_COMPARE_REVERSED = re.compile(r"(-?\d+(?:\.\d+)?)\s*(<=|>=|<|>)\s*([A-Za-z_$][\w$]*(?:\.length)?)")


def _js_exports(blank: str) -> set[str]:
    names = set()
    for match in re.finditer(r"export\s*\{([^}]*)\}", blank):
        for item in match.group(1).split(","):
            names.add(item.split(" as ")[-1].strip())
    for match in re.finditer(r"module\.exports\s*=\s*\{([^}]*)\}", blank):
        for item in match.group(1).split(","):
            names.add(item.split(":")[0].strip())
    names |= set(re.findall(r"(?:module\.)?exports\.([A-Za-z_$][\w$]*)\s*=", blank))
    return {n for n in names if n}


def _js_func(name: str, raw: str, blank: str, paren: int, is_async: bool, offset: int = 0,
             bodies: dict | None = None) -> Func | None:
    close = _matching(blank, paren, "(", ")")
    if close < 0:
        return None
    params = _js_params(raw[paren + 1:close], blank[paren + 1:close])
    shown = " ".join(raw[paren + 1:close].split())
    func = Func(name, params, f"{name}({shown})", raw.count("\n", 0, paren) + 1, is_async)
    if bodies is not None:                                  # where its body is, in the whole module's text
        brace = blank.find("{", close)
        arrow = blank.find("=>", close)
        line_end = blank.find("\n", close)
        if brace >= 0 and (arrow < 0 or brace < (line_end if line_end >= 0 else len(blank)) or arrow > brace):
            end = _matching(blank, brace)
            bodies[id(func)] = (offset + brace, offset + (end if end > 0 else len(blank)))
        else:
            bodies[id(func)] = (offset + close, offset + (line_end if line_end >= 0 else len(blank)))
    return func


def javascript_api(rel: str, text: str) -> ModuleApi | None:
    blank = blank_js(text)
    api = ModuleApi(rel, JS)
    exported = _js_exports(blank)
    api.commonjs = "module.exports" in blank or bool(re.search(r"\bexports\.\w+\s*=", blank))
    taken: list[tuple[int, int]] = []
    bodies: dict = {}
    for match in _JS_CLASS.finditer(blank):
        name = match.group(2)
        start = match.end() - 1
        end = _matching(blank, start)
        if end < 0:
            continue
        taken.append((start, end))
        if not (match.group(1) or name in exported):
            continue
        body_blank, init, methods, factories = blank[start + 1:end], None, [], []
        depth_zero = _top_level_spans(body_blank)
        for method in _JS_METHOD.finditer(body_blank):
            if not depth_zero(method.start(3)) or method.group(3) in _JS_KEYWORDS:
                continue
            func = _js_func(method.group(3), text[start + 1:end], body_blank, method.end() - 1, bool(method.group(2)),
                            start + 1, bodies)
            if func is None:
                continue
            if func.name == "constructor":
                init = func
            elif not func.name.startswith(("#", "_")):
                (factories if method.group(1) else methods).append(func)
        props = [g.group(1) for g in re.finditer(r"(?:^|\n)\s*get\s+([A-Za-z_$][\w$]*)\s*\(", body_blank)
                 if depth_zero(g.start(1)) and not g.group(1).startswith("_")]
        exception = bool(re.match(r"\s*extends\s+[\w.]*Error\b", blank[match.end(2):start]))
        checks = init is not None and bool(re.search(r"\bthrow\b|\bif\s*\(", blank[bodies[id(init)][0]:
                                                                                   bodies[id(init)][1]]))
        api.classes.append(Klass(name, init, methods, blank.count("\n", 0, start) + 1, factories, props, False,
                                 exception, checks))
    inside = lambda index: any(a <= index <= b for a, b in taken)          # noqa: E731
    for pattern, export_group, name_group, async_group in ((_JS_FUNCTION, 1, 3, 2), (_JS_ARROW, 1, 2, 3)):
        for match in pattern.finditer(blank):
            name = match.group(name_group)
            if inside(match.start(name_group)) or not (match.group(export_group) or name in exported):
                continue
            func = _js_func(name, text, blank, match.end() - 1, bool(match.group(async_group)), 0, bodies)
            if func is not None and not name.startswith("_"):
                api.functions.append(func)
    _js_keys_and_boundaries(api, blank, text)
    try:
        _js_facts(api, blank, text, bodies)
    except Exception:                                    # a help: the plain reading stays
        pass
    return api


def _js_facts(api: ModuleApi, blank: str, text: str, bodies: dict) -> None:
    from engine.coding.assist.test_evidence import js_flow
    defaults = {b.subject: b.value for b in api.boundaries}
    for name, value in re.findall(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(-?\d+(?:\.\d+)?)\s*;", blank):
        defaults[name] = value
    for name, constant in re.findall(r"\b([A-Za-z_$][\w$]*)\s*=\s*([A-Z_][A-Z0-9_]*)\b", blank):
        if constant in defaults:
            defaults.setdefault(name, defaults[constant])
    js_flow.imports(api, blank, text)
    members, tables = js_flow.constants(blank, text)
    js_flow.choices(api, blank, text, members)
    named_choices(api, members, js_flow.lookups(blank))
    js_flow.math_bounds(api, blank, defaults)
    dated = js_flow.dates(api, blank, defaults)
    regexes = js_flow.regex_constants(text, blank)
    every = api.functions + [m for k in api.classes for m in k.methods + k.factories + ([k.init] if k.init else [])]
    for func in every:
        start, end = bodies.get(id(func), (0, 0))
        for param in func.params:
            if param.options:
                continue
            param.attrs = list(param.keys)
            if param.name in dated:
                param.temporal = dated[param.name]
            elif end > start:
                param.format = js_flow.text_format(param.name, blank[start:end], text[start:end], regexes)
    js_flow.propagate(api.functions + [m for k in api.classes for m in k.methods], bodies, blank)


def _top_level_spans(body: str):
    """depth(index) == 0 inside a class body (methods are at depth 0, their bodies deeper)."""
    depths, depth = [], 0
    for ch in body:
        depths.append(depth)
        depth += ch == "{"
        depth -= ch == "}"
    return lambda index: 0 <= index < len(depths) and depths[index] == 0


def _js_keys_and_boundaries(api: ModuleApi, blank: str, text: str) -> None:
    defaults = {}
    for func in api.functions + [m for k in api.classes for m in k.methods + ([k.init] if k.init else [])]:
        for param in func.params:
            defaults.update({k: v for k, v in param.options.items() if isinstance(v, (int, float))})
            if isinstance(param.default, (int, float)) and not isinstance(param.default, bool):
                defaults[param.name] = param.default
            if not param.options:
                keys = []
                for key in re.findall(rf"\b{re.escape(param.name)}\.([A-Za-z_$][\w$]*)\b(?!\s*\()", blank):
                    if key not in keys and key != "length":
                        keys.append(key)
                param.keys = keys[:6]
    for name, value in re.findall(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(-?\d+(?:\.\d+)?)\s*;", blank):
        defaults[name] = float(value) if "." in value else int(value)
    every = api.functions + [m for k in api.classes for m in k.methods + ([k.init] if k.init else [])]
    params = {p.name for f in every for p in f.params}
    params |= {name for f in every for p in f.params for name in p.options}
    for name, constant in re.findall(r"\b([A-Za-z_$][\w$]*)\s*=\s*([A-Z_][A-Z0-9_]*)\b", blank):
        if constant in defaults:                          # { cutoffHour = CUTOFF_HOUR } = {}
            defaults.setdefault(name, defaults[constant])
    found: list[Boundary] = []

    def add(subject: str, value: str) -> None:
        name, _, length = subject.partition(".")
        number = value if re.fullmatch(r"-?\d+(\.\d+)?", value) else str(defaults.get(value, ""))
        if name in params and number:
            boundary = Boundary(name, number, "length" if length == "length" else "value")
            if boundary not in found:
                found.append(boundary)

    for subject, _, value in _JS_COMPARE.findall(blank):
        add(subject, value)
    for value, _, subject in _JS_COMPARE_REVERSED.findall(blank):
        add(subject, value)
    api.boundaries = found


__all__ = ["blank_js", "javascript_api"]
