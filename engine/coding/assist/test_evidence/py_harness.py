"""
Standalone harness of the observed-behaviour table (agent.test_evidence): stdlib only, run IN THE SANDBOX with the
project's Python (network off, the project read-only, only the job folder writable).

    python py_harness.py plan.json result.json

It imports each planned module from the project root (and src/), calls every case of the plan and writes what came
back: the value's repr, or the exception's type and message, and for a method the changes of the object's public
attributes, properties and queries. Each call gets fresh arguments (objects of the project's classes are built
again for every call) and, for a method, a freshly prepared object (the preparation is replayed), so no call sees
another's state. A target with "explore" walks a number or a date one step at a time between two samples whose
outcomes differ, and adds the two calls on each side of the change ("added"). A per-call timer and the plan's total
budget bound it. Never imports the engine.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import re
import signal
import sys
import time
from datetime import date, datetime, time as clock, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True   # never a __pycache__ in the project it imports, whatever the command line

REPR_CHARS = 160
MAX_WALK = 24                    # calls per walk between two samples
MAX_REPEAT = 6                   # calls of one repeated call on one object
DEFAULT_REPR = re.compile(r"<([\w.]+) object at 0x[0-9a-fA-F]+>")


RETURNED: list = []              # what the preparing calls returned (an identifier the object made: {"$": "ret"})


class CallTimeout(Exception):
    pass


def returned_id(value):
    """The identifier a preparing call handed back: a number / text, or the `id` of an object."""
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        return value
    found = getattr(value, "id", None)
    return found if isinstance(found, (int, str)) and not isinstance(found, bool) else None


def decode(value):
    if isinstance(value, dict):
        kind = value.get("$")
        if kind == "dec":
            return Decimal(str(value["v"]))
        if kind == "obj":
            return {k: decode(v) for k, v in value["v"].items()}
        if kind == "tuple":
            return tuple(decode(v) for v in value["v"])
        if kind == "undef":
            return None
        if kind == "ret":
            return RETURNED[value["v"]] if value["v"] < len(RETURNED) else None
        if kind == "date":
            return date.fromisoformat(value["v"])
        if kind == "dt":
            moment = datetime.fromisoformat(value["v"])
            return moment.replace(tzinfo=timezone.utc) if value.get("tz") else moment
        if kind == "time":
            return clock.fromisoformat(value["v"])
        if kind == "td":
            return timedelta(seconds=value["v"])
        if kind == "new":
            module = importlib.import_module(value["mod"])
            maker = getattr(module, value["fn"]) if value.get("free") else getattr(module, value["cls"])
            if value.get("fn") and not value.get("free"):
                maker = getattr(maker, value["fn"])
            return maker(*decode(value.get("args") or []), **{k: decode(v) for k, v in (value.get("kw") or {}).items()})
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value


def _plain(value, depth: int = 0) -> str:
    """repr, with the default `<x.Y object at 0x...>` written as Y(field=value, ...) (an address changes every run)."""
    text = repr(value)
    if not DEFAULT_REPR.search(text):
        return text
    if depth < 2 and DEFAULT_REPR.fullmatch(text):
        fields = attributes(value)
        return f"{type(value).__name__}(" + ", ".join(f"{k}={_plain(v, depth + 1)}" for k, v in fields.items()) + ")"
    if isinstance(value, (list, tuple)) and depth < 2:
        inner = ", ".join(_plain(v, depth + 1) for v in value)
        return f"[{inner}]" if isinstance(value, list) else f"({inner})"
    if isinstance(value, dict) and depth < 2:
        return "{" + ", ".join(f"{k!r}: {_plain(v, depth + 1)}" for k, v in value.items()) + "}"
    return DEFAULT_REPR.sub(lambda m: f"<{m.group(1).rsplit('.', 1)[-1]}>", text)


def shown(value, limit: int = REPR_CHARS) -> str:
    try:
        text = _plain(value)
        text = re.sub(r"\bdatetime\.(date|datetime|time|timedelta|timezone)\b", r"\1", text)
    except Exception as exc:                                   # a broken __repr__ is a fact too
        text = f"<repr failed: {type(exc).__name__}>"
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _alarm(_signum, _frame):
    raise CallTimeout("the call took longer than the per-call limit")


def split_kw(values: list, names: list | None) -> tuple[list, dict]:
    """(positional, keywords): names gives, per position, the keyword of a keyword-only argument (None: positional)."""
    names = names or []
    return ([v for i, v in enumerate(values) if i >= len(names) or not names[i]],
            {names[i]: v for i, v in enumerate(values) if i < len(names) and names[i]})


def build(klass, target: dict):
    positional, keywords = split_kw(decode(target["init"]), target.get("init_kw"))
    return klass(*positional, **keywords)


def call(function, args: list, timeout_s: float, props: list | None = None, kw: list | None = None):
    """(raised, text, value) of one call; props: properties of a returned object shown after it; kw: per position,
    the keyword of a keyword-only argument."""
    use_timer = hasattr(signal, "setitimer")
    if use_timer:
        signal.signal(signal.SIGALRM, _alarm)
        signal.setitimer(signal.ITIMER_REAL, timeout_s)
    try:
        positional, keywords = split_kw(decode(args), kw)
        value = function(*positional, **keywords)
        if inspect.isawaitable(value):
            value = asyncio.run(_awaited(value))
        if inspect.isgenerator(value):
            value = list(value)[:50]
        text = shown(value)
        for name in props or []:
            try:
                text += f" | .{name} = {shown(getattr(value, name))}"
            except Exception as exc:
                text += f" | .{name} raises {type(exc).__name__}"
        return False, text, value
    except CallTimeout as exc:
        return True, f"TIMEOUT({exc})", None
    except Exception as exc:
        return True, f"{type(exc).__name__}({str(exc)!r})", None
    finally:
        if use_timer:
            signal.setitimer(signal.ITIMER_REAL, 0)


async def _awaited(value):
    return await value


def attributes(obj) -> dict:
    try:
        items = vars(obj).items()
    except TypeError:
        return {}
    return {k: v for k, v in items if not k.startswith("_") and not callable(v)}


def fingerprint(obj) -> str:
    try:
        return shown(vars(obj), 100_000)
    except TypeError:
        return shown(obj, 100_000)


def snapshot(obj, queries: list, props: list, timeout_s: float) -> dict:
    found = {name: shown(value) for name, value in attributes(obj).items()}
    lists = {name: list(value) for name, value in attributes(obj).items() if isinstance(value, list)}
    for name in props:
        try:
            found[name] = shown(getattr(obj, name))
        except Exception as exc:
            found[name] = f"raises {type(exc).__name__}"
    for name, args in queries:
        raised, text, _ = call(getattr(obj, name), args, timeout_s)
        found[f"{name}({', '.join(shown(decode(a)) for a in args)})"] = ("raises " if raised else "") + text
    return {"shown": found, "lists": lists}


def effects(before: dict, after: dict) -> list[str]:
    found = []
    for key, value in after["shown"].items():
        old = before["shown"].get(key)
        if old == value:
            continue
        if key in after["lists"] and key in before["lists"] and \
                after["lists"][key][:len(before["lists"][key])] == before["lists"][key]:
            found.append(f"{key} += {shown(after['lists'][key][len(before['lists'][key]):])}")
        elif "(" in key:
            found.append(f"{key}: {old} -> {value}")
        else:
            found.append(f"{key} = {value}")
    return found


def prepare(klass, target: dict, method: str, variant: int, timeout_s: float):
    """A new object and the preparation applied to it (method name, args) - the probed method left out. A call
    prepares when it does not raise, changes the object, and returns nothing or builds by its name."""
    RETURNED.clear()
    obj = build(klass, target)
    applied = []
    pending = [m for m in target["methods"] if m["name"] != method and any(m["setup"])]
    for _ in range(2):
        left = []
        for entry in pending:
            groups = entry["setup"][min(variant, len(entry["setup"]) - 1)]
            done = False
            for group in groups:
                for args in group:
                    before = fingerprint(obj)
                    raised, _, value = call(getattr(obj, entry["name"]), args, timeout_s)
                    if not raised and (value is None or entry.get("builds")) and fingerprint(obj) != before:
                        applied.append([entry["name"], args])
                        if returned_id(value) is not None:
                            RETURNED.append(returned_id(value))
                        done = True
                        break
            if not done:
                left.append(entry)
        pending = left
    return obj, applied


def replay(klass, target: dict, applied: list, timeout_s: float):
    RETURNED.clear()
    obj = build(klass, target)
    for name, args in applied:
        _, _, value = call(getattr(obj, name), args, timeout_s)
        if returned_id(value) is not None:
            RETURNED.append(returned_id(value))
    return obj


def repeated(klass, target: dict, entry: dict, applied: list, queries: list, props: list, timeout_s: float) -> list:
    """The same call made again and again on one prepared object until it is refused (at most MAX_REPEAT times):
    one row per case whose first call changed the object - the outcomes in order, up to the first refusal or the
    first call that changes nothing, then what the queries say."""
    rows = []
    for case in entry.get("repeat") or []:
        obj = replay(klass, target, applied, timeout_s)
        before = snapshot(obj, queries, props, timeout_s)
        outcomes = []
        for count in range(MAX_REPEAT):
            mark = fingerprint(obj)
            raised, text, _ = call(getattr(obj, entry["name"]), entry["cases"][case], timeout_s)
            outcomes.append(("raises " if raised else "") + text)
            if raised or fingerprint(obj) == mark:            # refused, or it changes nothing any more
                break
        if len(outcomes) > 1:
            after = snapshot(obj, queries, props, timeout_s)
            rows.append({"m": entry["name"], "v": -2, "c": case, "raised": False, "rep": len(outcomes),
                         "out": " / ".join(outcomes), "fx": effects(before, after),
                         "sub": resolved(entry["cases"][case])})
    return rows


def resolved(args: list) -> dict:
    """{position: text} of the arguments that are identifiers the object made."""
    return {str(i): shown(decode(a)) for i, a in enumerate(args) if isinstance(a, dict) and a.get("$") == "ret"}


# --------------------------------------------------------------------------- #
# Walks: where between two samples does the outcome change?
# --------------------------------------------------------------------------- #

def outcome(raised: bool, text: str) -> str:
    """Numbers reduced to their sign: 3 and 4 behave alike, 0 and 3 do not."""
    def sign(match):
        number = float(match.group(0))
        return "0" if number == 0 else "-" if number < 0 else "+"
    return ("E:" if raised else "R:") + re.sub(r"-?\d+(?:\.\d+)?", sign, text)


def key_of(spec: dict, value):
    try:
        if spec["kind"] == "num":
            return int((Decimal(str(value["v"] if isinstance(value, dict) else value)) / Decimal(spec["unit"])))
        moment = decode(value)
        if isinstance(moment, date) and not isinstance(moment, datetime):
            moment = datetime.combine(moment, clock())
        anchor = datetime.fromisoformat(spec["anchor"])
        if moment.tzinfo is not None:
            anchor = anchor.replace(tzinfo=timezone.utc)
        return int((moment - anchor).total_seconds() // spec["step"])
    except Exception:
        return None


def value_of(spec: dict, key: int):
    if spec["kind"] == "num":
        number = Decimal(key) * Decimal(spec["unit"])
        return {"$": "dec", "v": format(number, "f")} if spec.get("dec") else int(number)
    moment = datetime.fromisoformat(spec["anchor"]) + timedelta(seconds=key * spec["step"])
    if spec["tag"] == "date":
        return {"$": "date", "v": moment.date().isoformat(), **({"tz": 1} if spec.get("tz") else {})}
    return {"$": "dt", "v": moment.isoformat(), **({"tz": 1} if spec.get("tz") else {})}


def explore(entry: dict, run, deadline: float) -> tuple[list, list]:
    """(cases, varied) to add: the two sides of every change of outcome found between two samples."""
    added, varied = [], []
    cases, marks = entry["cases"], entry["varied"]
    base = next((c for c, v in zip(cases, marks) if v < 0), None)
    if base is None:
        return added, varied
    for spec in entry.get("explore") or []:
        index = spec["i"]
        points = {}
        for case, mark in zip(cases, marks):
            if mark == index or mark < 0:
                key = key_of(spec, case[index])
                if key is not None and key not in points:
                    points[key] = case
        known = {key: outcome(*run(case)) for key, case in points.items()}
        order = sorted(known)
        for low, high in zip(order, order[1:]):
            if known[low] == known[high] or high - low <= 1 or time.monotonic() > deadline:
                continue
            low_class, steps = known[low], 0
            while high - low > 1 and steps < MAX_WALK and time.monotonic() < deadline:
                middle = (low + high) // 2
                args = list(base)
                args[index] = value_of(spec, middle)
                steps += 1
                if outcome(*run(args)) == low_class:
                    low = middle
                else:
                    high = middle
            for key in (low, high):
                if key not in points:
                    args = list(base)
                    args[index] = value_of(spec, key)
                    points[key] = args
                    added.append(args)
                    varied.append(index)
    return added, varied


def _walked(entry: dict, result: dict, run, deadline: float) -> None:
    if entry.get("explore"):
        added, varied = explore(entry, run, deadline)
        if added:
            entry["cases"] = entry["cases"] + added
            entry["varied"] = entry["varied"] + varied
            result.setdefault("added", {})[entry.get("name") or ""] = [added, varied]


def run_class(klass, target: dict, timeout_s: float, deadline: float) -> dict:
    result = {"name": target.get("key") or target["name"], "kind": "class", "rows": [], "setup": {}, "queries": []}
    queries = []
    for entry in target["methods"]:
        if not entry.get("query"):
            continue
        obj, _ = prepare(klass, target, entry["name"], 0, timeout_s)
        args_list = entry.get("qargs") or (target["query_args"] if entry["params"] else [[]])
        before = fingerprint(obj)
        answered = [args for args in args_list if not call(getattr(obj, entry["name"]), args, timeout_s)[0]]
        if answered and fingerprint(obj) == before:
            queries += [(entry["name"], args) for args in args_list]
            result["queries"].append(entry["name"])
        if len(result["queries"]) >= 3:
            break
    props = target.get("props") or []
    _, applied_all = prepare(klass, target, "", 0, timeout_s)
    result["setup"]["*"] = applied_all
    again = {name for name, _ in applied_all}
    for entry in target["methods"]:
        if entry["name"] in again:                      # the same preparing call once more ("open('a')" twice)
            obj = replay(klass, target, applied_all, timeout_s)
            raised, text, _ = call(getattr(obj, entry["name"]), entry["cases"][0], timeout_s)
            result["rows"].append({"m": entry["name"], "v": -1, "c": 0, "raised": raised, "out": text, "fx": []})
        if time.monotonic() < deadline:
            mine = [q for q in queries if q[0] != entry["name"]]
            result["rows"] += repeated(klass, target, entry, applied_all, mine, props, timeout_s)
        for variant in range(target["variants"]):
            if time.monotonic() > deadline:
                result["stopped"] = "time budget"
                return result
            _, applied = prepare(klass, target, entry["name"], variant, timeout_s)
            result["setup"].setdefault(entry["name"], []).append(applied)
            mine = [q for q in queries if q[0] != entry["name"]]
            if variant == 0:
                def run(args, applied=applied, name=entry["name"]):
                    return call(getattr(replay(klass, target, applied, timeout_s), name), args, timeout_s)[:2]
                _walked(entry, result, run, deadline)
            for index, args in enumerate(entry["cases"]):
                obj = replay(klass, target, applied, timeout_s)
                before = snapshot(obj, mine, props, timeout_s)
                raised, text, _ = call(getattr(obj, entry["name"]), args, timeout_s)
                after = snapshot(obj, mine, props, timeout_s)
                result["rows"].append({"m": entry["name"], "v": variant, "c": index, "raised": raised, "out": text,
                                       "fx": [] if raised else effects(before, after), "sub": resolved(args)})
    return result


def run_function(function, target: dict, timeout_s: float, deadline: float) -> dict:
    result = {"name": target.get("key") or target["name"], "kind": "function", "rows": []}
    props = target.get("props") or []
    kw = target.get("kw")
    _walked(target, result, lambda args: call(function, args, timeout_s, props, kw)[:2], deadline)
    for index, args in enumerate(target["cases"]):
        raised, text, _ = call(function, args, timeout_s, props, kw)
        result["rows"].append({"m": None, "v": 0, "c": index, "raised": raised, "out": text, "fx": []})
    return result


def main(plan_path: str, result_path: str) -> int:
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    root = Path(plan["root"])
    for folder in (root / "src", root):
        if folder.is_dir():
            sys.path.insert(0, str(folder))
    timeout_s = float(plan.get("per_call_timeout_s", 1.0))
    deadline = time.monotonic() + float(plan.get("max_seconds", 8.0))
    modules = []
    for module_plan in plan["modules"]:
        entry = {"path": module_plan["path"], "targets": []}
        for base in reversed(module_plan.get("bases") or []):     # a monorepo package, then its siblings
            if str(root / base) not in sys.path:
                sys.path.insert(0, str(root / base))
        try:
            module = importlib.import_module(module_plan["module"])
        except BaseException as exc:                           # SystemExit at import is a fact as well
            entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
            modules.append(entry)
            continue
        for target in module_plan["targets"]:
            if time.monotonic() > deadline:
                entry["stopped"] = "time budget"
                break
            thing = getattr(module, target["name"], None)
            if thing is None:
                continue
            try:
                if target["kind"] == "class":
                    entry["targets"].append(run_class(thing, target, timeout_s, deadline))
                else:
                    entry["targets"].append(run_function(thing, target, timeout_s, deadline))
            except Exception as exc:                           # one target that cannot be prepared: the others run
                entry.setdefault("failed", []).append(f"{target['name']}: {type(exc).__name__}: {exc}"[:300])
        modules.append(entry)
    Path(result_path).write_text(json.dumps({"modules": modules, "done": True}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
