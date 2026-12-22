"""
The observed-behaviour table as a step note (agent.test_evidence): what the current code RETURNS, measured.

One line per call, in the test's own language, so a row becomes an assertion by copying it:
    validatePassword("Secre12") -> ["password must be at least 8 characters"]
    P1.withdraw('a', Decimal('100.01')) raises InsufficientFunds('a: needs 100.01, has 100')
    fee(t1, datetime(2026, 3, 2, 10, 0), datetime(2026, 3, 2, 10, 16)) -> Decimal('2.00')
A method's object is prepared as its "P" line says (a fresh one for every row); on a rich object (P2) only the rows
that differ from the small one are shown. A long argument used on several lines is written once ("t1 = Tariff(...)").

Bounded by MAX_CHARS, shared by every function and class of the request, chosen by priority, round-robin over the
targets so none takes the whole budget:
  0  the normal call of each target;
  1  both sides of every place where the outcome changes (numbers and dates in order; the walks' calls), every
     sample built on a boundary, and the first call of each error;
  2  the other calls of a new outcome (at most two per outcome);
  3  every other call, while the budget lasts.
`shown_rows` is computed from the same choice, so the offline measures count only the lines the note really shows.
"""

from __future__ import annotations

import re

from engine.coding.assist.test_evidence.observe import ObservedModule, ObservedTable
from engine.coding.assist.test_evidence.temporal import moment_of
from engine.coding.assist.test_evidence.values import IDS, PY, UNKNOWN_ID, as_number, render

TITLE = "[Observed behaviour of the current code]"
HEADER = (TITLE + " The system ran the code below just now, in the sandbox, on the code as it is: these are the "
          "values it RETURNS and the errors it RAISES (measured, not guessed). A test that must pass on the current "
          "code asserts exactly these values: copy them into the assertions, never compute them in your head. Each "
          "line is a separate call; a method runs on a fresh object prepared as its P line says.")
MAX_CHARS = 5500
MAX_ROWS_PER_TARGET = 18
MAX_RICH_ROWS = 4
ALIAS_MIN_CHARS = 28
CUT = "  [... more rows cut: run the module yourself for other inputs]"


def outcome_class(row: dict, echo: bool = False) -> str:
    """What makes two calls behave alike: the value returned, or the error with its numbers masked ("needs #").
    echo: a constructor that only stores its arguments - only its properties (after " | ") tell calls apart."""
    if row.get("raised"):
        return "E:" + re.sub(r"\d+(?:\.\d+)?", "#", row.get("out") or "")
    out = row.get("out") or ""
    return "R:" + (out.partition(" | ")[2] if echo else out)


def _kind(row: dict | None) -> str:
    """Returned or raised, and what: a rich object that only changes a returned number is not worth a line."""
    if row is None:
        return ""
    return "E:" + (row.get("out") or "").split("(")[0].split(":")[0] if row.get("raised") else "R"


def coarse(row: dict) -> str:
    """The outcome with every number reduced to its sign (0, +, -): 3 and 4 behave alike, 0 and 3 do not."""
    def sign(match):
        number = float(match.group(0))
        return "0" if number == 0 else "-" if number < 0 else "+"
    return ("E:" if row.get("raised") else "R:") + re.sub(r"-?\d+(?:\.\d+)?", sign, row.get("out") or "")


def order_key(value) -> float | None:
    """A number, or a date / datetime as seconds: the samples a parameter can be put in order by."""
    number = as_number(value)
    if number is not None:
        return number
    moment = moment_of(value)
    return moment.timestamp() if moment is not None else None


def ranked(rows: list[dict], cases: list[list], varied: list[int], edges: list[bool] | None = None,
           walked: list[int] | None = None, echo: bool = False) -> dict[int, int]:
    """case -> priority (0, 1, 2) of the rows worth a line (see the module docstring)."""
    by_case = {row["c"]: row for row in rows}

    def outcome_class(row: dict) -> str:
        return _outcome_class(row, echo)

    base = next((c for c, v in enumerate(varied) if v < 0 and c in by_case), None)
    found: dict[int, int] = {}

    def keep(case: int, level: int) -> None:
        if case in by_case:
            found[case] = min(level, found.get(case, 9))

    if base is not None:
        keep(base, 0)
    for case, edge in enumerate(edges or []):
        if edge:
            keep(case, 1)
    for case in walked or []:
        keep(case, 1)
    seen: dict[str, int] = {}
    errors: set[str] = set()
    if base is not None:
        seen[outcome_class(by_case[base])] = 1
        seen.update({f"{i}:{outcome_class(by_case[base])}": 1 for i in range(len(cases[base]))})
    groups: dict[int, list[int]] = {}
    for case, index in enumerate(varied):
        if index >= 0 and case in by_case:
            groups.setdefault(index, []).append(case)
    for index, members in groups.items():
        keys = [order_key(cases[c][index]) for c in members]
        if all(k is not None for k in keys):
            order = list(members) + ([base] if base is not None and order_key(cases[base][index]) is not None else [])
            order.sort(key=lambda c: order_key(cases[c][index]))
            timed = any(moment_of(cases[c][index]) is not None for c in members)
            sort_of = coarse if timed else outcome_class      # a date moves every time in the output: its sign only
            for left, right in zip(order, order[1:]):
                if sort_of(by_case[left]) != sort_of(by_case[right]):
                    keep(left, 1)
                    keep(right, 1)
            if timed:
                for case in members:
                    kind = coarse(by_case[case])
                    if seen.get(kind, 0) < 1:
                        seen[kind] = 1
                        keep(case, 2)
            continue
        for case in members:
            kind = outcome_class(by_case[case])
            if by_case[case].get("raised") and kind not in errors:
                errors.add(kind)
                keep(case, 1)
                continue
            identifier = cases[case][index] in (*IDS, UNKNOWN_ID)
            key = f"{index}:{kind}" if identifier else kind          # each identifier parameter has its own rows
            if seen.get(key, 0) < (1 if identifier else 2):
                seen[key] = seen.get(key, 0) + 1
                keep(case, 2 if base is not None and kind == outcome_class(by_case[base]) else 1)
    for case in by_case:                                  # the rest only fills what the budget leaves
        found.setdefault(case, 3)
    return found


_outcome_class = outcome_class


def select(rows: list[dict], cases: list[list], varied: list[int], edges: list[bool] | None = None) -> list[dict]:
    """The rows worth a line on their own (priorities 0-2), in case order."""
    by_case = {row["c"]: row for row in rows}
    return [by_case[c] for c, level in sorted(ranked(rows, cases, varied, edges).items()) if level <= 2]


# --------------------------------------------------------------------------- #
# Lines
# --------------------------------------------------------------------------- #

class Writer:
    """Renders calls, writing each long argument used on several lines once, as a name ("t1 = Tariff(...)")."""

    def __init__(self, language: str):
        self.language = language
        self.counts: dict[str, int] = {}
        self.names: dict[str, str] = {}

    def count(self, args: list) -> None:
        for arg in args:
            text = render(arg, self.language)
            if len(text) >= ALIAS_MIN_CHARS:
                self.counts[text] = self.counts.get(text, 0) + 1

    def name_for(self, text: str) -> str | None:
        if self.counts.get(text, 0) < 2:
            return None
        if text not in self.names:
            match = re.match(r"(?:new )?([A-Za-z_]\w*)", text)
            stem = (match.group(1)[0].lower() if match else "v")
            self.names[text] = f"{stem}{len(self.names) + 1}"
        return self.names[text]

    def call(self, name: str, args: list, sub: dict | None = None, kw: list | None = None) \
            -> tuple[str, list[tuple[str, str]]]:
        """kw: per position, the keyword a keyword-only argument is passed with (None: positional)."""
        parts, used = [], []
        for index, arg in enumerate(args):
            keyword = f"{kw[index]}=" if kw and index < len(kw) and kw[index] else ""
            if sub and str(index) in sub:                  # an identifier the prepared object made
                parts.append(keyword + sub[str(index)])
                continue
            text = render(arg, self.language)
            alias = self.name_for(text)
            if alias:
                used.append((alias, text))
                parts.append(keyword + alias)
            else:
                parts.append(keyword + text)
        return f"{name}({', '.join(parts)})", used


def _outcome(language: str, row: dict) -> str:
    if row.get("rep"):
        return f"called {row['rep']} times on that one object: " + row["out"].replace(" / ", "; ") + \
            "".join(f" | then {fx}" for fx in row.get("fx") or [])
    if row.get("raised"):
        return ("raises " if language == PY else "throws ") + row["out"]
    return "-> " + row["out"] + "".join(f" | {fx}" for fx in row.get("fx") or [])


def _setup_line(writer: Writer, klass: dict, applied: list) -> tuple[str, list]:
    init, used = writer.call(("" if writer.language == PY else "new ") + klass["name"], klass["init"], None,
                             klass.get("init_kw"))
    parts = [init]
    for name, args in applied:
        text, more = writer.call(name, args)
        parts.append(text)
        used += more
    return "; ".join(parts), used


def _candidates(module: ObservedModule, writer: Writer) -> list[dict]:
    """Every line worth showing: {target, order, priority, text, needs: [(setup label, text)], aliases, row}."""
    found: list[dict] = []
    results = {t["name"]: t for t in module.result.get("targets") or []}
    for position, target in enumerate(module.plan["targets"]):
        result = results.get(target.get("key") or target["name"])
        if result is None:
            continue
        entries = target["methods"] if target["kind"] == "class" else [target]
        by_entry: dict = {}
        for row in result.get("rows") or []:
            by_entry.setdefault(row["m"], []).append(row)
        for epos, entry in enumerate(entries):
            key = entry["name"] if target["kind"] == "class" else None
            rows = by_entry.get(key) or []
            varied = entry.get("varied") or [-1] + [0] * (len(entry["cases"]) - 1)
            small = [r for r in rows if r["v"] == 0]
            levels = ranked(small, entry["cases"], varied, entry.get("edges"), entry.get("walked"),
                            bool(target.get("echo")))
            chosen = [(r, levels[r["c"]]) for r in small if r["c"] in levels]
            if target["kind"] == "class":
                twins = {r["c"]: r for r in small}
                chosen += [(r, 1) for r in rows if r["v"] > 0 and _kind(r) != _kind(twins.get(r["c"]))][:MAX_RICH_ROWS]
                chosen += [(r, 1) for r in rows
                           if r["v"] == -1 and outcome_class(r) != outcome_class(twins.get(r["c"]) or {})]
                chosen += [(r, 1 if " / raises " in r["out"] or " / throws " in r["out"] or r.get("fx") else 2)
                           for r in rows if r["v"] == -2]
            chosen.sort(key=lambda item: (item[1], item[0]["c"]))
            for row, level in chosen[:MAX_ROWS_PER_TARGET]:
                args = entry["cases"][row["c"]]
                writer.count(args)
                found.append({"target": position, "epos": epos, "entry": entry["name"], "level": level, "row": row,
                              "args": args,
                              "name": target["name"], "key": target.get("key") or target["name"],
                              "kind": target["kind"], "ctor": target.get("ctor"),
                              "result": result, "plan": target})
    return found


def _render_candidate(writer: Writer, item: dict, labels: dict) -> tuple[str, list, list]:
    """(line, aliases used, setup lines needed) of one candidate."""
    row, language = item["row"], writer.language
    if item["kind"] == "class":
        setups = item["result"].get("setup", {})
        if row["v"] < 0:
            applied = setups.get("*") or []
        else:
            mine = setups.get(item["entry"]) or []
            applied = mine[row["v"]] if row["v"] < len(mine) else []
        setup, used = _setup_line(writer, item["plan"], applied or [])
        label = labels.setdefault(setup, f"P{len(labels) + 1}")
        call, more = writer.call(item["entry"], item["args"], row.get("sub"))
        return f"  {label}.{call} {_outcome(language, row)}", used + more, [(label, setup)]
    prefix = "new " if item.get("ctor") and language != PY else ""
    call, used = writer.call(prefix + item["name"], item["args"], None, item["plan"].get("kw"))
    return f"  {call} {_outcome(language, row)}", used, []


def compose(table: ObservedTable, max_chars: int = MAX_CHARS) -> tuple[str, list[tuple[str, str, dict]]]:
    """(note, shown): the note and the (module path, target name, row) of every row it shows."""
    if not table.rows:
        return "", []
    used_chars = len(HEADER)
    blocks = []
    for module in table.modules:
        writer = Writer(module.api.language)
        names = ", ".join(module.api.names)
        language = module.api.language
        where = f"from {module.api.module} import {names}" if language == PY and module.api.module else \
            f"exports: {names}"
        head = f"{module.api.path} ({where})"
        if module.result.get("error"):
            blocks.append({"head": head, "lines": [(0, f"  not run: importing it failed ({module.result['error']})")],
                           "items": [], "writer": writer})
            continue
        blocks.append({"head": head, "lines": [], "items": _candidates(module, writer), "writer": writer,
                       "module": module})
    used_chars += sum(len(b["head"]) + 1 for b in blocks)
    labels: dict = {}
    defined: set[str] = set()
    shown: list[tuple[str, str, dict]] = []
    queue = []
    for block_index, block in enumerate(blocks):
        for order, item in enumerate(block["items"]):
            queue.append((item["level"], block_index, item["target"], order, item))
    targets_seen: dict[tuple, int] = {}
    ordered = []
    for level in (0, 1, 2, 3):                                  # round-robin over the targets inside a level
        mine = [q for q in queue if q[0] == level]
        rounds: dict[tuple, list] = {}
        for entry in mine:
            rounds.setdefault((entry[1], entry[2]), []).append(entry)
        while any(rounds.values()):
            for key in list(rounds):
                if rounds[key]:
                    ordered.append(rounds[key].pop(0))
    cut = False
    for level, block_index, target, order, item in ordered:
        block = blocks[block_index]
        line, aliases, setups = _render_candidate(block["writer"], item, labels)
        extra = [f"  {name} = {text}" for name, text in dict(aliases).items() if (block_index, name) not in defined]
        extra += [f"  {label} = {setup}" for label, setup in setups if (block_index, label) not in defined]
        cost = len(line) + 1 + sum(len(e) + 1 for e in extra)
        if used_chars + cost > max_chars - len(CUT):
            cut = True
            continue
        used_chars += cost
        for name, _ in aliases:
            defined.add((block_index, name))
        for label, _ in setups:
            defined.add((block_index, label))
        block["lines"] += [(-1, e) for e in extra]
        block["lines"].append(((target, item["epos"], item["row"]["v"], item["row"]["c"]), line))
        targets_seen[(block_index, target)] = targets_seen.get((block_index, target), 0) + 1
        shown.append((block["module"].api.path, item["key"], item["row"]))
    text = [HEADER]
    for block in blocks:
        text.append(block["head"])
        definitions = [line for key, line in block["lines"] if key == -1]
        calls = [line for key, line in sorted((k, v) for k, v in block["lines"] if k != -1)]
        text += sorted(definitions, key=_definition_order) + calls
    if cut:
        text.append(CUT)
    return "\n".join(text), shown


def _definition_order(line: str) -> tuple:
    """Values first (d1, d2, ..., d10), then the prepared objects (P1, P2, ...)."""
    match = re.match(r"  ([A-Za-z])(\d+) = ", line)
    return (match.group(1).isupper(), match.group(1), int(match.group(2))) if match else (True, "~", 0)


def table_note(table: ObservedTable, max_chars: int = MAX_CHARS) -> str:
    """The note ("" when nothing was observed)."""
    return compose(table, max_chars)[0]


def shown_rows(table: ObservedTable, max_chars: int = MAX_CHARS) -> dict[tuple, tuple]:
    """(module, target, method, variant, case) -> (raised, value, effects) of every row the note shows: what a test
    copying the note would assert (the offline measures re-run these calls on a mutant)."""
    return {(path, target, row["m"], row["v"], row["c"]): (row["raised"], row["out"], tuple(row.get("fx") or ()))
            for path, target, row in compose(table, max_chars)[1]}


def all_rows(table: ObservedTable) -> dict[tuple, tuple]:
    """Every row the harness recorded, by the same key as shown_rows."""
    return {(module.api.path, target["name"], row["m"], row["v"], row["c"]):
            (row["raised"], row["out"], tuple(row.get("fx") or ()))
            for module in table.modules for target in module.result.get("targets") or [] for row in target["rows"]}


def module_lines(module: ObservedModule, shown: list | None = None) -> list[str]:
    """The lines of one module alone (no budget); `shown` collects (target name, row) of every row given a line."""
    note, rows = compose(ObservedTable([module]), 10 ** 9)
    if shown is not None:
        shown += [(target, row) for _, target, row in rows]
    return note.split("\n")[1:]


__all__ = ["HEADER", "MAX_CHARS", "TITLE", "all_rows", "compose", "module_lines", "outcome_class", "ranked", "select",
           "shown_rows", "table_note"]
