"""
Texts the code parses (agent.test_evidence): a sample built from the format the code itself reads, then its edges.

The format comes from the code (py_flow.py / js_flow.py), never from the task; a JSON-able spec:
  {"t": "num", "kind": "int"}                    the whole text is a number (int(text), Number(text))
  {"t": "date", "fmt": "%Y-%m-%d"}               a date (strptime / fromisoformat / new Date(text))
  {"t": "re", "re": "...", "groups": {1: "home"}}  a regular expression the code matches (groups: the names given to
                                                 what a group holds, so a group read as a number gets the boundaries)
  {"t": "split", "sep": ",", "fields": [spec | None, ...], "names": ["day", ...]}
  {"t": "lines", "item": spec, "skip": ["#"]}    one record per line; lines starting with `skip` are left out
Samples: a valid text first, then the edges: each number field on both sides of the constants it is compared with,
0 and a word where a number is expected, each choice the code compares a field with, one field fewer and one more,
each optional part left out and each counted part one shorter and one longer (a regex `{6}` gives 5 and 7), an empty
text, a single record and a record that does not parse among good ones.
"""

from __future__ import annotations

from datetime import timedelta

try:                                                     # Python 3.11+
    import re._constants as C
    import re._parser as sre_parse
except ImportError:                                      # pragma: no cover - older Pythons
    import sre_constants as C                            # type: ignore[no-redef]
    import sre_parse                                     # type: ignore[no-redef]

from engine.coding.assist.test_evidence.temporal import ANCHOR

WORDS = ("alpha", "beta", "gamma", "delta", "omega")
INTS = (2, 1, 3, 4, 5, 6)
MAX_TEXT_SAMPLES = 14
DIGITS = "2130456789"


# --------------------------------------------------------------------------- #
# Regular expressions: one matching text, and its variants
# --------------------------------------------------------------------------- #

class _Gen:
    def __init__(self, repeats: dict | None = None, branches: dict | None = None, groups: dict | None = None):
        self.repeats, self.branches, self.groups = repeats or {}, branches or {}, groups or {}
        self.counter = 0
        self.seen_repeats: list[tuple[int, int, int, int]] = []        # (id, min, max, count used)
        self.seen_branches: list[tuple[int, int]] = []                 # (id, alternatives)
        self.rid = self.bid = 0
        self.captured: dict[int, str] = {}
        self.words = 0

    def _char_in(self, items) -> str:
        negate = any(op is C.NEGATE for op, _ in items)
        if negate:
            for ch in "x1 -a":
                if not _matches_set(items, ch):
                    return ch
            return "~"
        self.counter += 1
        for op, value in items:
            if op is C.LITERAL:
                return chr(value)
            if op is C.RANGE:
                low, high = value
                if chr(low) == "0" and chr(high) == "9":
                    return DIGITS[self.counter % len(DIGITS)]
                return chr(low + (self.counter % (high - low + 1)))
            if op is C.CATEGORY:
                return _category(value, self.counter)
        return "a"

    def emit(self, items) -> str:
        out = []
        for op, value in items:
            if op is C.LITERAL:
                out.append(chr(value))
            elif op is C.NOT_LITERAL:
                out.append("x" if chr(value) != "x" else "y")
            elif op is C.ANY:
                out.append("a")
            elif op is C.IN:
                out.append(self._char_in(value))
            elif op in (C.MAX_REPEAT, C.MIN_REPEAT) or str(op) == "POSSESSIVE_REPEAT":
                low, high, sub = value
                rid = self.rid
                self.rid += 1
                single = len(sub) == 1 and sub[0][0] in (C.IN, C.LITERAL, C.ANY, C.NOT_LITERAL)
                unbounded = high >= C.MAXREPEAT
                count = low if low > 0 else 1
                word = unbounded and single and _wordish(sub)
                if unbounded and single:
                    count = low if _spaces_only(sub) else max(low, 1 if _digits_only(sub) else 4)
                elif not unbounded and high <= 8 and low == 0:
                    count = min(high, 1)
                count = self.repeats.get(rid, count)
                self.seen_repeats.append((rid, low, high, count))
                if word and rid not in self.repeats:                  # a name: a real word, one per repeat
                    self.words += 1
                    out.append(WORDS[(self.words - 1) % len(WORDS)][:max(count, low)] if low <= 5 else "a" * count)
                    continue
                out.extend(self.emit(sub) for _ in range(count))
            elif op is C.SUBPATTERN:
                group, sub = value[0], value[-1]
                if group is not None and group in self.groups:
                    text = str(self.groups[group])
                    self.emit(sub)                                     # keep the repeat / branch numbering stable
                else:
                    text = self.emit(sub)
                if group is not None:
                    self.captured[group] = text
                out.append(text)
            elif op is C.BRANCH:
                alternatives = value[1]
                bid = self.bid
                self.bid += 1
                self.seen_branches.append((bid, len(alternatives)))
                out.append(self.emit(alternatives[min(self.branches.get(bid, 0), len(alternatives) - 1)]))
            elif op is C.GROUPREF:
                out.append(self.captured.get(value, ""))
        return "".join(out)


def _digits_only(sub) -> bool:
    op, value = sub[0]
    if op is C.IN:
        return all(o is C.CATEGORY and v is C.CATEGORY_DIGIT or o is C.RANGE and v == (48, 57) for o, v in value)
    return False


def _spaces_only(sub) -> bool:
    op, value = sub[0]
    return op is C.IN and all(o is C.CATEGORY and v is C.CATEGORY_SPACE or o is C.LITERAL and v == 32
                              for o, v in value) or op is C.LITERAL and value == 32


def _wordish(sub) -> bool:
    """A repeated set every letter of the words matches ([A-Za-z], \\w, [a-z ])."""
    op, value = sub[0]
    return op is C.IN and all(_matches_set(value, ch) for ch in "alphabetgmod") and \
        not any(o is C.NEGATE for o, _ in value)


def _category(value, counter: int) -> str:
    if value is C.CATEGORY_DIGIT:
        return DIGITS[counter % len(DIGITS)]
    if value is C.CATEGORY_SPACE:
        return " "
    if value is C.CATEGORY_WORD:
        return "abcdefgh"[counter % 8]
    return "x" if value in (C.CATEGORY_NOT_DIGIT, C.CATEGORY_NOT_SPACE) else "-"


def _matches_set(items, ch: str) -> bool:
    for op, value in items:
        if op is C.LITERAL and chr(value) == ch or op is C.RANGE and value[0] <= ord(ch) <= value[1]:
            return True
        if op is C.CATEGORY and (value is C.CATEGORY_DIGIT and ch.isdigit() or value is C.CATEGORY_SPACE and ch.isspace()
                                 or value is C.CATEGORY_WORD and (ch.isalnum() or ch == "_")):
            return True
    return False


def regex_samples(pattern: str, groups: dict | None = None, numbers: dict | None = None) -> list[tuple[str, bool]]:
    """(text, edge) samples of a pattern: a match first, then a counted part shorter / longer, the other branches,
    each optional part left out, and the numbers a group holds on both sides of their boundaries (numbers: group ->
    values)."""
    try:
        parsed = sre_parse.parse(pattern)
    except Exception:
        return []
    base = _Gen()
    valid = base.emit(parsed.data if hasattr(parsed, "data") else list(parsed))
    found: list[tuple[str, bool]] = [(valid, False)]

    def variant(**kwargs) -> None:
        text = _Gen(**kwargs).emit(parsed.data if hasattr(parsed, "data") else list(parsed))
        if all(text != t for t, _ in found):
            found.append((text, True))

    for group, values in (numbers or {}).items():
        for value in values:
            variant(groups={group: value})
    for rid, low, high, count in base.seen_repeats:
        for other in (low - 1, low, high + 1 if high < C.MAXREPEAT else None, high if high < C.MAXREPEAT else None):
            if other is not None and other >= 0 and other != count:
                variant(repeats={rid: other})
    for bid, alternatives in base.seen_branches:
        for index in range(1, min(alternatives, 3)):
            variant(branches={bid: index})
    for text in (valid.upper(), " " + valid + " ", ""):
        if all(text != t for t, _ in found):
            found.append((text, False))
    return found[:MAX_TEXT_SAMPLES]


# --------------------------------------------------------------------------- #
# Records built from a split / regex / number / date spec
# --------------------------------------------------------------------------- #

def _date_text(fmt: str, offset_days: int = 0) -> str:
    moment = ANCHOR + timedelta(days=offset_days)
    if fmt in ("", "iso"):
        return moment.date().isoformat()
    try:
        return moment.strftime(fmt)
    except ValueError:
        return moment.date().isoformat()


def _field_value(spec: dict | None, name: str, index: int, choices: dict) -> str:
    if spec is None:
        options = choices.get(name) or []
        texts = [o for o in options if isinstance(o, str) and o]
        return texts[0] if texts else WORDS[index % len(WORDS)]
    kind = spec.get("t")
    if kind == "num":
        return {"int": str(INTS[index % len(INTS)]), "float": "2.5"}.get(spec.get("kind"), "12.50")
    if kind == "date":
        return _date_text(spec.get("fmt", ""))
    if kind == "re":
        samples = regex_samples(spec["re"])
        return samples[0][0] if samples else WORDS[index % len(WORDS)]
    if kind == "split":
        return record(spec, choices)
    return WORDS[index % len(WORDS)]


def record(spec: dict, choices: dict, overrides: dict | None = None, rotate: int = 0) -> str:
    """One valid record of a split spec (overrides: field index -> text)."""
    fields = spec.get("fields") or []
    names = spec.get("names") or []
    parts = []
    for index, field in enumerate(fields):
        name = names[index] if index < len(names) else ""
        if overrides and index in overrides:
            parts.append(str(overrides[index]))
        else:
            parts.append(_field_value(field, name, index + rotate, choices))
    return (spec.get("sep") or " ").join(parts)


def _numbers_for(name: str, kind: str, boundaries: dict) -> list[str]:
    values = []
    for bound in boundaries.get(name, []):
        try:
            number = float(bound)
        except ValueError:
            continue
        unit = 1 if kind == "int" else 0.01
        for candidate in (number - unit, number, number + unit):
            text = str(int(candidate)) if kind == "int" and candidate == int(candidate) else f"{candidate:.2f}"
            if text not in values:
                values.append(text)
    return values


def split_samples(spec: dict, choices: dict, boundaries: dict) -> list[tuple[str, bool]]:
    fields = spec.get("fields") or []
    names = spec.get("names") or []
    sep = spec.get("sep") or " "
    valid = record(spec, choices)
    found: list[tuple[str, bool]] = [(valid, False)]

    def add(text: str, edge: bool) -> None:
        if all(text != t for t, _ in found):
            found.append((text, edge))

    for index, field in enumerate(fields):
        name = names[index] if index < len(names) else ""
        if field and field.get("t") == "num":
            for value in _numbers_for(name, field.get("kind", "int"), boundaries):
                add(record(spec, choices, {index: value}), True)
            for value in ("0", "x"):
                add(record(spec, choices, {index: value}), value == "0")
        elif field and field.get("t") == "date":
            add(record(spec, choices, {index: _date_text(field.get("fmt", ""), 1)}), False)
            add(record(spec, choices, {index: "2026-02-30"}), False)
        elif field is None:
            for value in [o for o in choices.get(name) or [] if isinstance(o, str)][1:4] + ["zz"]:
                add(record(spec, choices, {index: value}), False)
    if len(fields) > 1:
        add(sep.join(valid.split(sep)[:-1]), True)
    add(valid + sep + "extra", True)
    add("", False)
    return found


def lines_samples(spec: dict, choices: dict, boundaries: dict) -> list[tuple[str, bool]]:
    item = spec.get("item") or {}
    if item.get("t") == "split":
        one, two = record(item, choices), record(item, choices, rotate=1)
        bad = [t for t, _ in split_samples(item, choices, boundaries)[1:] if t]
    elif item.get("t") == "re":
        samples = regex_samples(item["re"])
        one = samples[0][0] if samples else "alpha"
        two, bad = one, [t for t, _ in samples[1:] if t]
    else:
        return []
    found = [("\n".join([one, two]), False), (one, False)]
    for prefix in spec.get("skip") or []:
        found.append(("\n".join([prefix + " note", one, "", two]), True))
    found.append(("\n".join([one, "", two]), False))
    for line in bad[:6]:
        found.append(("\n".join([one, line]), True))
    found.append(("", False))
    return found


def text_samples(spec: dict, choices: dict | None = None, boundaries: dict | None = None) -> list[tuple[str, bool]]:
    """(text, edge) samples of a text parameter read in the format `spec`, a valid one first."""
    choices, boundaries = choices or {}, boundaries or {}
    kind = spec.get("t")
    if kind == "lines":
        found = lines_samples(spec, choices, boundaries)
    elif kind == "split":
        found = split_samples(spec, choices, boundaries)
    elif kind == "re":
        groups = spec.get("groups") or {}
        numbers = {int(g): _numbers_for(name, "int", boundaries) for g, name in groups.items()
                   if str(g).isdigit() and boundaries.get(name)}
        found = regex_samples(spec["re"], numbers=numbers)
    elif kind == "date":
        formats = spec.get("fmts") or [spec.get("fmt", "")]
        found = [(_date_text(formats[0]), False)]
        for fmt in formats:                                  # a day above 12 tells day / month orders apart
            found += [(_date_text(fmt, 12), True), (_date_text(fmt, 5), False)]
        found += [(" " + found[0][0] + " ", False), ("2026-02-30", True), ("31/02/2026", False), ("", False)]
    elif kind == "num":
        name = spec.get("name", "")
        found = [("3", False)] + [(v, True) for v in _numbers_for(name, spec.get("kind", "int"), boundaries)] + \
                [("0", False), ("-1", False), (" 3 ", False), ("x", False), ("", False)]
        if spec.get("kind") in ("float", "dec"):            # the usual ways of writing a decimal number
            found[1:1] = [("12.50", False), ("1,5", False), ("1.234,56", False), ("1,234.56", False), ("-9,99", False)]
    else:
        found = []
    unique, seen = [], set()
    for text, edge in found:
        if text not in seen:
            seen.add(text)
            unique.append((text, edge))
    return unique[:MAX_TEXT_SAMPLES]


__all__ = ["record", "regex_samples", "text_samples"]
