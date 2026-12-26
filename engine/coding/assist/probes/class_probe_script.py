"""
Standalone old-versus-new run of CLASSES (copied beside probe_script.py and run in the sandbox by class_probe.py).

    python class_probe_script.py <config.json>            runs itself twice, "new" and "old", and joins the results
    python class_probe_script.py <config.json> new|old    one side: <folder>/<side>.json

The old side sees the whole project as it was before the turn: every file the turn changed is imported with its old text
under its own name, a file the turn created does not exist, a file it deleted does. A refactor that moves code between
files is then compared with what really ran before, not with old code beside new neighbours.

For every class and every constructor call: the outcome of the call, then on a FRESH object each: public attributes,
properties, methods, str / repr / len / bool; then the comparisons of the first objects. Everything runs twice, so what
is not deterministic is left out. Standard library only, Python 3.8+.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import inspect
import io
import json
import linecache
import operator
import os
import subprocess
import sys
import time

import probe_script as base

FORMAT_VERSION = 1
SIDES = ("new", "old")
MAX_PAIRS = 6
MAX_ATTRIBUTES = 20


# --------------------------------------------------------------------------- #
# The project as it was before the turn
# --------------------------------------------------------------------------- #

class _OldLoader(importlib.abc.SourceLoader):
    def __init__(self, path, text):
        self.path, self.text = path, text

    def get_filename(self, fullname):
        return self.path

    def get_data(self, path):
        if os.path.realpath(path) == os.path.realpath(self.path):
            return self.text.encode("utf-8")
        raise OSError(path)                                    # no cached bytecode: it is the new file's


class OldFiles(importlib.abc.MetaPathFinder):
    """files: {real path: text before the turn, None = the file did not exist}."""

    def __init__(self, files):
        self.files = files
        for path, text in files.items():
            if text is not None:                               # tracebacks show the old lines (None: never checked again)
                linecache.cache[path] = (len(text), None, text.splitlines(True), path)

    def find_spec(self, fullname, path=None, target=None):
        leaf = fullname.rpartition(".")[2]
        for entry in (sys.path if path is None else list(path)):
            folder = os.path.realpath(entry or ".")
            for candidate, package in ((os.path.join(folder, leaf, "__init__.py"), True),
                                       (os.path.join(folder, leaf + ".py"), False)):
                if candidate in self.files:
                    text = self.files[candidate]
                    if text is None:
                        continue                               # as if it were not there; look on
                    return importlib.util.spec_from_file_location(
                        fullname, candidate, loader=_OldLoader(candidate, text),
                        submodule_search_locations=[os.path.dirname(candidate)] if package else None)
                if os.path.isfile(candidate):
                    return None                                # an unchanged file comes first: the normal import
        if any(os.path.realpath(os.path.join(e or ".", leaf + ".py")) in self.files
               or os.path.realpath(os.path.join(e or ".", leaf, "__init__.py")) in self.files
               for e in (sys.path if path is None else list(path))):
            raise ModuleNotFoundError("No module named %r" % fullname, name=fullname)     # created by the turn
        return None


# --------------------------------------------------------------------------- #
# One side
# --------------------------------------------------------------------------- #

OBSERVERS = {"str": str, "repr": repr, "len": len, "bool": bool}


class Side:
    def __init__(self, config, target, alarm):
        self.config, self.target, self.alarm = config, target, alarm
        self.file = os.path.realpath(target["file"])
        module = importlib.import_module(target["module"])
        self.cls = base.resolve(module, target["qualname"])
        self.limit = float(config.get("per_call_timeout_s") or 2.0)

    def _call(self, function, args, kwargs):
        kind, payload = base.invoke(function, args, kwargs, self.alarm, self.limit)
        result = base.outcome(kind, payload, self.file, self.config["root_real"], int(self.config.get("repr_chars") or 120))
        if kind == "exc":
            result["bases"] = [item.__name__ for item in type(payload).__mro__]
        return payload if kind == "ret" else None, result

    def _built(self, case):
        try:
            return ([base.build(spec) for spec in case["args"]],
                    {name: base.build(spec) for name, spec in case["kwargs"].items()})
        except Exception:
            return None

    def _make(self, case):
        built = self._built(case)
        if built is None:
            return None, {"s": "skip"}
        return self._call(self.cls, *built)

    def _attributes(self, instance):
        """Public data of an object, read by name: an attribute that became a property is still there."""
        names = set(vars(instance)) if hasattr(instance, "__dict__") else set()
        for name in dir(type(instance)):
            value = inspect.getattr_static(type(instance), name, None)
            if inspect.isdatadescriptor(value) or isinstance(value, (int, float, str, bytes, tuple, list, dict, set, frozenset)):
                names.add(name)
        found = {}
        for name in sorted(names):
            if not name.startswith("_") and len(found) < MAX_ATTRIBUTES:
                value, result = self._call(operator.attrgetter(name), [instance], {})
                if result["s"] == "ret":
                    found[name] = result.get("h")
        return found

    def _observe(self, case, observer):
        instance, made = self._make(case)
        if made["s"] != "ret":
            return {"s": "skip"}
        kind, name = observer["kind"], observer["name"]
        if kind == "builtin":
            return self._call(OBSERVERS[name], [instance], {})[1]
        if kind == "property":
            return self._call(operator.attrgetter(name), [instance], {})[1]
        method, found = self._call(operator.attrgetter(name), [instance], {})
        if found["s"] != "ret":
            return found
        built = self._built(observer)
        return {"s": "skip"} if built is None else self._call(method, *built)[1]

    def run(self, deadline):
        """{label: outcome}; "attrs" holds the public attributes of every object made."""
        found, attributes = {}, {}
        cases, valid = self.target["cases"], []
        for case in cases:
            if time.monotonic() > deadline:
                return found, attributes, "time budget"
            instance, made = self._make(case)
            if made["s"] != "ret":
                found[case["label"]] = made
                continue
            found[case["label"]] = {"s": "ret", "r": "an object", "t": "", "h": ""}     # its data are looked at below
            valid.append(case)
            attributes[case["label"]] = self._attributes(instance)
        for case in valid[:int(self.config.get("max_objects") or 6)]:
            for observer in self.target["observers"]:
                if time.monotonic() > deadline:
                    return found, attributes, "time budget"
                found[observer["label"].replace("{}", case["label"])] = self._observe(case, observer)
        labels = [(a, b) for a in cases[:5] for b in cases[:5]][:25]
        for symbol in self.target["operators"]:
            done = 0
            for left, right in labels:
                if done >= MAX_PAIRS or time.monotonic() > deadline:
                    break
                one, first = self._make(left)
                two, second = self._make(right)
                if first["s"] != "ret" or second["s"] != "ret":
                    continue
                done += 1
                function = {"==": operator.eq, "<": operator.lt, "<=": operator.le, ">": operator.gt,
                            ">=": operator.ge}[symbol]
                found["%s %s %s" % (left["label"], symbol, right["label"])] = self._call(function, [one, two], {})[1]
        return found, attributes, ""


def run_side(config, side):
    root = config["root"]
    config["root_real"] = os.path.realpath(root)
    os.chdir(root)
    base.prepare_path(root)
    if side == "old":
        sys.meta_path.insert(0, OldFiles({os.path.realpath(path): text for path, text in config["old_files"].items()}))
    sys.stdin = io.StringIO("")
    alarm, results = base.Alarm(), {}
    deadline = time.monotonic() + float(config.get("max_seconds") or 10) / 2
    for target in config["targets"]:
        try:
            runner = Side(config, target, alarm)
            first, attributes, stopped = runner.run(deadline)
            again, attributes_again, _ = runner.run(deadline)
        except BaseException as exc:
            if isinstance(exc, KeyboardInterrupt):
                raise
            results[target["id"]] = {"error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
            continue
        results[target["id"]] = {
            "outcomes": {label: value for label, value in first.items() if base.same(value, again.get(label))},
            "attributes": {label: {name: digest for name, digest in values.items()
                                   if attributes_again.get(label, {}).get(name) == digest}
                           for label, values in attributes.items()},
            "stopped": stopped}
    return results


def main(argv):
    with open(argv[1], encoding="utf-8") as handle:
        config = json.load(handle)
    folder = os.path.dirname(os.path.realpath(argv[1]))
    if len(argv) > 2:
        results = run_side(config, argv[2])
        with open(os.path.join(folder, argv[2] + ".json"), "w", encoding="utf-8") as handle:
            json.dump(results, handle)
        return 0
    data = {"format": FORMAT_VERSION}
    children = [subprocess.Popen([sys.executable, os.path.realpath(__file__), argv[1], side],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                for side in SIDES]                             # together: the wait is the longer one
    limit = time.monotonic() + float(config.get("max_seconds") or 10)
    for side, child in zip(SIDES, children):
        try:
            _, errors = child.communicate(timeout=max(0.5, limit - time.monotonic()))
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            data["stopped"] = "time budget"
            continue
        path = os.path.join(folder, side + ".json")
        if child.returncode == 0 and os.path.isfile(path):
            with open(path, encoding="utf-8") as handle:
                data[side] = json.load(handle)
        else:
            data["stopped"] = "%s: %s" % (side, errors.decode("utf-8", "replace")[-200:])
    with open(config["output"], "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
