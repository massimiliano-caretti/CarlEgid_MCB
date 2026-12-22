"""
The observed-behaviour table as a step note (agent.test_evidence): what the current code RETURNS, measured.

One line per call, in the test's own language, so a row becomes an assertion by copying it:
    validatePassword("Secre12") -> ["password must be at least 8 characters"]
    P1.withdraw('a', Decimal('100.01')) raises InsufficientFunds('a: needs 100.01, has 100')
    P1.withdraw('a', Decimal('100')) -> Decimal('0') | balance('a'): Decimal('100') -> Decimal('0') | history += [...]
A method's object is prepared as its "P" line says (a fresh one for every row); on a rich object (P2) only the rows
that differ from the small one are shown. Bounded by MAX_CHARS: the boundary rows and the errors come first.
"""

from __future__ import annotations

import re

from engine.coding.assist.test_evidence.observe import ObservedModule, ObservedTable
from engine.coding.assist.test_evidence.values import IDS, PY, UNKNOWN_ID, as_number, render_args

TITLE = "[Observed behaviour of the current code]"
HEADER = (TITLE + " The system ran the code below just now, in the sandbox, on the code as it is: these are the "
          "values it RETURNS and the errors it RAISES (measured, not guessed). A test that must pass on the current "
          "code asserts exactly these values: copy them into the assertions, never compute them in your head. Each "
          "line is a separate call; a method runs on a fresh object prepared as its P line says.")
MAX_CHARS = 5500
MAX_ROWS_PER_TARGET = 14
MAX_RICH_ROWS = 4


def _call(language: str, name: str, args: list) -> str:
    return f"{name}({render_args(args, language)})"


def _outcome(language: str, row: dict) -> str:
    if row.get("raised"):
        return ("raises " if language == PY else "throws ") + row["out"]
    return "-> " + row["out"] + "".join(f" | {fx}" for fx in row.get("fx") or [])


def _setup_line(language: str, klass: dict, applied: list) -> str:
    init = _call(language, ("" if language == PY else "new ") + klass["name"], klass["init"])
    return "; ".join([init, *(_call(language, name, args) for name, args in applied)])


def outcome_class(row: dict) -> str:
    """What makes two calls behave alike: the value returned, or the error with its numbers masked ("needs #")."""
    if row.get("raised"):
        return "E:" + re.sub(r"\d+(?:\.\d+)?", "#", row.get("out") or "")
    return "R:" + (row.get("out") or "")


def _kind(row: dict | None) -> str:
    """Returned or raised, and what: a rich object that only changes a returned number is not worth a line."""
    if row is None:
        return ""
    return "E:" + (row.get("out") or "").split("(")[0].split(":")[0] if row.get("raised") else "R"


def select(rows: list[dict], cases: list[list], varied: list[int], edges: list[bool] | None = None) -> list[dict]:
    """
    The rows worth a line: the normal call, then per changed parameter
      numbers   both sides of every place where the behaviour changes, in numeric order (the boundaries)
      others    the first two calls of each behaviour (a new error, a new value) and every length boundary
    """
    by_case = {row["c"]: row for row in rows}
    base = next((c for c, v in enumerate(varied) if v < 0 and c in by_case), None)
    keep = {base} if base is not None else set()
    seen: dict[str, int] = {}
    if base is not None:
        seen[outcome_class(by_case[base])] = 1
        seen.update({f"{i}:{outcome_class(by_case[base])}": 1 for i in range(len(cases[base]))})
    keep |= {c for c, edge in enumerate(edges or []) if edge and c in by_case}
    groups: dict[int, list[int]] = {}
    for case, index in enumerate(varied):
        if index >= 0 and case in by_case:
            groups.setdefault(index, []).append(case)
    for index, members in groups.items():
        numbers = [as_number(cases[c][index]) for c in members]
        if all(n is not None for n in numbers):
            order = list(members) + ([base] if base is not None and as_number(cases[base][index]) is not None else [])
            order.sort(key=lambda c: as_number(cases[c][index]))
            for left, right in zip(order, order[1:]):
                if outcome_class(by_case[left]) != outcome_class(by_case[right]):
                    keep |= {left, right}
            continue
        for case in members:
            kind = outcome_class(by_case[case])
            identifier = cases[case][index] in (*IDS, UNKNOWN_ID)
            key = f"{index}:{kind}" if identifier else kind          # each identifier parameter has its own rows
            if seen.get(key, 0) < (1 if identifier else 2):
                seen[key] = seen.get(key, 0) + 1
                keep.add(case)
    return [by_case[c] for c in sorted(c for c in keep if c is not None)]


def _function_lines(language: str, target: dict, result: dict, shown: list | None = None) -> list[str]:
    rows = result.get("rows") or []
    varied = target.get("varied") or [-1] + [0] * (len(target["cases"]) - 1)
    chosen = select(rows, target["cases"], varied, target.get("edges"))[:MAX_ROWS_PER_TARGET]
    if shown is not None:
        shown += [(target["name"], row) for row in chosen]
    return [f"  {_call(language, target['name'], target['cases'][row['c']])} {_outcome(language, row)}"
            for row in chosen]


def _class_lines(language: str, target: dict, result: dict, shown: list | None = None) -> list[str]:
    lines, states = [], {}
    methods = {m["name"]: m for m in target["methods"]}
    by_method: dict[str, list[dict]] = {}
    for row in result.get("rows") or []:
        by_method.setdefault(row["m"], []).append(row)
    for name, rows in by_method.items():
        method = methods.get(name)
        if method is None:
            continue
        varied = method.get("varied") or [-1] + [0] * (len(method["cases"]) - 1)
        small = [r for r in rows if r["v"] == 0]
        twins = {r["c"]: r for r in small}
        chosen = select(small, method["cases"], varied, method.get("edges"))
        chosen += [r for r in rows if r["v"] > 0 and _kind(r) != _kind(twins.get(r["c"]))][:MAX_RICH_ROWS]   # rich differs
        chosen += [r for r in rows if r["v"] < 0 and outcome_class(r) != outcome_class(twins.get(r["c"]) or {})]
        chosen = chosen[:MAX_ROWS_PER_TARGET]
        setups = {**dict(enumerate(result.get("setup", {}).get(name) or [[]])), -1: result.get("setup", {}).get("*")}
        labels = {}
        for variant, applied in setups.items():
            if applied is None or not any(r["v"] == variant for r in chosen):
                continue
            line = _setup_line(language, target, applied)
            if line not in states:
                states[line] = f"P{len(states) + 1}"
                lines.append(f"  {states[line]} = {line}")
            labels[variant] = states[line]
        if shown is not None:
            shown += [(target["name"], row) for row in chosen]
        for row in chosen:
            label = labels.get(row["v"], "P?")
            lines.append(f"  {label}.{_call(language, name, method['cases'][row['c']])} {_outcome(language, row)}")
    return lines


def module_lines(module: ObservedModule, shown: list | None = None) -> list[str]:
    """The lines of one module; `shown` collects (target name, row) of every row given a line."""
    api, language = module.api, module.api.language
    names = ", ".join(api.names)
    where = f"from {api.module} import {names}" if language == PY and api.module else f"exports: {names}"
    lines = [f"{api.path} ({where})"]
    if module.result.get("error"):
        return lines + [f"  not run: importing it failed ({module.result['error']})"]
    results = {t["name"]: t for t in module.result.get("targets") or []}
    for target in module.plan["targets"]:
        result = results.get(target["name"])
        if result is None:
            continue
        lines += _class_lines(language, target, result, shown) if target["kind"] == "class" else \
            _function_lines(language, target, result, shown)
    return lines


def table_note(table: ObservedTable, max_chars: int = MAX_CHARS) -> str:
    """The note ("" when nothing was observed)."""
    if not table.rows:
        return ""
    body: list[str] = []
    for module in table.modules:
        body += module_lines(module)
    text, used = [HEADER], len(HEADER)
    for line in body:
        if used + len(line) + 1 > max_chars:
            text.append("  [... more rows cut: run the module yourself for other inputs]")
            break
        text.append(line)
        used += len(line) + 1
    return "\n".join(text)


def shown_rows(table: ObservedTable) -> dict[tuple, tuple]:
    """(module, target, method, variant, case) -> (raised, value, effects) of every row the note shows: what a test
    copying the note would assert (the offline measures re-run these calls on a mutant)."""
    found = {}
    for module in table.modules:
        shown: list = []
        module_lines(module, shown)
        for target, row in shown:
            found[(module.api.path, target, row["m"], row["v"], row["c"])] = (row["raised"], row["out"],
                                                                               tuple(row.get("fx") or ()))
    return found


def all_rows(table: ObservedTable) -> dict[tuple, tuple]:
    """Every row the harness recorded, by the same key as shown_rows."""
    return {(module.api.path, target["name"], row["m"], row["v"], row["c"]):
            (row["raised"], row["out"], tuple(row.get("fx") or ()))
            for module in table.modules for target in module.result.get("targets") or [] for row in target["rows"]}


__all__ = ["HEADER", "MAX_CHARS", "TITLE", "module_lines", "all_rows", "outcome_class", "select", "shown_rows",
           "table_note"]

