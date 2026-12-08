"""
Standalone runtime probe (copied next to its config and run in the sandbox by engine/coding/assist/probes/runner.py).

    python probe_script.py <config.json>

Stdlib only, Python 3.8+, works from any folder. For every target function of the config it imports the module
by file path (the project root and root/src on sys.path, package-aware: a module inside packages is imported under
its dotted name so relative imports work; anything else is loaded from its file under a private name) and runs:

  edge          each generated input once (values rebuilt from JSON specs, fresh objects every call), with a
                per-call timeout (signal.setitimer on POSIX; elsewhere only the global watchdog). The outcome is
                "ret" (short repr, type, fingerprint of the full repr), "exc" (type, message, ORIGIN, line) or
                "timeout". Origin from the traceback: "raise"/"assert" when the innermost frame is a `raise` /
                `assert` statement of the project (deliberate validation), "operation" when an operation of the
                target file itself failed (items[0] on [], d[k], x / 0 ...), "deeper" when it failed in a library
                or another module, "call" when the call never entered the function (wrong arguments).
  differential  the same inputs on the OLD version of the module (loaded from a copy under a private name, inside
                the same package so its relative imports resolve) and the new one; the new one runs twice so a
                non-deterministic function is recognized and not compared.
  complexity    the sized parameters at geometric sizes, best of several repetitions (garbage collector paused),
                stopping early when a call exceeds the time cap (wall). Timed in CPU time (time.process_time), as a
                busy machine stretches long calls more than short ones; Windows counts it in 15.6 ms ticks: wall time.

Coroutines are run with asyncio.run, generators are consumed (first 1000 items). stdout / stderr of the target are
discarded, stdin is empty. The result JSON (config["output"]) is rewritten after every target, so a process killed
by the sandbox still leaves the targets already probed; a watchdog thread stops the whole run at max_seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import hashlib
import importlib
import importlib.util
import inspect
import io
import itertools
import json
import math
import os
import random
import re
import signal
import sys
import threading
import time
import traceback

FORMAT_VERSION = 1
SELF = os.path.realpath(__file__)
GENERATOR_ITEMS = 1000
BATCH_TARGET_S = 0.002                  # a timed batch lasts at least this long (timer and call overhead)
MAX_BATCH = 200
BUILD_BUDGET_S = 0.02                   # argument building allowed per timed batch
REPEATED_TIMEOUTS = 2                   # after this many timeouts in a function, the next calls get SHORT_TIMEOUT_S
SHORT_TIMEOUT_S = 0.25
CLOCK = time.perf_counter if os.name == "nt" else time.process_time     # complexity timings (module docstring)
ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
LETTERS = "abcdefghijklmnopqrstuvwxyz"
SKIP_DIRS = ("site-packages", "dist-packages", ".venv", "venv", "node_modules")


class ProbeTimeout(BaseException):
    """Raised by the per-call alarm (BaseException: `except Exception` in the target does not swallow it)."""


# --------------------------------------------------------------------------- #
# Values from specs
# --------------------------------------------------------------------------- #

def build(spec, n=None):
    kind = spec["k"]
    if kind == "v":
        return spec["v"]
    if kind == "f":
        return float(spec["v"])
    if kind == "rep":
        text = spec["s"] * int(spec["n"])
        return text.encode("utf-8") if spec.get("bytes") else text
    if kind == "b":
        return bytes.fromhex(spec["hex"])
    if kind == "size":
        return int(n)
    if kind in ("list", "tuple", "set", "frozenset"):
        values = [build(item, n) for item in spec["items"]]
        return {"list": list, "tuple": tuple, "set": set, "frozenset": frozenset}[kind](values)
    if kind == "dict":
        return {build(key, n): build(value, n) for key, value in spec["items"]}
    if kind == "sized":
        size = spec.get("n")
        return generate(spec["shape"], int(n if size is None else size), random.Random(spec.get("seed", 7)))
    raise ValueError("unknown value spec: %r" % (kind,))


def _plain(shape):
    while shape.get("t") == "optional":
        shape = shape["of"]
    return shape["of"][0] if shape.get("t") == "union" else shape


def generate(shape, n, rng):
    """A collection of n random elements (or the int n, a random str / bytes of length n)."""
    shape = _plain(shape)
    kind = shape.get("t")
    if kind == "int":
        return n
    if kind == "str":
        return "".join(rng.choice(LETTERS) for _ in range(n))
    if kind == "bytes":
        return bytes(rng.randrange(256) for _ in range(n))
    if kind == "dict":
        return {_key(shape["key"], i): element(shape["value"], rng, n) for i in range(n)}
    if kind == "set":
        values, attempts = set(), 0
        while len(values) < n and attempts < 4 * n + 10:
            values.add(element(shape["of"], rng, 4 * n + 4))
            attempts += 1
        return values
    if kind in ("list", "tuple"):
        if "of" in shape:
            values = [element(shape["of"], rng, n) for _ in range(n)]
        else:
            values = [tuple(element(s, rng, n) for s in shape["items"]) for _ in range(n)]
        return tuple(values) if kind == "tuple" and "of" in shape else values
    return element(shape, rng, n)


def _key(shape, index):
    kind = _plain(shape).get("t")
    if kind == "int":
        return index
    if kind == "float":
        return float(index)
    if kind == "bytes":
        return b"k%d" % index
    return "k%d" % index


def element(shape, rng, n):
    """One random element (small containers inside a sized one)."""
    shape = _plain(shape)
    kind = shape.get("t")
    if kind == "int":
        return rng.randrange(max(1, n))
    if kind == "float":
        return rng.random() * max(1, n)
    if kind == "str":
        return "".join(rng.choice(LETTERS) for _ in range(5))
    if kind == "bytes":
        return bytes(rng.randrange(256) for _ in range(4))
    if kind == "bool":
        return rng.random() < 0.5
    if kind == "literal":
        return rng.choice(shape.get("values") or [None])
    if kind in ("list", "set") and "of" in shape:
        values = [element(shape["of"], rng, n) for _ in range(3)]
        return set(values) if kind == "set" else values
    if kind == "tuple":
        if "of" in shape:
            return tuple(element(shape["of"], rng, n) for _ in range(3))
        return tuple(element(s, rng, n) for s in shape["items"])
    if kind == "dict":
        return {_key(shape["key"], i): element(shape["value"], rng, n) for i in range(2)}
    return None


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

def prepare_path(root):
    here = os.path.dirname(SELF)
    sys.path[:] = [p for p in sys.path if os.path.realpath(p or ".") != here]   # the job folder never shadows a package
    for entry in reversed([root] + [os.path.join(root, "src")] if os.path.isdir(os.path.join(root, "src")) else [root]):
        if entry not in sys.path:
            sys.path.insert(0, entry)


def _load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load %s" % path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module                                # dataclasses / pickling look the module up
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def import_new(dotted, path):
    """The module by its dotted name when it really is this file, else loaded from the file."""
    if dotted:
        try:
            module = importlib.import_module(dotted)
            if os.path.realpath(getattr(module, "__file__", "") or "") == os.path.realpath(path):
                return module
        except BaseException as exc:                          # broken package __init__, missing dependency ...
            if isinstance(exc, KeyboardInterrupt):
                raise
            if not os.path.isfile(path):
                raise
    stem = re.sub(r"\W", "_", os.path.splitext(os.path.basename(path))[0])
    return _load_file("__carlegid_probe_%s" % stem, path)


def import_old(dotted, path):
    """The previous version, inside the same package (its relative imports resolve to the current siblings)."""
    package, _, leaf = (dotted or "").rpartition(".")
    leaf = re.sub(r"\W", "_", leaf or os.path.splitext(os.path.basename(path))[0])
    if package:
        try:
            importlib.import_module(package)
        except Exception:
            package = ""
    name = ("%s.__carlegid_old_%s" % (package, leaf)) if package else "__carlegid_old_%s" % leaf
    return _load_file(name, path)


def resolve(module, qualname):
    target = module
    for part in qualname.split("."):
        target = getattr(target, part)
    return target


# --------------------------------------------------------------------------- #
# One call
# --------------------------------------------------------------------------- #

class Alarm:
    """
    Per-call timeout: SIGALRM interval timer on POSIX main threads; on a main thread without it (Windows) a timer
    thread interrupts the main one (_thread.interrupt_main: a KeyboardInterrupt that invoke() reads as the timeout);
    otherwise nothing (global watchdog only).
    """

    def __init__(self):
        main = threading.current_thread() is threading.main_thread()
        self.enabled = hasattr(signal, "setitimer") and main
        self.fallback = main and not self.enabled
        self.fired = False
        self._timer = None
        if self.enabled:
            signal.signal(signal.SIGALRM, self._fire)

    @staticmethod
    def _fire(signum, frame):
        raise ProbeTimeout()

    def _interrupt(self):
        import _thread

        self.fired = True
        _thread.interrupt_main()

    def arm(self, seconds):
        if self.enabled:
            signal.setitimer(signal.ITIMER_REAL, max(0.001, float(seconds)))
        elif self.fallback:
            self.fired = False
            self._timer = threading.Timer(max(0.001, float(seconds)), self._interrupt)
            self._timer.daemon = True
            self._timer.start()

    def disarm(self):
        if self.enabled:
            signal.setitimer(signal.ITIMER_REAL, 0)
        elif self._timer is not None:
            timer, self._timer = self._timer, None
            timer.cancel()
            timer.join()                 # a fire already under way lands here, inside invoke's try, not after it


def invoke(function, args, kwargs, alarm, timeout_s):
    """("ret", value) | ("exc", exception) | ("timeout", None), with stdout / stderr discarded."""
    sink = io.StringIO()
    value = None
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            alarm.arm(timeout_s)
            try:
                value = function(*args, **kwargs)
                value = _settle(value)
            finally:
                alarm.disarm()
        return "ret", value
    except ProbeTimeout:
        return "timeout", None
    except KeyboardInterrupt as exc:                          # the timer fallback's interrupt (Windows), or the target's
        return ("timeout", None) if getattr(alarm, "fired", False) else ("exc", exc)
    except BaseException as exc:                              # SystemExit, KeyboardInterrupt from the target too
        return "exc", exc
    finally:
        if inspect.iscoroutine(value):
            value.close()
        sink.truncate(0)


def _real(path):
    try:
        return os.path.realpath(path)
    except Exception:
        return path or ""


def _in_project(path, root):
    real = _real(path)
    return real.startswith(root.rstrip(os.sep) + os.sep) and not any(part in real for part in SKIP_DIRS)


def origin_of(exc, target_file, root):
    """(origin, line, code) of an exception: where it came from relative to the target's own code."""
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if _real(f.filename) != SELF]
    if not frames:
        return "call", None, ""
    own = [f for f in frames if _real(f.filename) == target_file]
    inner = frames[-1]
    text = (inner.line or "").strip()
    where = own[-1] if own else None
    line, code = (where.lineno, (where.line or "").strip()) if where else (None, "")
    inner_own = _real(inner.filename) == target_file
    if (inner_own or _in_project(inner.filename, root)) and re.match(r"raise\b", text):
        return "raise", line, code
    if (inner_own or _in_project(inner.filename, root)) and re.match(r"assert\b", text):
        return "assert", line, code
    if inner_own:
        return "operation", line, code
    if not own:
        return "call", None, ""                               # e.g. a wrapper rejected the arguments
    return "deeper", line, code


def short_repr(value, chars):
    try:
        text = ADDRESS.sub("", repr(value))
    except Exception as exc:                                  # a broken __repr__ never breaks the probe
        text = "<%s: repr failed (%s)>" % (type(value).__name__, type(exc).__name__)
    digest = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]
    if len(text) > chars:
        text = text[:chars - 1] + "…"
    return text, digest


def outcome(kind, payload, target_file, root, chars):
    if kind == "timeout":
        return {"s": "timeout"}
    if kind == "ret":
        text, digest = short_repr(payload, chars)
        result = {"s": "ret", "r": text, "t": type(payload).__name__, "h": digest}
        if isinstance(payload, float) and (math.isnan(payload) or math.isinf(payload)):
            result["special"] = "nan" if math.isnan(payload) else "inf"
        return result
    origin, line, code = origin_of(payload, target_file, root)
    message = str(payload) if not isinstance(payload, RecursionError) else "maximum recursion depth exceeded"
    return {"s": "exc", "e": type(payload).__name__, "m": message[:200], "origin": origin, "line": line,
            "code": code[:160]}


def same(a, b):
    if a is None or b is None or a["s"] != b["s"]:
        return False
    if a["s"] == "ret":
        return a["h"] == b["h"]
    if a["s"] == "exc":
        return a["e"] == b["e"]
    return True


# --------------------------------------------------------------------------- #
# Modes
# --------------------------------------------------------------------------- #

def run_cases(target, new, old, alarm, config, deadline, current, results):
    """Appends one entry per case to `results` BEFORE running it (the watchdog then sees the case in progress)."""
    root = config["root_real"]
    chars = int(config.get("repr_chars") or 120)
    timeout_s = float(config.get("per_call_timeout_s") or 2.0)
    differential = old is not None and "differential" in target.get("modes", [])
    new_file, old_file = _real(target["file"]), _real(target.get("old_file") or "")
    timeouts = 0
    for index, case in enumerate(target.get("cases") or []):
        if time.monotonic() > deadline:
            return "time budget"
        entry = {"i": index}
        results.append(entry)
        current["case"] = entry
        limit = timeout_s if timeouts < REPEATED_TIMEOUTS else min(timeout_s, SHORT_TIMEOUT_S)
        entry["new"] = _run_one(new, case, alarm, limit, new_file, root, chars)
        timeouts += entry["new"]["s"] == "timeout"
        if differential and entry["new"]["s"] != "timeout":
            entry["new2"] = _run_one(new, case, alarm, timeout_s, new_file, root, chars)
            entry["old"] = _run_one(old, case, alarm, timeout_s, old_file, root, chars)
    current["case"] = None
    return ""


def _run_one(function, case, alarm, timeout_s, target_file, root, chars):
    try:
        args = [build(spec) for spec in case["args"]]
        kwargs = {name: build(spec) for name, spec in case["kwargs"].items()}
    except Exception as exc:
        return {"s": "skip", "m": "input not built: %s" % exc}
    kind, payload = invoke(function, args, kwargs, alarm, timeout_s)
    return outcome(kind, payload, target_file, root, chars)


def run_complexity(target, function, alarm, deadline, result):
    """Fills result["points"] size by size (the watchdog then keeps the sizes already measured)."""
    plan = target["complexity"]
    cap = float(plan.get("time_cap_s") or 1.0)
    repeats = max(1, int(plan.get("repeats") or 3))
    points, stopped = result.setdefault("points", []), ""
    for n in plan.get("sizes") or []:
        if time.monotonic() + cap > deadline:
            stopped = "time budget"
            break
        point = _measure(function, plan, int(n), repeats, cap, alarm)
        points.append(point)
        if point.get("timeout") or point.get("raised"):
            stopped = "timeout" if point.get("timeout") else "raised"
            break
        if point["s"] > cap:
            stopped = "time cap"
            break
    result["stopped"] = stopped
    return result


def _settle(value):
    if inspect.iscoroutine(value):
        return asyncio.run(value)
    if inspect.isgenerator(value):
        return list(itertools.islice(value, GENERATOR_ITEMS))
    return value


def timed_batch(function, calls, alarm, timeout_s):
    """
    (kind, payload, seconds per call on CLOCK) of len(calls) back-to-back calls: the timer wraps only the loop (the
    alarm, the output redirection and the argument building stay outside it); garbage collector paused. A timeout
    (the alarm: wall time) gives the CLOCK time spent per call of the batch, a lower bound on the same clock.
    """
    sink = io.StringIO()
    gc.collect()
    gc.disable()
    started = None
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            alarm.arm(timeout_s)
            try:
                started = CLOCK()
                for args, kwargs in calls:
                    _settle(function(*args, **kwargs))
                seconds = (CLOCK() - started) / max(1, len(calls))
            finally:
                alarm.disarm()
        return "ret", None, seconds
    except ProbeTimeout:
        return "timeout", None, (CLOCK() - started if started is not None else 0.0) / max(1, len(calls))
    except BaseException as exc:
        return "exc", exc, 0.0
    finally:
        gc.enable()


def _arguments(plan, n, count):
    return [([build(spec, n) for spec in plan["args"]], {name: build(spec, n) for name, spec in plan["kwargs"].items()})
            for _ in range(count)]


def _measure(function, plan, n, repeats, cap, alarm):
    """Best of `repeats` timings at size n; calls shorter than BATCH_TARGET_S are timed in batches."""
    best, batch = None, 1
    started = time.perf_counter()
    calls = _arguments(plan, n, 1)
    build_s = max(time.perf_counter() - started, 1e-7)
    max_batch = max(1, min(MAX_BATCH, int(BUILD_BUDGET_S / build_s)))    # building big inputs has its own cost
    for _ in range(repeats):
        calls = calls if len(calls) == batch else _arguments(plan, n, batch)
        kind, payload, seconds = timed_batch(function, calls, alarm, cap)
        calls = []
        if kind == "timeout":
            return {"n": n, "s": seconds, "timeout": True, "cap": cap}
        if kind == "exc":
            return {"n": n, "raised": type(payload).__name__, "m": str(payload)[:120]}
        best = seconds if best is None else min(best, seconds)
        if seconds > cap / 4:                                     # slow: one repetition is enough
            break
        if seconds * batch < BATCH_TARGET_S:
            batch = min(max_batch, max(batch, int(BATCH_TARGET_S / max(seconds, 1e-7)) + 1))
    return {"n": n, "s": best}


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def write_result(config, data):
    for _ in range(3):
        try:
            text = json.dumps(data, ensure_ascii=False, default=str)
            break
        except (RuntimeError, ValueError):                        # changed while the watchdog was copying it
            continue
    else:
        text = json.dumps({"format": FORMAT_VERSION, "targets": [], "stopped": "result could not be serialized"})
    temporary = config["output"] + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temporary, config["output"])


def probe_target(target, config, alarm, modules, current, share_s):
    """One target within its share of the remaining time (time left / targets left: fast targets leave more)."""
    started = time.monotonic()
    deadline = min(config["deadline"], started + share_s)
    entry = {"id": target["id"], "cases": [], "complexity": None}
    current["entry"] = entry
    try:
        module = modules.get(target["file"])
        if module is None:
            module = modules[target["file"]] = import_new(target.get("module"), target["file"])
        function = resolve(module, target["qualname"])
    except BaseException as exc:
        if isinstance(exc, KeyboardInterrupt):
            raise
        entry["import_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        return entry
    old = None
    if target.get("old_file") and "differential" in target.get("modes", []):
        try:
            old = resolve(import_old(target.get("module"), target["old_file"]), target["qualname"])
        except BaseException as exc:
            if isinstance(exc, KeyboardInterrupt):
                raise
            entry["old_import_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
    modes = target.get("modes", [])
    if "edge" in modes or old is not None:
        entry["stopped"] = run_cases(target, function, old, alarm, config, deadline, current, entry["cases"])
    if "complexity" in modes and target.get("complexity") and time.monotonic() < deadline:
        entry["complexity"] = {"points": [], "stopped": "in progress"}
        run_complexity(target, function, alarm, deadline, entry["complexity"])
    entry["seconds"] = round(time.monotonic() - started, 3)
    return entry


def main(argv):
    with open(argv[1], encoding="utf-8") as handle:
        config = json.load(handle)
    root = config["root"]
    config["root_real"] = _real(root)
    config["deadline"] = time.monotonic() + float(config.get("max_seconds") or 30)
    os.chdir(root)
    prepare_path(root)
    sys.stdin = io.StringIO("")
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 3000))
    data = {"format": FORMAT_VERSION, "python": "%d.%d.%d" % sys.version_info[:3], "targets": [], "stopped": "",
            "done": False}
    current = {"entry": None, "case": None}
    alarm = Alarm()
    data["per_call_timeout"] = alarm.enabled

    def watchdog():
        data["stopped"] = "time budget reached (%.0f s)" % float(config.get("max_seconds") or 30)
        if current.get("case") is not None and "new" not in current["case"]:
            current["case"]["new"] = {"s": "timeout", "hard": True}
        entry = current.get("entry")
        if entry is not None and entry not in data["targets"]:
            data["targets"].append(entry)
        try:
            write_result(config, data)
        finally:
            os._exit(0)

    timer = threading.Timer(float(config.get("max_seconds") or 30) + 2.0, watchdog)
    timer.daemon = True
    timer.start()
    modules = {}
    targets = config.get("targets") or []
    for index, target in enumerate(targets):
        left = config["deadline"] - time.monotonic()
        if left <= 0:
            data["stopped"] = "time budget"
            break
        share = left / (len(targets) - index)
        data["targets"].append(probe_target(target, config, alarm, modules, current, share))
        current["entry"] = None
        write_result(config, data)
    timer.cancel()
    data["done"] = True
    write_result(config, data)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
