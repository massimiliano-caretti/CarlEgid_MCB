"""
Standalone harness of the observed-behaviour table (agent.test_evidence): stdlib only, run IN THE SANDBOX with the
project's Python (network off, the project read-only, only the job folder writable).

    python py_harness.py plan.json result.json

It imports each planned module from the project root (and src/), calls every case of the plan and writes what came
back: the value's repr, or the exception's type and message, and for a method the changes of the object's public
attributes and of its queries. Each call gets fresh arguments and, for a method, a freshly prepared object (the
preparation is replayed), so no call sees another's state. A per-call timer and the plan's total budget bound it.
Never imports the engine.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import signal
import sys
import time
from decimal import Decimal
from pathlib import Path

REPR_CHARS = 160


class CallTimeout(Exception):
    pass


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
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value


def shown(value) -> str:
    try:
        text = repr(value)
    except Exception as exc:                                   # a broken __repr__ is a fact too
        text = f"<repr failed: {type(exc).__name__}>"
    return text if len(text) <= REPR_CHARS else text[:REPR_CHARS - 3] + "..."


def _alarm(_signum, _frame):
    raise CallTimeout("the call took longer than the per-call limit")


def call(function, args: list, timeout_s: float):
    """(raised, text, value) of one call."""
    use_timer = hasattr(signal, "setitimer")
    if use_timer:
        signal.signal(signal.SIGALRM, _alarm)
        signal.setitimer(signal.ITIMER_REAL, timeout_s)
    try:
        value = function(*decode(args))
        if inspect.isawaitable(value):
            value = asyncio.run(_awaited(value))
        if inspect.isgenerator(value):
            value = list(value)[:50]
        return False, shown(value), value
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


def snapshot(obj, queries: list, timeout_s: float) -> dict:
    found = {name: shown(value) for name, value in attributes(obj).items()}
    lists = {name: list(value) for name, value in attributes(obj).items() if isinstance(value, list)}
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
    """A new object and the preparation applied to it (method name, args) - the probed method left out."""
    obj = klass(*decode(target["init"]))
    applied = []
    pending = [m for m in target["methods"] if m["name"] != method]
    for _ in range(2):
        left = []
        for entry in pending:
            groups = entry["setup"][min(variant, len(entry["setup"]) - 1)]
            done = False
            for group in groups:
                for args in group:
                    raised, _, value = call(getattr(obj, entry["name"]), args, timeout_s)
                    if not raised and value is None:
                        applied.append([entry["name"], args])
                        done = True
                        break
            if not done:
                left.append(entry)
        pending = left
    return obj, applied


def replay(klass, target: dict, applied: list, timeout_s: float):
    obj = klass(*decode(target["init"]))
    for name, args in applied:
        call(getattr(obj, name), args, timeout_s)
    return obj


def run_class(klass, target: dict, timeout_s: float, deadline: float) -> dict:
    result = {"name": target["name"], "kind": "class", "rows": [], "setup": {}, "queries": []}
    queries = []
    for entry in target["methods"]:
        if not entry.get("query"):
            continue
        obj, _ = prepare(klass, target, entry["name"], 0, timeout_s)
        args_list = target["query_args"] if entry["params"] else [[]]
        before = attributes(obj)
        if any(not call(getattr(obj, entry["name"]), args, timeout_s)[0] for args in args_list) \
                and attributes(obj).keys() == before.keys():
            queries += [(entry["name"], args) for args in args_list]
            result["queries"].append(entry["name"])
        if len(result["queries"]) >= 2:
            break
    _, applied_all = prepare(klass, target, "", 0, timeout_s)
    result["setup"]["*"] = applied_all
    again = {name for name, _ in applied_all}
    for entry in target["methods"]:
        if entry["name"] in again:                      # the same preparing call once more ("open('a')" twice)
            obj = replay(klass, target, applied_all, timeout_s)
            raised, text, _ = call(getattr(obj, entry["name"]), entry["cases"][0], timeout_s)
            result["rows"].append({"m": entry["name"], "v": -1, "c": 0, "raised": raised, "out": text, "fx": []})
        for variant in range(target["variants"]):
            if time.monotonic() > deadline:
                result["stopped"] = "time budget"
                return result
            _, applied = prepare(klass, target, entry["name"], variant, timeout_s)
            result["setup"].setdefault(entry["name"], []).append(applied)
            mine = [q for q in queries if q[0] != entry["name"]]
            for index, args in enumerate(entry["cases"]):
                obj = replay(klass, target, applied, timeout_s)
                before = snapshot(obj, mine, timeout_s)
                raised, text, _ = call(getattr(obj, entry["name"]), args, timeout_s)
                after = snapshot(obj, mine, timeout_s)
                result["rows"].append({"m": entry["name"], "v": variant, "c": index, "raised": raised, "out": text,
                                       "fx": [] if raised else effects(before, after)})
    return result


def run_function(function, target: dict, timeout_s: float) -> dict:
    rows = []
    for index, args in enumerate(target["cases"]):
        raised, text, _ = call(function, args, timeout_s)
        rows.append({"m": None, "v": 0, "c": index, "raised": raised, "out": text, "fx": []})
    return {"name": target["name"], "kind": "function", "rows": rows}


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
            if target["kind"] == "class":
                entry["targets"].append(run_class(thing, target, timeout_s, deadline))
            else:
                entry["targets"].append(run_function(thing, target, timeout_s))
        modules.append(entry)
    Path(result_path).write_text(json.dumps({"modules": modules, "done": True}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
