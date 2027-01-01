"""
Standalone runner of the property checks (LAB-3). Copied into the chat's scratch folder and run by the PROJECT's
Python inside the sandbox (run.py); standard library only, nothing of the engine is imported. Usage:

    python probe_script.py spec.json        -> results written to spec["out"] and printed after RESULT_MARKER

For each (property, function) of the spec: inputs generated from the parameters' type hints (else their names, their
defaults, a mixed pool), seeded and deterministic, edge cases first; each call time-boxed (SIGALRM) with its prints
swallowed; the property checked on what came back. A property that holds now runs again, on the same inputs, on the
function's ORIGINAL source (the red/green proof: "fail" before = the turn's change made it hold).

  pass          held on at least MIN_APPLIED inputs where it applies (fewer inputs: all of them)
  fail          a counterexample: the input and what happened
  not_checked   it applied to no input: the function raised on all of them, returned nothing the property speaks of,
                or no input could be generated (reason: no_inputs | all_raised | not_applicable | load_error | budget)
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import dataclasses
import datetime as dt
import importlib
import importlib.util
import inspect
import io
import json
import math
import random
import re
import signal
import sys
import threading
import time
import types

try:                                                       # the copy in the scratch folder, beside its inputs module
    from carlegid_probe_inputs import NAMED_TYPES, _hashable, big_input, class_examples, examples_for, parameters
except ImportError:                                        # imported from the engine package (tools, tests)
    from engine.coding.verification.properties.probe_inputs import (NAMED_TYPES, _hashable, big_input, class_examples,
                                                                     examples_for, parameters)

RESULT_MARKER = "@@CARLEGID_PROPERTY_RESULTS@@"
MIN_APPLIED = 3
REPR_CHARS = 160
MAX_LEAVES = 4000


class CallTimeout(BaseException):
    """A call ran past its time box (BaseException: the code under test cannot swallow it with `except Exception`)."""


def _alarm(_signum, _frame):
    raise CallTimeout()


def call(func, args: tuple, timeout_s: float):
    """(True, value) or (False, exception); prints swallowed, coroutines awaited, generators made lists."""
    alarm = hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()
    previous = signal.signal(signal.SIGALRM, _alarm) if alarm else None
    if alarm:
        signal.setitimer(signal.ITIMER_REAL, max(0.01, timeout_s))
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            value = func(*args)
            if inspect.isawaitable(value):
                async def wait(awaitable=value):
                    return await awaitable
                value = asyncio.run(wait())
            if inspect.isgenerator(value) or isinstance(value, (map, filter, zip)):
                value = list(value)
        return True, value
    except BaseException as exc:                  # SystemExit / KeyboardInterrupt of the code under test included
        return False, exc
    finally:
        if alarm:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)


def short(value, limit: int = REPR_CHARS) -> str:
    try:
        text = repr(value)
    except Exception:
        text = f"<{type(value).__name__}>"
    return text if len(text) <= limit else text[:limit - 3] + "..."


def same(a, b) -> bool:
    try:
        result = a == b
        if result is True:
            return True
        if result is False:
            return repr(a) == repr(b) and isinstance(a, float)      # nan == nan
        return bool(result)
    except Exception:
        return repr(a) == repr(b)


# ------------------------------------------------------------------------------------------------------------------ #
# Inputs
# ------------------------------------------------------------------------------------------------------------------ #

# ------------------------------------------------------------------------------------------------------------------ #
# What came back
# ------------------------------------------------------------------------------------------------------------------ #

DATETIME_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
DATE_LIKE = re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{4}\b")
ISO_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d{1,9})?)?(?:Z|[+-]\d{2}(?::?\d{2})?)?)?")


def leaves(value, depth: int = 0, found: list | None = None) -> list:
    """The plain values inside what came back (lists, tuples, sets, dict values, dataclasses, objects' fields)."""
    found = [] if found is None else found
    if len(found) >= MAX_LEAVES or depth > 6:
        return found
    if isinstance(value, (str, bytes, int, float, bool, dt.date, dt.time, dt.timedelta)) or value is None:
        found.append(value)
    elif isinstance(value, dict):
        for item in list(value.values())[:500]:
            leaves(item, depth + 1, found)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in list(value)[:500]:
            leaves(item, depth + 1, found)
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        for item in dataclasses.fields(value):
            leaves(getattr(value, item.name, None), depth + 1, found)
    elif hasattr(value, "__dict__") and not isinstance(value, (type, types.ModuleType, types.FunctionType)):
        for item in list(vars(value).values())[:100]:
            leaves(item, depth + 1, found)
    else:
        found.append(value)
    return found


def parse_datetime(text: str):
    value = text.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        return dt.datetime.fromisoformat(value)
    except ValueError:
        return None


def check_output(kind: str, params: dict, out):
    """None: the property says nothing of this output; True: it holds; a string: how it is broken."""
    if kind in ("utc", "aware"):
        moments = [v for v in leaves(out) if isinstance(v, dt.datetime)]
        moments += [v for v in leaves(out) if isinstance(v, str) and len(v) <= 40 and DATETIME_TEXT.match(v.strip())]
        if not moments:
            return None
        for moment in moments:
            parsed = parse_datetime(moment) if isinstance(moment, str) else moment
            if parsed is None:
                continue
            offset = parsed.utcoffset()
            if offset is None:
                return f"{short(moment)} has no time zone (naive)"
            if kind == "utc" and offset != dt.timedelta(0):
                return f"{short(moment)} is at UTC{'+' if offset >= dt.timedelta(0) else '-'}{abs(offset)}, not UTC"
        return True
    if kind == "iso_date":
        texts = [v for v in leaves(out) if isinstance(v, str) and len(v) <= 40 and DATE_LIKE.search(v)]
        if not texts:
            return None
        for text in texts:
            stripped = text.strip()
            if not ISO_TEXT.fullmatch(stripped):
                return f"{short(text)} is not an ISO 8601 date"
            try:
                dt.date.fromisoformat(stripped[:10])
            except ValueError:
                return f"{short(text)} is not a real date"
        return True
    if kind == "json":
        if isinstance(out, (str, bytes)):
            try:
                data = json.loads(out)
            except ValueError as exc:
                return f"{short(out)} is not valid JSON ({exc})"
        else:
            try:
                json.dumps(out, allow_nan=False)
            except (TypeError, ValueError) as exc:
                return f"{short(out)} cannot be written as JSON ({exc})"
            data = out
        missing = [key for key in params.get("keys") or [] if not (isinstance(data, dict) and key in data)]
        return f"keys {missing} missing in {short(data)}" if missing else True
    if kind == "range":
        if params.get("target") == "length":
            try:
                values = [len(out)]
            except TypeError:
                return None
        else:
            values = [v for v in leaves(out) if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if not values:
            return None
        low, high = params.get("low"), params.get("high")
        for value in values:
            if isinstance(value, float) and math.isnan(value):
                return "returned nan"
            if low is not None and (value < low or (params.get("low_strict") and value == low)):
                return f"{'length ' if params.get('target') == 'length' else ''}{short(value)} is below {low}"
            if high is not None and (value > high or (params.get("high_strict") and value == high)):
                return f"{'length ' if params.get('target') == 'length' else ''}{short(value)} is above {high}"
        return True
    if kind == "non_empty":
        if out is None:
            return "returned None"
        try:
            return True if len(out) > 0 else f"returned an empty {type(out).__name__}"
        except TypeError:
            return None
    if kind in ("sorted", "unique"):
        if isinstance(out, (set, frozenset)) and kind == "unique":
            return None
        if not isinstance(out, (list, tuple)) or len(out) < 2:
            return None
        if kind == "unique":
            seen = set()
            for item in out:
                marker = item if _hashable(item) else repr(item)
                if marker in seen:
                    return f"{short(item)} appears more than once in {short(out)}"
                seen.add(marker)
            return True
        keys = sort_keys(out, params.get("key"))
        if keys is None:
            return None
        try:
            for i in range(len(keys) - 1):
                broken = keys[i] < keys[i + 1] if params.get("descending") else keys[i] > keys[i + 1]
                if broken:
                    return (f"position {i}: {short(keys[i], 60)} comes before {short(keys[i + 1], 60)} "
                            f"({'descending' if params.get('descending') else 'ascending'} order expected) in "
                            f"{short(out)}")
        except TypeError:
            return None
        return True
    if kind == "not_none":
        return "returned None" if out is None else True
    if kind == "returns_type":
        wanted = NAMED_TYPES.get(params.get("type") or "")
        if wanted is None:
            return None
        if wanted is float:
            ok = isinstance(out, (int, float)) and not isinstance(out, bool)
        elif wanted is int:
            ok = isinstance(out, int) and not isinstance(out, bool)
        else:
            ok = isinstance(out, wanted)
        return True if ok else f"returned a {type(out).__name__} ({short(out, 60)}), not a {params.get('type')}"
    if kind == "format":
        texts = [out] if isinstance(out, str) else [v for v in leaves(out) if isinstance(v, str)]
        if not texts:
            return None
        check = params.get("check") or ""
        for text in texts:
            if check.startswith("method:"):
                ok = text == getattr(text, check.split(":", 1)[1])()
            elif check == "isascii":
                ok = all(ord(ch) < 128 for ch in text)
            else:
                ok = re.fullmatch(check, text) is not None
            if not ok:
                return f"{short(text)} is not {params.get('name')}"
        return True
    return None


def sort_keys(items, key: str | None):
    if not key:
        return list(items)
    names = [key] + [alt for alt in (params_synonym(key),) if alt]
    for name in names:
        try:
            return [item[name] if isinstance(item, dict) else getattr(item, name) for item in items]
        except (KeyError, AttributeError, TypeError, IndexError):
            continue
    first = items[0]
    fields = list(first) if isinstance(first, dict) else list(getattr(first, "__dict__", {}) or {})
    matching = [f for f in fields if isinstance(f, str) and key.lower() in f.lower()]
    if len(matching) == 1:
        return sort_keys(items, matching[0])
    return None


SYNONYMS: dict = {}


def params_synonym(key: str) -> str:
    return SYNONYMS.get(key) or SYNONYMS.get(key.lower()) or ""


# ------------------------------------------------------------------------------------------------------------------ #
# One property on one function
# ------------------------------------------------------------------------------------------------------------------ #

def run_property(check: dict, func, partner, spec: dict, rng: random.Random, deadline: float) -> dict:
    kind, params = check["kind"], check.get("params") or {}
    timeout = float(spec.get("call_timeout_s") or 2.0)
    hints = spec.get("name_hints") or []
    required, _names = parameters(func, hints)
    if kind == "performance":
        return performance(func, required, params, rng, hints, deadline)
    if kind in ("no_exception", "raises"):
        rows = class_examples(required, params.get("input_class") or "any", params.get("family") or "", rng, hints,
                              str(params.get("exception") or ""))
    else:
        rows = examples_for(required, rng, hints, int(spec.get("max_examples") or 40))
    if not rows or (kind in ("idempotent", "roundtrip") and not required):
        return {"status": "not_checked", "reason": "no_inputs"}
    applied, raised, first_error = 0, 0, ""
    for args in rows:
        if time.monotonic() > deadline:
            break
        work = copy.deepcopy(args)
        if kind == "pure":
            original = copy.deepcopy(args)
            ok, out = call(func, work, timeout)
            if not ok:
                raised += 1
                first_error = first_error or error_text(out)
                continue
            applied += 1
            if not same(work, original):
                return fail(applied, args, f"the arguments changed: {short(original, 80)} became {short(work, 80)}")
            continue
        ok, out = call(func, work, timeout)
        if kind == "no_exception":
            if not ok and not isinstance(out, CallTimeout):
                return fail(applied, args, f"raised {error_text(out)}")
            applied += ok
            continue
        if kind == "raises":
            wanted = params.get("exception") or "Exception"
            if ok:
                return fail(applied, args, f"returned {short(out, 80)} instead of raising {wanted}")
            if isinstance(out, CallTimeout):
                continue
            if wanted not in [cls.__name__ for cls in type(out).__mro__]:
                return fail(applied, args, f"raised {error_text(out)} instead of {wanted}")
            applied += 1
            continue
        if not ok:
            raised += 1
            first_error = first_error or error_text(out)
            continue
        if kind == "idempotent":
            ok2, again = call(func, (copy.deepcopy(out),) + tuple(work[1:]), timeout)
            if not ok2:
                return fail(applied, args, f"applying it to its own result {short(out, 60)} raised {error_text(again)}")
            applied += 1
            if not same(again, out):
                return fail(applied, args, f"once gave {short(out, 70)}, twice gave {short(again, 70)}")
            continue
        if kind == "deterministic":
            ok2, again = call(func, copy.deepcopy(args), timeout)
            applied += 1
            if not ok2 or not same(again, out):
                return fail(applied, args, f"first call gave {short(out, 70)}, the second "
                                           f"{short(again, 70) if ok2 else 'raised ' + error_text(again)}")
            continue
        if kind == "roundtrip":
            if partner is None:
                return {"status": "not_checked", "reason": "no_partner"}
            ok2, back = call(partner, (copy.deepcopy(out),) + tuple(copy.deepcopy(args[1:])), timeout)
            applied += 1
            if not ok2:
                return fail(applied, args, f"the inverse of {short(out, 60)} raised {error_text(back)}")
            if not args or not same(back, args[0]):
                return fail(applied, args, f"came back as {short(back, 70)}, not {short(args[0] if args else (), 70)}")
            continue
        verdict = check_output(kind, params, out)
        if verdict is None:
            continue
        applied += 1
        if verdict is not True:
            return fail(applied, args, f"returned {short(out, 90)}: {verdict}")
    if applied >= min(MIN_APPLIED, len(rows)) and applied:
        return {"status": "pass", "examples": applied}
    if time.monotonic() > deadline:
        return {"status": "not_checked", "reason": "budget"}
    if raised and not applied:
        return {"status": "not_checked", "reason": "all_raised", "error": first_error}
    return {"status": "not_checked", "reason": "not_applicable", "examples": applied}


def performance(func, required: list, params: dict, rng: random.Random, hints: list, deadline: float) -> dict:
    bound = float(params.get("seconds") or 0)
    size = int(params.get("size") or 0)
    if bound <= 0 or not required and size:
        return {"status": "not_checked", "reason": "no_inputs"}
    args = big_input(required, size, rng, hints) if required else ()
    if args is None:
        return {"status": "not_checked", "reason": "no_inputs"}
    limit = max(bound * 5, 1.0)
    timings = []
    for _ in range(3):
        if time.monotonic() > deadline:
            break
        work = copy.deepcopy(args)
        started = time.perf_counter()
        ok, out = call(func, work, limit)
        elapsed = time.perf_counter() - started
        if not ok:
            if isinstance(out, CallTimeout):
                return fail(1, ("<input of %d items>" % size,), f"did not finish within {limit:.2f} s "
                                                                  f"(bound {bound * 1000:.0f} ms)")
            return {"status": "not_checked", "reason": "all_raised", "error": error_text(out)}
        timings.append(elapsed)
    if not timings:
        return {"status": "not_checked", "reason": "budget"}
    best = min(timings)
    label = f"an input of {size} items" if size else "its ordinary inputs"
    if best > bound:
        return fail(len(timings), (f"<{label}>",), f"took {best * 1000:.1f} ms on {label} (bound "
                                                   f"{bound * 1000:.1f} ms, best of {len(timings)} runs here)")
    return {"status": "pass", "examples": len(timings), "measured_ms": round(best * 1000, 3)}


def fail(applied: int, args, detail: str) -> dict:
    return {"status": "fail", "examples": applied, "counterexample": short(args[0] if len(args) == 1 else args),
            "detail": detail[:400]}


def error_text(exc) -> str:
    if isinstance(exc, CallTimeout):
        return "a time-out"
    return f"{type(exc).__name__}: {str(exc)[:120]}"


# ------------------------------------------------------------------------------------------------------------------ #
# Loading and the whole run
# ------------------------------------------------------------------------------------------------------------------ #

def load_current(target: dict):
    module = None
    if target.get("module"):
        try:
            module = importlib.import_module(target["module"])
        except BaseException:
            module = None
    if module is None:
        module = load_file(target.get("module") or f"_property_target_{target['id']}", target["path"])
    return getattr(module, target["function"])


def load_file(name: str, path: str):
    """The module of a file, as `name` (relative imports keep working); the module already imported is restored."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    saved = sys.modules.get(name)
    sys.modules[name] = module
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            spec.loader.exec_module(module)
    finally:
        if saved is not None:
            sys.modules[name] = saved
        else:
            sys.modules.pop(name, None)
    return module


def load_original(target: dict):
    if not target.get("original"):
        return None
    module = load_file(target.get("module") or f"_property_original_{target['id']}", target["original"])
    return getattr(module, target["function"], None)


def main(spec_path: str) -> int:
    with open(spec_path, encoding="utf-8") as handle:
        spec = json.load(handle)
    for folder in reversed(spec.get("paths") or []):
        if folder not in sys.path:
            sys.path.insert(0, folder)
    SYNONYMS.update(spec.get("key_synonyms") or {})
    started = time.monotonic()
    budget = float(spec.get("budget_s") or 20.0)
    per_check = float(spec.get("per_check_s") or 6.0)
    targets = {target["id"]: target for target in spec.get("targets") or []}
    loaded, originals, results = {}, {}, []
    for check in spec.get("checks") or []:
        row = {"check": check["id"], "target": check["target"]}
        if time.monotonic() - started > budget:
            results.append({**row, "status": "not_checked", "reason": "budget"})
            continue
        target = targets[check["target"]]
        try:
            if target["id"] not in loaded:
                loaded[target["id"]] = load_current(target)
            func = loaded[target["id"]]
            partner = load_current(targets[check["partner"]]) if check.get("partner") else None
        except BaseException as exc:
            results.append({**row, "status": "not_checked", "reason": "load_error", "error": error_text(exc)})
            continue
        seed = int(spec.get("seed") or 0)
        clock = time.monotonic()
        deadline = min(clock + per_check, started + budget)
        outcome = run_property(check, func, partner, spec, random.Random(seed), deadline)
        outcome["seconds"] = round(time.monotonic() - clock, 3)
        if outcome["status"] == "pass" and target.get("original"):
            outcome["before"] = before(check, target, targets, spec, seed, originals, started, budget, per_check)
        results.append({**row, **outcome})
    payload = {"version": 1, "engine": "builtin", "python": sys.version.split()[0], "results": results}
    text = json.dumps(payload, default=str)
    if spec.get("out"):
        with open(spec["out"], "w", encoding="utf-8") as handle:
            handle.write(text)
    sys.__stdout__.write(RESULT_MARKER + text + "\n")
    return 0


def before(check: dict, target: dict, targets: dict, spec: dict, seed: int, originals: dict, started: float,
           budget: float, per_check: float) -> str:
    """The same property on the ORIGINAL function: pass | fail | not_checked | absent."""
    if time.monotonic() - started > budget:
        return "not_checked"
    try:
        if target["id"] not in originals:
            originals[target["id"]] = load_original(target)
        old = originals[target["id"]]
        partner_id = check.get("partner")
        partner = None
        if partner_id:
            partner_target = targets[partner_id]
            partner = load_original(partner_target) if partner_target.get("original") else load_current(partner_target)
    except BaseException:
        return "not_checked"
    if old is None:
        return "absent"
    deadline = min(time.monotonic() + per_check, started + budget)
    return run_property(check, old, partner, spec, random.Random(seed), deadline)["status"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
