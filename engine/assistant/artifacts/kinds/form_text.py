"""
The form kind's data: its simple source, the forgiving reader of a JSON one, and the checks of its formulas.

  form.md   '# Title', an optional plain line under it (what the form is for), then one line per field and per result:
              field: <name> | <label> | <type> | <default> | <hint>
              out: <label> | <formula> | <format>
            types: number, text, select(a, b, c) (an option may be 'Label=value'), slider(min, max, step), date,
            check; formats: number, integer, euro (or any currency code: USD, GBP, CHF), percent, date, text.
            Forgiven: no 'field:' / 'out:' word when the line says it all, the name left out (made from the label),
            the type left out (a number default makes it a number), the default left out, 'Label = formula' for a
            result, Italian words (campo, risultato, numero, scelta, cursore, casella, percentuale), bullets,
            '## Section' headings that group the fields. A formula names fields and results by name, or by label
            (repaired to the name).
  parse(text)      {"title", "subtitle", "fields": [...], "outputs": [...]}; a field {"id", "label", "type",
                   "default", "hint", "section", "options": [{"label", "value"}] (select), "min", "max", "step"
                   (slider and number, None when not given)}; a result {"id", "label", "formula", "format"}
  normalize(value) the same from JSON ({"fields" | "inputs", "outputs" | "results"})
  problems(data)   what the page could not compute: formulas it cannot read, unknown names (the nearest one is
                   suggested), results that depend on themselves
  to_markdown(data)  the data written back as form.md (parse(to_markdown(d)) == d)
"""

from __future__ import annotations

import difflib
import re

from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.form_formula import check, repair, slug

MAX_FIELDS = 60
MAX_OUTPUTS = 30
MAX_TEXT = 120
TYPES = {
    "number": ("number", "numero", "num", "numeric", "numerico", "integer", "int", "float", "decimal", "amount",
               "importo", "money", "valuta", "nombre", "número", "zahl", "getal", "liczba", "cifra"),
    "text": ("text", "testo", "string", "stringa", "texte", "texto", "tekst"),
    "select": ("select", "choice", "choose", "scelta", "menu", "list", "lista", "options", "opzioni", "dropdown",
               "tendina", "choix", "opción", "opcion", "auswahl", "keuze", "wybór", "enum"),
    "slider": ("slider", "range", "cursore", "curseur", "deslizador", "regler", "schuifregelaar", "suwak", "barra"),
    "date": ("date", "data", "fecha", "datum", "giorno", "day"),
    "check": ("check", "checkbox", "bool", "boolean", "yes/no", "sì/no", "si/no", "casella", "spunta", "toggle",
              "switch", "flag", "tick", "vero/falso", "true/false"),
}
_TYPE_OF = {word: name for name, words in TYPES.items() for word in words}
FORMATS = {"number": ("number", "numero", "num", "decimal", "nombre", "número", "zahl", "getal", "liczba"),
           "integer": ("integer", "int", "intero", "whole", "entier", "entero", "ganzzahl"),
           "percent": ("percent", "percentage", "%", "percentuale", "perc", "pct", "pourcentage", "porcentaje",
                       "prozent", "procent"),
           "date": ("date", "data", "fecha", "datum"),
           "text": ("text", "testo", "texte", "texto", "tekst"),
           "EUR": ("euro", "euros", "eur", "€", "currency", "money", "valuta", "soldi"),
           "USD": ("dollar", "dollars", "usd", "$"), "GBP": ("pound", "pounds", "gbp", "£", "sterline"),
           "JPY": ("yen", "jpy", "¥")}
_FORMAT_OF = {word: name for name, words in FORMATS.items() for word in words}
_FIELD = re.compile(r"^(?:field|campo|input|champ|feld|veld|pole|entrada|in)\s*[:=]\s*", re.I)
_OUT = re.compile(r"^(?:out|output|outputs|result|risultato|résultat|resultat|resultado|ergebnis|uitkomst|wynik|calc|"
                  r"calcolo|formula|formule|fórmula)\s*[:=]\s*", re.I)
_BULLET = re.compile(r"^(?:[-*+•·▪◦‣–—]|\d{1,3}[.)])\s+")
_HEADING = re.compile(r"^(#{1,6})\s*(.+?)\s*#*$")
_KIND = re.compile(r"^(?P<word>[^\W\d][\w/ -]*?)\s*(?:[(\[](?P<args>.*)[)\]]|:\s*(?P<listed>.+))?$")
_ASSIGN = re.compile(r"^(?P<label>[^=<>!|]+?)\s*=(?!=)\s*(?P<formula>.+)$")
_YES = {"yes", "y", "sì", "si", "true", "1", "x", "on", "checked", "vero", "oui", "ja", "tak", "da", "ano", "igen"}


def _text(value) -> str:
    return " ".join(str(value).replace("**", "").split())[:MAX_TEXT] if value is not None else ""


def _number(text) -> float | int | None:
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        return text
    found = lenient.number(str(text).strip())
    if not found:
        return None
    value = found[0] * 100 if found[1] == "percent" else found[0]
    value = round(value, 10)
    return int(value) if float(value).is_integer() and abs(value) < 1e15 else value


def _options(args: str) -> list[dict]:
    options = []
    for part in re.split(r"\s*[,;]\s*" if "," in args or ";" in args else r"\s*/\s*", args):
        label, _, given = part.partition("=")
        label = _text(label.strip(" '\""))
        if not label:
            continue
        written = given.strip(" '\"") or label
        number = _number(written)
        options.append({"label": label, "value": number if number is not None else written})
    return options


def kind_of(part: str) -> dict | None:
    """{"type", ...its settings} when the part names a field type ('slider(0, 10, 0.5)', 'select: a, b'), else None."""
    found = _KIND.match(part.strip())
    if not found or found.group("word").strip().lower() not in _TYPE_OF:
        return None
    name = _TYPE_OF[found.group("word").strip().lower()]
    args = (found.group("args") if found.group("args") is not None else found.group("listed") or "").strip()
    field: dict = {"type": name}
    if name == "select":
        field["options"] = _options(args)
    if name in ("slider", "number"):
        bounds = [_number(value) if value.strip() else None                  # 'number(0, , 1000)': no max
                  for value in re.split(r"\s*[,;]\s*|\s+(?:to|a|-)\s+", args.strip())] if args.strip() else []
        field["min"], field["max"], field["step"] = (bounds + [None, None, None])[:3]
    return field


def format_of(part: str) -> str | None:
    word = part.strip().lower()
    if re.fullmatch(r"[a-z]{3}", word) and word.upper() in ("CHF", "CAD", "AUD", "SEK", "NOK", "DKK", "PLN", "CZK",
                                                             "HUF", "RON", "RUB", "UAH", "CNY", "KRW", "INR", "BRL"):
        return word.upper()
    return _FORMAT_OF.get(word)


def _default(field: dict, given: str):
    kind = field["type"]
    if kind == "check":
        return str(given).strip().lower() in _YES
    if kind in ("number", "slider"):
        value = _number(given)
        if kind == "slider":
            low = field["min"] if field["min"] is not None else 0
            high = field["max"] if field["max"] is not None else 100
            field["min"], field["max"] = min(low, high), max(low, high)
            value = min(max(value if value is not None else field["min"], field["min"]), field["max"])
        return value
    if kind == "select":
        values = [option["value"] for option in field["options"]]
        number = _number(given)
        chosen = next((option["value"] for option in field["options"]
                       if str(given).strip().lower() in (option["label"].lower(), str(option["value"]).lower())), None)
        return chosen if chosen is not None else (number if number in values else (values[0] if values else ""))
    if kind == "date":
        text = str(given).strip().lower()
        if text in ("today", "oggi", "now", "hoy", "heute", "aujourd'hui", "vandaag", "dzisiaj"):
            return "today"
        found = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text) or re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", text)
        if not found:
            return ""
        parts = found.groups()
        year, month, day = (parts if len(parts[0]) == 4 else (parts[2], parts[1], parts[0]))
        return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
    return _text(given)


def _field(parts: list[str], section: str) -> dict:
    at = next((index for index in (2, 1, 3) if index < len(parts) and kind_of(parts[index])), None)
    if at is None:                                   # no type: a number default makes a number field
        last = parts[-1] if len(parts) > 1 else ""
        field: dict = {"type": "number" if _number(last) is not None else "text"}
        before, after = (parts[:-1], parts[-1:]) if len(parts) > 1 else (parts, [])
    else:
        field = kind_of(parts[at]) or {}
        before, after = parts[:at], parts[at + 1:]
    label = _text(before[1] if len(before) > 1 else before[0] if before else field["type"].title())
    name = slug(before[0]) if len(before) > 1 else slug(label)
    field.update({"id": name or "field", "label": label, "hint": _text(after[1]) if len(after) > 1 else "",
                  "section": section})
    field.setdefault("min", None), field.setdefault("max", None), field.setdefault("step", None)
    field["default"] = _default(field, after[0] if after else "")
    return field


def _formula_like(text: str) -> bool:
    """A formula the page can read and that computes something ('a*b', '2', not a bare word like 'Area')."""
    return check(repair(text))[1] == "" and re.search(r"[-+*/^()<>=%\d×÷−]", text) is not None


def _output(parts: list[str]) -> dict | None:
    shape = format_of(parts[-1]) if len(parts) > 1 else None
    rest = parts[:-1] if shape else parts
    if len(rest) == 1 and _ASSIGN.match(rest[0]):
        found = _ASSIGN.match(rest[0])
        rest = [found.group("label"), found.group("formula")]
    if len(rest) >= 3:
        name, label, formula = slug(rest[0]), rest[1], rest[2]
    elif len(rest) == 2:
        label, formula = rest
        if _formula_like(label) and not _formula_like(formula):       # 'out: a*b | Area': the formula came first
            label, formula = formula, label
        name = slug(label)
    else:
        label, formula, name = "", rest[0] if rest else "", ""
    if not formula.strip():
        return None
    return {"id": name, "label": _text(label), "formula": formula.strip(), "format": shape or "number"}


def _outputs(parts: list[str]) -> list[dict]:
    found = _output(parts)
    return [found] if found else []


def _unique(items: list[dict], taken: set[str], stem: str) -> None:
    for index, item in enumerate(items, 1):
        name = item["id"] or f"{stem}{index}"
        while name in taken or name in ("true", "false", "and", "or", "not"):
            name = f"{name}_{index}" if not name.endswith(f"_{index}") else name + "_"
        item["id"] = name
        taken.add(name)


def finish(data: dict) -> dict:
    """Names made unique, labels given, formulas repaired (labels written as names, the usual slips)."""
    data["fields"], data["outputs"] = data["fields"][:MAX_FIELDS], data["outputs"][:MAX_OUTPUTS]
    taken: set[str] = set()
    _unique(data["fields"], taken, "field")
    _unique(data["outputs"], taken, "result")
    for index, output in enumerate(data["outputs"], 1):
        output["label"] = output["label"] or output["id"].replace("_", " ").capitalize() or f"Result {index}"
    labels = {item["label"]: item["id"] for item in data["fields"] + data["outputs"] if item["label"]}
    for output in data["outputs"]:
        output["formula"] = repair(output["formula"], labels)
    return data


def parse(text: str) -> dict:
    data: dict = {"title": "", "subtitle": "", "fields": [], "outputs": []}
    section = ""
    for raw in str(text or "").splitlines():
        line = _BULLET.sub("", raw.strip()).strip()
        if not line or line.startswith("<!--"):
            continue
        heading = _HEADING.match(line)
        if heading:
            if len(heading.group(1)) == 1 and not data["title"]:
                data["title"] = _text(heading.group(2))
            else:
                section = _text(heading.group(2))
            continue
        parts = [part.strip() for part in line.split("|")]
        while len(parts) > 1 and not parts[-1]:
            parts.pop()
        if _FIELD.match(line):
            data["fields"].append(_field([part.strip() for part in _FIELD.sub("", line).split("|")], section))
        elif _OUT.match(line):
            data["outputs"].extend(_outputs([part.strip() for part in _OUT.sub("", line).split("|")]))
        elif len(parts) > 1 and any(kind_of(part) for part in parts[1:4]):
            data["fields"].append(_field(parts, section))
        elif (len(parts) > 1 or _ASSIGN.match(line)) and (data["fields"] or data["outputs"]):
            data["outputs"].extend(_outputs(parts))
        elif not data["fields"] and not data["outputs"] and not data["subtitle"]:
            data["subtitle"] = _text(line)
    return finish(data)


def normalize(value) -> dict:
    """The data of a JSON source: {"title", "fields" | "inputs", "outputs" | "results"} (or a list of fields)."""
    given = value if isinstance(value, dict) else {"fields": value if isinstance(value, list) else []}
    data: dict = {"title": _text(given.get("title") or given.get("name") or ""),
                  "subtitle": _text(given.get("subtitle") or given.get("description") or ""), "fields": [],
                  "outputs": []}
    for item in given.get("fields") or given.get("inputs") or []:
        if not isinstance(item, dict):
            continue
        written = str(item.get("type") or item.get("kind") or "")
        options = item.get("options") or item.get("choices")
        if isinstance(options, list):
            written = "select(" + ", ".join(f"{o.get('label', o.get('value'))}={o.get('value', o.get('label'))}"
                                            if isinstance(o, dict) else str(o) for o in options) + ")"
        elif (written.lower() in TYPES["slider"] or "min" in item) and "(" not in written:
            written = f"{written or 'slider'}({item.get('min', '')}, {item.get('max', '')}, {item.get('step', '')})"
        default = item.get("default", item.get("value", ""))
        written = written or ("check" if isinstance(default, bool) else "number" if _number(default) is not None
                              else "text")
        parts = [str(item.get("id") or item.get("name") or ""), str(item.get("label") or ""), written,
                 "" if default is None else str(default).lower() if isinstance(default, bool) else str(default),
                 str(item.get("hint") or "")]
        if not parts[0] or not parts[1]:
            parts = parts[1:] if parts[1] else [parts[0]] + parts[2:]
        data["fields"].append(_field(parts, _text(item.get("section") or "")))
    for item in given.get("outputs") or given.get("results") or []:
        if isinstance(item, dict):
            data["outputs"].extend(_outputs([str(item.get("id") or slug(item.get("label") or "")),
                                             str(item.get("label") or ""),
                                             str(item.get("formula") or item.get("expression") or ""),
                                             str(item.get("format") or "number")]))
    return finish(data)


def _depends(data: dict) -> dict[str, list[str]]:
    return {output["id"]: check(output["formula"])[0] for output in data["outputs"]}


def problems(data: dict, path: str = "form.md") -> list[str]:
    known = {item["id"] for item in data["fields"] + data["outputs"]}
    found = []
    for output in data["outputs"]:
        names, problem = check(output["formula"])
        where = f"{path}: '{output['label']}' = {output['formula']}"
        if problem:
            found.append(f"{where}: {problem}")
        for name in names:
            if name not in known:
                near = difflib.get_close_matches(name, sorted(known), 1, 0.6)
                hint = f" (did you mean '{near[0]}'?)" if near else f" (the names are: {', '.join(sorted(known))})"
                found.append(f"{where}: unknown name '{name}'{hint}")
    graph = _depends(data)
    state: dict[str, int] = {}

    def loops(name: str) -> bool:
        if state.get(name) == 1:
            return True
        if state.get(name) == 2 or name not in graph:
            return False
        state[name] = 1
        bad = any(loops(other) for other in graph[name])
        state[name] = 2
        return bad

    for output in data["outputs"]:
        state.clear()
        if loops(output["id"]):
            found.append(f"{path}: '{output['label']}' depends on itself")
    return found


def _kind_text(field: dict) -> str:
    if field["type"] == "select":
        return "select(" + ", ".join(option["label"] if str(option["value"]) == option["label"]
                                     else f"{option['label']}={option['value']}" for option in field["options"]) + ")"
    bounds = [field.get(name) for name in ("min", "max", "step")]
    if field["type"] in ("slider", "number") and any(value is not None for value in bounds):
        return f"{field['type']}(" + ", ".join("" if value is None else str(value) for value in bounds) + ")"
    return field["type"]


def to_markdown(data: dict) -> str:
    lines = [f"# {data['title']}"] if data["title"] else []
    lines += [data["subtitle"]] if data["subtitle"] else []
    section = ""
    for field in data["fields"]:
        if field["section"] != section:
            section = field["section"]
            lines += ["", f"## {section}"] if section else [""]
        default = ("yes" if field["default"] else "no") if field["type"] == "check" else field["default"]
        default = "" if default is None else str(default)
        parts = [field["id"], field["label"], _kind_text(field), default] + ([field["hint"]] if field["hint"] else [])
        lines.append("field: " + " | ".join(parts))
    lines += [""] if data["outputs"] else []
    for output in data["outputs"]:
        named = [output["id"]] if output["id"] != slug(output["label"]) else []
        lines.append("out: " + " | ".join(named + [output["label"], output["formula"], output["format"]]))
    return "\n".join(lines).strip() + "\n"
