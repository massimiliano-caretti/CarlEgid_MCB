"""
The public API of carlegid-sdk, frozen in integrations/python-client/public_api.json (SDK 1.0, semantic versioning).

    python scripts/dev/sdk_public_api.py            compare the SDK with the snapshot: exit code 1 on any difference,
                                                    each one listed with the version it needs
    python scripts/dev/sdk_public_api.py --write    record the SDK as it is now; refused while the version in
                                                    carlegid_sdk/version.py is not raised as the differences need

Public = every name in `__all__` of PUBLIC_MODULES (anything else is internal, even without a leading underscore).
For each one the snapshot keeps its kind and signature (parameter names, kinds, positions, defaults, annotations);
for a class also its base classes, dataclass fields, public methods and properties, class attributes and the
instance attributes its __init__ sets. Besides the names: the engine events the SDK turns into messages (with the
event fields it reads, checked against docs/stream_events.schema.json by tests/clients/test_sdk_public_api.py), the
keys of the dicts a TurnResult carries, and the `carlegid-sdk` command's sub-commands and options.

What a difference needs (diff()):
    breaking   something removed (name, parameter, field, method, attribute, event, option, choice), a parameter's
               kind or position changed, a default changed or dropped, a new required parameter   -> MAJOR version
    additions  something new (name, optional parameter, field, method, event, option, choice)    -> MINOR version
    changes    an annotation changed (a widened type; a narrowed one is breaking: say so in the CHANGELOG) -> MINOR
    notes      the engine fields the SDK reads changed (nothing a script sees)                    -> any version
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import dataclasses
import importlib
import inspect
import json
import re
import sys
import textwrap
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "integrations" / "python-client"
SNAPSHOT = PACKAGE / "public_api.json"
EVENT_SCHEMA = ROOT / "docs" / "stream_events.schema.json"
COMMAND = "python scripts/dev/sdk_public_api.py"
PUBLIC_MODULES = ("carlegid_sdk", "carlegid_client", "carlegid_sdk.compat", "carlegid_sdk.runs",
                  "carlegid_sdk.turn_result", "carlegid_sdk.graph")
DUNDERS = {"__aenter__", "__aexit__", "__enter__", "__exit__", "__iter__", "__aiter__", "__call__", "__str__"}
CATEGORIES = ("breaking", "additions", "changes", "notes")
NEEDS = {"breaking": "major", "additions": "minor", "changes": "minor", "notes": "patch"}
SAMPLE_HINTS = {"activity": {"phase": "done"}}            # the value that opens a branch reading more fields


def _load() -> None:
    if str(PACKAGE) not in sys.path:
        sys.path.insert(0, str(PACKAGE))


# --------------------------------------------------------------------------- #
# The surface
# --------------------------------------------------------------------------- #

def _annotation(value: Any) -> str:
    if value is inspect.Parameter.empty:
        return ""
    return value if isinstance(value, str) else inspect.formatannotation(value)


def params_of(function: Any, skip_first: bool = False) -> list[dict] | None:
    try:
        parameters = list(inspect.signature(function).parameters.values())
    except (TypeError, ValueError):
        return None
    out = []
    for parameter in parameters[1:] if skip_first else parameters:
        entry = {"name": parameter.name, "kind": parameter.kind.name, "annotation": _annotation(parameter.annotation)}
        if parameter.default is not inspect.Parameter.empty:
            entry["default"] = repr(parameter.default)
        out.append(entry)
    return out


def _function_kind(function: Any, prefix: str = "") -> str:
    if inspect.isasyncgenfunction(function):
        return prefix + "async generator"
    if inspect.iscoroutinefunction(function):
        return prefix + "async"
    return prefix + "sync"


def _init_attributes(cls: type) -> list[str]:
    """The public `self.<name>` attributes the class's own __init__ sets (none for a generated __init__)."""
    init = cls.__dict__.get("__init__")
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(init)))
    except (OSError, TypeError, SyntaxError):
        return []
    names: set[str] = set()
    for node in ast.walk(tree):
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, ast.AnnAssign) else [])
        for target in targets:
            for item in target.elts if isinstance(target, ast.Tuple) else [target]:
                if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name) and item.value.id == "self":
                    names.add(item.attr)
    return sorted(name for name in names if not name.startswith("_"))


def _own(owner: type) -> bool:
    return owner.__module__.split(".")[0] in ("carlegid_sdk", "carlegid_client")


def class_entry(cls: type) -> dict:
    fields = {f.name: _annotation(f.type) for f in dataclasses.fields(cls)} if dataclasses.is_dataclass(cls) else {}
    methods: dict[str, dict] = {}
    attributes: dict[str, str] = {}
    for name in sorted(dir(cls)):
        if (name.startswith("_") and name not in DUNDERS) or name in fields:
            continue
        owner = next((base for base in cls.__mro__ if name in base.__dict__), None)
        if owner is None or not _own(owner):
            continue
        value = owner.__dict__[name]
        if isinstance(value, property):
            methods[name] = {"kind": "property"}
        elif isinstance(value, staticmethod):
            methods[name] = {"kind": _function_kind(value.__func__, "static "), "params": params_of(value.__func__)}
        elif isinstance(value, classmethod):
            methods[name] = {"kind": _function_kind(value.__func__, "class "),
                             "params": params_of(value.__func__, skip_first=True)}
        elif inspect.isfunction(value):
            methods[name] = {"kind": _function_kind(value), "params": params_of(value, skip_first=True)}
        else:
            attributes[name] = type(value).__name__
    return {"kind": "class", "bases": [base.__name__ for base in cls.__mro__[1:] if base is not object],
            "init": params_of(cls), "fields": fields, "methods": methods, "class_attributes": attributes,
            "attributes": sorted({name for base in cls.__mro__ if _own(base) for name in _init_attributes(base)})}


def entry_of(value: Any) -> dict:
    if inspect.isclass(value):
        return class_entry(value)
    if inspect.isroutine(value):
        return {"kind": _function_kind(value) + " function", "params": params_of(value)}
    return {"kind": "constant", "type": type(value).__name__}


def _sample(prop: dict, truthy: bool) -> Any:
    kind = prop.get("type")
    kind = kind[0] if isinstance(kind, list) else kind
    if not truthy:
        return {"object": {}, "array": [], "boolean": False, "integer": 0, "number": 0.0}.get(kind, "")
    return {"object": {}, "array": [], "boolean": True, "integer": 1, "number": 1.0}.get(kind, "x")


class _Reading(dict):
    """An event that records the fields read from it."""

    def __init__(self, data: dict, seen: set[str]):
        super().__init__(data)
        self.seen = seen

    def get(self, key: Any, default: Any = None) -> Any:
        self.seen.add(key)
        return super().get(key, default)

    def __getitem__(self, key: Any) -> Any:
        self.seen.add(key)
        return super().__getitem__(key)

    def __contains__(self, key: Any) -> bool:
        self.seen.add(key)
        return super().__contains__(key)


def _read_by_sdk(event: dict, seen: set[str]) -> str:
    """Runs every reader of the SDK on the event; the message class parse_event() makes of it."""
    from carlegid_client import CarlEgidClient as HttpClient
    from carlegid_sdk.messages import ResultCollector, parse_event
    from carlegid_sdk.permissions import context_of, decide

    message = parse_event(_Reading(event, seen), True)
    ResultCollector().add(_Reading(event, seen))
    if event.get("type") == "permission_request":
        context_of(_Reading(event, seen), None)
        asyncio.run(decide(lambda *args: "deny", "deny", _Reading(event, seen), None))
    http = HttpClient("http://127.0.0.1:9")
    http.request = lambda *args, **kwargs: None                       # never sent anywhere
    http.stream = lambda path, body: iter([_Reading(event, seen)])
    http.ask("x", on_permission=lambda item: "deny")
    return type(message).__name__ if message is not None else ""


def events() -> dict[str, dict]:
    """Engine event type -> the message the SDK makes of it and the fields it reads (types it ignores left out)."""
    definitions = json.loads(EVENT_SCHEMA.read_text(encoding="utf-8"))["$defs"]
    out: dict[str, dict] = {}
    for kind in sorted(definitions):
        properties = {name: prop for name, prop in definitions[kind].get("properties", {}).items() if name != "type"}
        seen: set[str] = set()
        messages = set()
        for truthy in (True, False):
            sample = {name: _sample(prop, truthy) for name, prop in properties.items()}
            messages.add(_read_by_sdk({**sample, **SAMPLE_HINTS.get(kind, {}), "type": kind}, seen))
        messages.add(_read_by_sdk({"type": kind}, seen))
        messages.discard("")
        message = sorted(messages)[0] if messages else ""
        reads = sorted(str(name) for name in seen - {"type"})
        if message != "RawEvent" or reads:
            out[kind] = {"message": message or None, "reads": reads}
    out["*"] = {"message": "RawEvent", "reads": []}                  # any other type: passed through unchanged
    return out


def result_keys() -> dict[str, list[str]]:
    from carlegid_sdk.turn_result import build
    tested = build([], {"timeline": [{"kind": "test", "command": "pytest"}]})
    return {"TurnResult.resources": sorted(tested.resources), "TurnResult.tests": sorted(tested.tests or {})}


def command() -> dict[str, dict]:
    """`carlegid-sdk ...` sub-command -> {option dest: {flags, default, choices, nargs, required}}."""
    from carlegid_sdk.cli import parser

    out: dict[str, dict] = {}

    def walk(current: argparse.ArgumentParser, prefix: str) -> None:
        options: dict[str, dict] = {}
        for action in current._actions:                                 # noqa: SLF001 (argparse has no public walk)
            if isinstance(action, argparse._SubParsersAction):           # noqa: SLF001
                for name, child in action.choices.items():
                    walk(child, f"{prefix} {name}")
            elif not isinstance(action, argparse._HelpAction):           # noqa: SLF001
                options[action.dest] = {"flags": list(action.option_strings), "default": repr(action.default),
                                        "choices": list(action.choices or []), "nargs": repr(action.nargs),
                                        "required": bool(action.required)}
        if not any(isinstance(a, argparse._SubParsersAction) for a in current._actions):   # noqa: SLF001
            out[prefix] = options

    walk(parser(), "carlegid-sdk")
    return out


def surface() -> dict:
    """The public API as it is now (see the module's docstring)."""
    _load()
    import carlegid_sdk

    modules = {}
    for name in PUBLIC_MODULES:
        module = importlib.import_module(name)
        modules[name] = {item: entry_of(getattr(module, item)) for item in sorted(module.__all__)}
    return {"sdk_version": carlegid_sdk.__version__, "modules": modules, "events": events(),
            "result_keys": result_keys(), "command": command()}


# --------------------------------------------------------------------------- #
# Differences
# --------------------------------------------------------------------------- #

def _keyed(out: dict, where: str, old: dict, new: dict, compare: Any = None, removed: str = "breaking") -> None:
    for key in sorted(old.keys() - new.keys()):
        out[removed].append(f"{where}{key}: removed")
    for key in sorted(new.keys() - old.keys()):
        out["additions"].append(f"{where}{key}: new")
    if compare is not None:
        for key in sorted(old.keys() & new.keys()):
            compare(out, f"{where}{key}", old[key], new[key])


POSITIONAL = ("POSITIONAL_ONLY", "POSITIONAL_OR_KEYWORD")
VARIADIC = ("VAR_POSITIONAL", "VAR_KEYWORD")


def _params(out: dict, where: str, old: list[dict] | None, new: list[dict] | None) -> None:
    if old is None or new is None:
        if old != new:
            out["breaking"].append(f"{where}: signature {'no longer readable' if new is None else 'now readable'}")
        return
    before, after = {p["name"]: p for p in old}, {p["name"]: p for p in new}
    places_before = [p["name"] for p in old if p["kind"] in POSITIONAL]
    places_after = [p["name"] for p in new if p["kind"] in POSITIONAL]
    for name, item in before.items():
        if name not in after:
            out["breaking"].append(f"{where}({name}): parameter removed")
            continue
        now = after[name]
        if item["kind"] != now["kind"]:
            widened = item["kind"] == "KEYWORD_ONLY" and now["kind"] == "POSITIONAL_OR_KEYWORD"
            out["changes" if widened else "breaking"].append(f"{where}({name}): {item['kind']} -> {now['kind']}")
        elif name in places_before and name in places_after and \
                places_before.index(name) != places_after.index(name):
            out["breaking"].append(f"{where}({name}): position {places_before.index(name)} -> "
                                   f"{places_after.index(name)}")
        if "default" in item and item.get("default") != now.get("default"):
            change = "dropped" if "default" not in now else f"{item['default']} -> {now['default']}"
            out["breaking"].append(f"{where}({name}): default {change}")
        if item["annotation"] != now["annotation"]:
            out["changes"].append(f"{where}({name}): annotation {item['annotation']!r} -> {now['annotation']!r}")
    for name, item in after.items():
        if name in before:
            continue
        optional = "default" in item or item["kind"] in VARIADIC
        out["additions" if optional else "breaking"].append(
            f"{where}({name}): new {'optional' if optional else 'REQUIRED'} parameter")


def _member(out: dict, where: str, old: dict, new: dict) -> None:
    if old.get("kind") != new.get("kind"):
        out["breaking"].append(f"{where}: {old.get('kind')} -> {new.get('kind')}")
        return
    if "params" in old:
        _params(out, where, old["params"], new.get("params"))


def _annotations(out: dict, where: str, old: str, new: str) -> None:
    if old != new:
        out["changes"].append(f"{where}: annotation {old!r} -> {new!r}")


def _entry(out: dict, where: str, old: dict, new: dict) -> None:
    if old.get("kind") != new.get("kind"):
        out["breaking"].append(f"{where}: {old.get('kind')} -> {new.get('kind')}")
    elif old["kind"] == "class":
        _keyed(out, f"{where} base ", dict.fromkeys(old["bases"]), dict.fromkeys(new["bases"]))
        _params(out, f"{where}()", old["init"], new["init"])
        _keyed(out, f"{where}.", old["fields"], new["fields"], _annotations)
        _keyed(out, f"{where}.", old["methods"], new["methods"], _member)
        _keyed(out, f"{where}.", old["class_attributes"], new["class_attributes"])
        _keyed(out, f"{where}.", dict.fromkeys(old["attributes"]), dict.fromkeys(new["attributes"]))
    elif "params" in old:
        _params(out, where, old["params"], new.get("params"))
    elif old.get("type") != new.get("type"):
        out["breaking"].append(f"{where}: {old.get('type')} -> {new.get('type')}")


def _event(out: dict, where: str, old: dict, new: dict) -> None:
    if old["message"] != new["message"]:
        out["breaking"].append(f"{where}: message {old['message']} -> {new['message']}")
    if old["reads"] != new["reads"]:
        out["notes"].append(f"{where}: fields read {old['reads']} -> {new['reads']}")


def _option(out: dict, where: str, old: dict, new: dict) -> None:
    lost = [flag for flag in old["flags"] if flag not in new["flags"]]
    if lost or old["default"] != new["default"] or old["nargs"] != new["nargs"] or new["required"] > old["required"]:
        out["breaking"].append(f"{where}: {old} -> {new}")
    _keyed(out, f"{where} choice ", dict.fromkeys(old["choices"]), dict.fromkeys(new["choices"]))
    if not lost and sorted(new["flags"]) != sorted(old["flags"]):
        out["additions"].append(f"{where}: new spelling {new['flags']}")


def _new_option(out: dict, where: str, old: dict, new: dict) -> None:
    _keyed(out, f"{where} --", old, new, _option)
    for key in sorted(new.keys() - old.keys()):
        if new[key]["required"]:                                    # a new option nobody passes today
            out["breaking"].append(f"{where} --{key}: new REQUIRED option")


def diff(old: dict, new: dict) -> dict[str, list[str]]:
    """{category: [what differs]} between two surfaces (the categories of the module's docstring)."""
    out: dict[str, list[str]] = {category: [] for category in CATEGORIES}
    _keyed(out, "", old["modules"], new["modules"],
           lambda o, where, a, b: _keyed(o, f"{where}.", a, b, _entry))
    _keyed(out, "event ", old["events"], new["events"], _event)
    _keyed(out, "", {k: dict.fromkeys(v) for k, v in old["result_keys"].items()},
           {k: dict.fromkeys(v) for k, v in new["result_keys"].items()},
           lambda o, where, a, b: _keyed(o, f"{where}[", a, b))
    _keyed(out, "", old["command"], new["command"], _new_option)
    return out


# --------------------------------------------------------------------------- #
# Versions
# --------------------------------------------------------------------------- #

def parse_version(text: str) -> tuple[int, int, int]:
    found = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", text.strip())
    if not found:
        raise ValueError(f"not a semantic version: {text!r}")
    return int(found.group(1)), int(found.group(2)), int(found.group(3))


def needed_bump(differences: dict[str, list[str]]) -> str:
    """major | minor | patch: the smallest version step the differences need."""
    for level in ("major", "minor"):
        if any(differences[c] for c in CATEGORIES if NEEDS[c] == level):
            return level
    return "patch"


def version_allows(recorded: str, current: str, bump: str) -> bool:
    old, new = parse_version(recorded), parse_version(current)
    if bump == "major":
        return new[0] > old[0]
    if bump == "minor":
        return new[:2] > old[:2]
    return new >= old


def report(differences: dict[str, list[str]]) -> str:
    lines = []
    for category in CATEGORIES:
        for item in differences[category]:
            lines.append(f"  [{category}, needs a {NEEDS[category]} version] {item}")
    return "\n".join(lines)


HOW = """How to go on:
  - breaking: put the old form back (keep the old name as an alias, give the new parameter a default, accept the old
    option with a DeprecationWarning: carlegid_sdk/compat.py). Only when the break is deliberate: raise the MAJOR
    version, say it under "Breaking" in integrations/python-client/CHANGELOG.md, then {command} --write;
  - additions / changes: raise the MINOR version, add its CHANGELOG section, then {command} --write;
  - notes: {command} --write (any version).
The version is carlegid_sdk/version.py (carlegid_client/__init__.py and carlegid-client-alias/pyproject.toml follow)."""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="carlegid-sdk's public API against its snapshot")
    parser.add_argument("--write", action="store_true", help="record the API as it is now (after the version bump)")
    args = parser.parse_args(argv)
    current = surface()
    if not SNAPSHOT.exists():
        recorded = None
    else:
        recorded = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    differences = diff(recorded, current) if recorded else {c: [] for c in CATEGORIES}
    if recorded and any(differences.values()):
        print(f"carlegid-sdk's public API differs from {SNAPSHOT.relative_to(ROOT)}:\n{report(differences)}")
    if not args.write:
        if recorded is None:
            print(f"no snapshot yet: {COMMAND} --write")
            return 1
        if any(differences.values()):
            print(HOW.format(command=COMMAND))
            return 1
        print("carlegid-sdk's public API matches the snapshot")
        return 0
    if recorded is not None:
        bump = needed_bump(differences)
        if not version_allows(recorded["sdk_version"], current["sdk_version"], bump):
            print(f"refused: these differences need a {bump} version after {recorded['sdk_version']}, and the SDK "
                  f"is {current['sdk_version']}.\n" + HOW.format(command=COMMAND))
            return 1
    SNAPSHOT.write_text(json.dumps(current, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"written {SNAPSHOT.relative_to(ROOT)} (carlegid-sdk {current['sdk_version']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
