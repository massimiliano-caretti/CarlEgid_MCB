"""
Property checks (LAB-3): the requirements of a coding turn that only running code can show ("every returned date is
UTC", "sorted by date, newest first", "never raises on empty input", "decode(encode(x)) == x", "under 50 ms for
10,000 items"), turned into small executable checks, run in the sandbox against the code the turn produced and counted
by the turn's proof. What reading the project can decide (renames, moves, protected paths) is request_checks.py; the
quoted commands are intent_checks.py; non-code outputs are SG-1 / SG-2 (engine/tools/framework/receipts.py).

  cues.py          the data: per kind its stems (the cheap gate), its multilingual cue, whether it needs a requirement
                   word; the parameter regexes (bounds, sort key and order, JSON keys, input classes, time and size,
                   formats), the inverse name pairs, the name hints of unannotated parameters, the spec file names
  extract.py       sentences -> Requirement(kind, sentence, params, names); has_cue(): the zero-cost path (~7 us on a
                   300-character request with no cue)
  targets.py       the top-level functions of the changed Python files; which of them a requirement speaks of (named:
                   blocking; the sole changed public function: blocking; the best by shared words: reported only)
  probe_script.py  the standalone runner (standard library, the project's Python, in the sandbox), with
  probe_inputs.py  its seeded input generator: type hints, names, defaults; edge cases first; dataclasses built from
                   their fields; one input class at a time ("empty", "negative", "invalid date"...)
  run.py           run_for_turn(loop, context): gate, cache, plan, one probe run, results; the run in the evidence log
  results.py       PropertyCheck (the protocol of intent_checks.CommandCheck: row, finding, fix_line, report_line),
                   annotate_evidence (claims and the red/green rows), request_results (the requirements checklist)
  sources.py       the specs and issues the turn reads (loop_hooks.observe): their sentences that name a function

Kinds: utc, aware, iso_date, json (+ keys), range (value or length; between / at most / at least / non-negative /
positive / percentage / probability), non_empty, idempotent, sorted (key, order), unique, no_exception (input class),
raises (exception + input class), roundtrip (with the inverse), performance (bound + size), deterministic, pure (the
arguments are not changed), not_none, returns_type, format (lowercase, uppercase, trimmed, slug, uuid, snake_case,
ascii, hex).

What every result means: passed = held on the generated inputs where it applies (and "proven" when it failed on the
code before the turn: a red/green row "property: ..."); failed = a counterexample that ran (a finding the model must
fix, the requirement unmet, a "verified" / "fixed" claim contradicted); not run = listed as "not checked" with its
reason, never a pass. Setting: agent.property_checks (on), agent.property_checks_max_s (30). No new tool, no schema
growth: the checks reach the model through the review layer's fix rounds.

PUBLIC API
    from engine.coding.verification.properties import run_for_turn, has_cue, requirements
    checks = await run_for_turn(loop, context)          # [PropertyCheck]
"""

import importlib

_EXPORTS = {
    **dict.fromkeys(("Requirement", "has_cue", "requirements"), "extract"),
    **dict.fromkeys(("PropertyCheck", "annotate_evidence", "request_results", "CATEGORY"), "results"),
    **dict.fromkeys(("run_for_turn", "execute"), "run"),
    "note_read": "sources",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{module}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
