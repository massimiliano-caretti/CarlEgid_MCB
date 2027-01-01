"""
Edge-case findings from the probe results: which exceptions are UNEXPECTED, which calls never finished.

Reported:
  edge_crash   an exception raised by an operation (items[0] on [], d[key], x / 0, None.attr ...) in the function's
               own code or deeper in a library it called. IndexError / KeyError / ZeroDivisionError / AttributeError /
               TypeError / UnboundLocalError / NameError / RecursionError / StopIteration are warnings; other types
               (ValueError from int("") ...) are information.
  timeout      a call that did not return within the per-call timeout on an ordinary input: possible infinite loop.
  nan_result   a float nan / inf returned for inputs without nan / inf (information).
NOT reported:
  - deliberate validation: the innermost frame is a `raise` / `assert` statement of the project
  - TypeError / AttributeError when the varied parameter's type was GUESSED (name or default, not annotation): the
    wrong type may be ours
  - a function whose normal base call already fails while some type was guessed: the inputs were not understood
  - timeouts, MemoryError, RecursionError and OverflowError on "heavy" inputs (2**31, 10 000 characters ...)
  - exceptions that never entered the function (wrong arguments), SystemExit, KeyboardInterrupt, NotImplementedError
Same exception type at the same line: one finding, "(+N more inputs)".
"""

from __future__ import annotations

import logging

from engine.coding.assist.probes.inputs import SOURCE_ANNOTATION, SOURCE_DEFAULT
from engine.coding.assist.probes.report import EDGE_CRASH, INFO, NAN_RESULT, TIMEOUT, WARNING, ProbeFinding

logger = logging.getLogger(__name__)

BUG_TYPES = {"IndexError", "KeyError", "ZeroDivisionError", "AttributeError", "TypeError", "UnboundLocalError",
             "NameError", "RecursionError", "StopIteration", "UnicodeEncodeError", "UnicodeDecodeError"}
TYPE_MISMATCH = {"TypeError", "AttributeError"}
HEAVY_EXPECTED = {"MemoryError", "RecursionError", "OverflowError"}
NEVER = {"SystemExit", "KeyboardInterrupt", "NotImplementedError", "GeneratorExit"}
DELIBERATE = {"raise", "assert"}


def _has_special_float(spec) -> bool:
    if isinstance(spec, dict):
        if spec.get("k") == "f" and spec.get("v") in ("nan", "inf", "-inf"):
            return True
        return any(_has_special_float(v) for v in spec.values())
    if isinstance(spec, list):
        return any(_has_special_float(v) for v in spec)
    return False


def _unexpected(case: dict, result: dict, guessed: bool) -> bool:
    """Is this exception worth a finding?"""
    name, origin = result.get("e", ""), result.get("origin", "")
    if origin in DELIBERATE or origin == "call" or name in NEVER:
        return False
    if case.get("heavy") and name in HEAVY_EXPECTED:
        return False
    typed = case.get("source") == SOURCE_ANNOTATION if case.get("varied") else not guessed
    return not (name in TYPE_MISMATCH and not typed)


def _typed(case: dict, guessed: bool) -> bool:
    """Every generated parameter typed by an annotation or a default (none guessed from its name), the varied one
    included: a crash on such an input is a crash on values the function declares it accepts."""
    if guessed:
        return False
    return not case.get("varied") or case.get("source") in (SOURCE_ANNOTATION, SOURCE_DEFAULT)


def _crash_text(case: dict, result: dict) -> str:
    message = (result.get("m") or "").replace("\n", " ")
    where = ""
    if result.get("line"):
        code = result.get("code") or ""
        where = f" at line {result['line']}" + (f": `{code[:90]}`" if code else "")
    deeper = " (inside a called library)" if result.get("origin") == "deeper" else ""
    return f"{case['label']} -> {result['e']}: {message[:120]}{where}{deeper}"


def edge_findings(target: dict, result: dict) -> tuple[list[ProbeFinding], str]:
    """(findings, one-line summary) of one target. target: its config entry; result: its probe_script entry."""
    cases = target.get("cases") or []
    entries = [e for e in (result.get("cases") or []) if isinstance(e.get("i"), int) and e["i"] < len(cases)]
    if not entries:
        return [], ""
    guessed = bool(target.get("guessed"))
    function = target["id"]
    base = next((e["new"] for e in entries if e["i"] == 0 and "new" in e), None)
    if guessed and base is not None and base.get("s") == "exc" and base.get("origin") not in DELIBERATE:
        return [], (f"edge: inputs not understood (the normal call {cases[0]['label']} raised {base.get('e')}; "
                    f"parameter types were guessed)")
    grouped: dict[tuple, ProbeFinding] = {}
    deliberate = timeouts = crashes = 0
    for entry in entries:
        case, outcome = cases[entry["i"]], entry.get("new") or {}
        status = outcome.get("s")
        if status == "exc":
            if outcome.get("origin") in DELIBERATE:
                deliberate += 1
            if not _unexpected(case, outcome, guessed):
                continue
            crashes += 1
            severity = WARNING if outcome.get("e") in BUG_TYPES else INFO
            key = (EDGE_CRASH, outcome.get("e"), outcome.get("line"))
            finding = ProbeFinding(EDGE_CRASH, severity, function, _crash_text(case, outcome), case["label"],
                                   outcome.get("line"), typed=_typed(case, guessed))
        elif status == "timeout":
            if case.get("heavy"):
                continue
            timeouts += 1
            key = (TIMEOUT,)
            finding = ProbeFinding(TIMEOUT, WARNING, function,
                                   f"{case['label']} did not return within the time limit: possible infinite loop")
        elif status == "ret" and outcome.get("special") and not _has_special_float([case["args"], case["kwargs"]]):
            key = (NAN_RESULT,)
            finding = ProbeFinding(NAN_RESULT, INFO, function,
                                   f"{case['label']} returned {outcome['special']} for inputs without nan/inf",
                                   case["label"])
        else:
            continue
        if key in grouped:
            grouped[key].count += 1
        else:
            grouped[key] = finding
    findings = list(grouped.values())
    for finding in findings:
        if finding.count > 1:
            finding.text += f" (+{finding.count - 1} more input{'s' if finding.count > 2 else ''})"
    parts = [f"edge: {len(entries)} inputs", f"{crashes} unexpected exception(s)"]
    if deliberate:
        parts.append(f"{deliberate} deliberate validation error(s)")
    if timeouts:
        parts.append(f"{timeouts} timeout(s)")
    return findings, ", ".join(parts)
