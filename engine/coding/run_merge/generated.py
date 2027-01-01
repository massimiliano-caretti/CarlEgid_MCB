"""
Generated files: a conflict in a file a program writes (a lockfile, a catalogue, an ignore list) is resolved by a data
rule, never by a model and never by taking one side.

The rules are data: the project's own, declared in the front matter of CarlEgid.md, come first; then BUILT_IN.

    ---
    merge:
      union:                       # JSON objects or line lists: the keys / lines both sides added are all kept
        - locales/*.json
      regenerate:                  # a file rebuilt by a command after the merge (asked like any command)
        package-lock.json: npm install --package-lock-only
    ---

  json_union    both sides parsed as JSON objects; every key added or changed by one side only is kept, nested
                objects merged the same way; a key both sides changed differently stays a conflict
  line_union    the lines either side added are kept and the lines either side removed are dropped, in order
  regenerate    the file is rebuilt by the project's declared command after the run's other files are written
                (BUILT_IN only names the lockfiles: without a declared command the run is left for the user)
"""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

JSON_UNION, LINE_UNION, REGENERATE = "json_union", "line_union", "regenerate"
MAX_RULES = 50

# (glob on the path relative to the project, rule): the first match wins; the project's declared rules come first
BUILT_IN: tuple[tuple[str, str], ...] = (
    ("package-lock.json", REGENERATE), ("npm-shrinkwrap.json", REGENERATE), ("yarn.lock", REGENERATE),
    ("pnpm-lock.yaml", REGENERATE), ("poetry.lock", REGENERATE), ("uv.lock", REGENERATE), ("Pipfile.lock", REGENERATE),
    ("Cargo.lock", REGENERATE), ("composer.lock", REGENERATE), ("Gemfile.lock", REGENERATE),
    ("go.sum", LINE_UNION), (".gitignore", LINE_UNION), (".dockerignore", LINE_UNION),
    ("*.json", JSON_UNION),
)


class UnionConflict(ValueError):
    """Both sides changed the same key / value differently: the data rule cannot decide."""


@dataclass(frozen=True)
class Rule:
    how: str                          # JSON_UNION | LINE_UNION | REGENERATE
    command: str = ""                 # REGENERATE: the project's declared command ("" = none declared)
    declared: bool = False            # the project's own rule (CarlEgid.md), not a built-in one


@dataclass(frozen=True)
class MergeRules:
    union: tuple[str, ...] = ()
    regenerate: tuple[tuple[str, str], ...] = ()       # (glob, command)

    def rule_for(self, relative: str) -> Rule | None:
        """The rule of a project file (None: an ordinary file, its conflicts are code / text conflicts)."""
        for pattern, command in self.regenerate:
            if _matches(relative, pattern):
                return Rule(REGENERATE, command, True)
        for pattern in self.union:
            if _matches(relative, pattern):
                return Rule(JSON_UNION if relative.endswith(".json") else LINE_UNION, "", True)
        for pattern, how in BUILT_IN:
            if _matches(relative, pattern):
                return Rule(how)
        return None


def _matches(relative: str, pattern: str) -> bool:
    path = PurePosixPath(relative)
    return path.match(pattern) or fnmatch.fnmatch(relative, pattern)


# --------------------------------------------------------------------------- #
# The project's declaration (CarlEgid.md front matter)
# --------------------------------------------------------------------------- #

def parse_rules(text: str) -> MergeRules:
    """The `merge:` section of CarlEgid.md's front matter (nothing declared = only the built-in rules)."""
    from engine.coding.workspace.project_hooks import _front_matter

    section = _front_matter(text or "").get("merge")
    if not isinstance(section, dict):
        return MergeRules()
    union = section.get("union") or []
    union = [union] if isinstance(union, str) else union
    regenerate = section.get("regenerate") or {}
    pairs = [(str(glob).strip(), " ".join(str(command or "").split()))
             for glob, command in (regenerate.items() if isinstance(regenerate, dict) else [])]
    return MergeRules(tuple(str(glob).strip() for glob in union if str(glob).strip())[:MAX_RULES],
                      tuple((glob, command) for glob, command in pairs if glob and command)[:MAX_RULES])


def load_rules(root: Path) -> MergeRules:
    from engine.coding.workspace.project_hooks import HOOKS_FILE

    notes = Path(root) / HOOKS_FILE
    try:
        return parse_rules(notes.read_text(encoding="utf-8", errors="replace")[:20000]) if notes.is_file() else MergeRules()
    except OSError:
        return MergeRules()


# --------------------------------------------------------------------------- #
# Unions
# --------------------------------------------------------------------------- #

_MISSING = object()


def _merge_values(base, ours, theirs, where: str):
    if ours == theirs:
        return ours
    if ours == base:
        return theirs
    if theirs == base:
        return ours
    if isinstance(ours, dict) and isinstance(theirs, dict) and (base is _MISSING or isinstance(base, dict)):
        return _merge_objects({} if base is _MISSING else base, ours, theirs, where)
    raise UnionConflict(f"{where or 'the document'}: both sides changed it differently")


def _merge_objects(base: dict, ours: dict, theirs: dict, where: str) -> dict:
    merged: dict = {}
    for key in [*ours, *(key for key in theirs if key not in ours)]:
        here = f"{where}.{key}" if where else str(key)
        mine, other, origin = ours.get(key, _MISSING), theirs.get(key, _MISSING), base.get(key, _MISSING)
        if mine is _MISSING or other is _MISSING:                 # added by one side, or removed by the other
            present = other if mine is _MISSING else mine
            if origin is _MISSING:
                merged[key] = present
            elif present != origin:
                raise UnionConflict(f"{here}: removed by one side, changed by the other")
            continue                                              # removed by one side, untouched by the other
        merged[key] = _merge_values(origin, mine, other, here)
    return merged


def _indent(text: str) -> int | None:
    match = re.search(r"\n([ \t]+)\S", text)
    return len(match.group(1).expandtabs(4)) if match else None


def json_union(base: str | None, ours: str, theirs: str) -> str:
    """The union of two JSON objects changed from `base` (module docstring); UnionConflict when it cannot decide."""
    try:
        parsed = [json.loads(text) if text and text.strip() else {} for text in (base or "", ours, theirs)]
    except ValueError as exc:
        raise UnionConflict(f"not valid JSON: {exc}") from exc
    if not all(isinstance(value, dict) for value in parsed):
        raise UnionConflict("not a JSON object")
    merged = _merge_objects(*parsed, "")
    text = json.dumps(merged, ensure_ascii=False, indent=_indent(ours) or _indent(theirs) or 2)
    return text + "\n" if ours.endswith("\n") else text


def line_union(base: str | None, ours: str, theirs: str) -> str:
    """Our lines minus those the run removed, then the run's new lines (order kept)."""
    origin = set((base or "").splitlines())
    mine, other = ours.splitlines(), theirs.splitlines()
    removed = {line for line in origin if line not in other}
    kept = [line for line in mine if line not in removed]
    seen = set(kept)
    added = [line for line in other if line not in origin and line not in seen]
    lines = kept + added
    return "\n".join(lines) + ("\n" if lines and (ours.endswith("\n") or theirs.endswith("\n")) else "")


def union(how: str, base: str | None, ours: str, theirs: str) -> str:
    return json_union(base, ours, theirs) if how == JSON_UNION else line_union(base, ours, theirs)
