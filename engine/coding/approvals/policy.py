"""
The change-approval policy of a repository: .carlegid/approvals.yml, parsed and validated (pure: text in, policy out).

    version: 1
    enabled: true                  # this repository opts in (the setting integrations.forge_watch.auto_merge too)
    branches: [main]               # the base branches a merge by policy may go into (required)
    method: squash                 # squash | merge | rebase (default: integrations.forge.merge_method)
    max_lines: 200                 # added + removed lines of the whole change (default 200, at most 2000)
    max_files: 20                  # changed files (default 20, at most 200)
    protected: ["infra/**"]        # more paths never merged by the policy (beside the fixed ones)
    rules:                         # the first rule that matches decides
      - name: docs
        paths: ["docs/**", "*.md"] # every changed file must match one of them (a rename: both its names)
        kinds: [md, txt]           # optional: the files' extensions
        max_lines: 100             # optional: at most the top-level limit
        max_files: 10              # optional
        checks: [tests]            # optional: checks that must be among the passing ones
        review: clean              # clean (default: no finding left) | low (only low findings, none upheld)

Every key is known: an unknown one (a typo such as `path:`) is an ERROR, never ignored, and a policy with errors
is not used (the evaluator answers "ask" with the errors). The file is read with yaml.safe_load only.
Globs: `*` within a folder, `**` across folders, `?` one character; a glob without a slash matches the file name at
any depth (`*.md`), one ending in `/` a whole folder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

POLICY_FILE = ".carlegid/approvals.yml"
MAX_POLICY_BYTES = 64 * 1024
VERSION = 1
METHODS = ("squash", "merge", "rebase")
REVIEW_MODES = ("clean", "low")
DEFAULT_MAX_LINES, MAX_LINES_CAP = 200, 2000
DEFAULT_MAX_FILES, MAX_FILES_CAP = 20, 200
MAX_RULES = 50
# Never merged by a policy, whatever it says: CarlEgid's own policy folder, the security code, the CI and the
# repository's machinery (hooks, owners, submodules, attributes that can run filters). Files whose names may hold
# secrets are refused as well (runner.py marks them with the file tools' SENSITIVE_NAME_PATTERN)
HARD_PROTECTED = (".carlegid/**", "engine/security/**", ".github/**", ".gitlab/**", ".gitlab-ci.yml", ".githooks/**",
                  ".husky/**", "CODEOWNERS", ".gitmodules", ".gitattributes")
TOP_KEYS = {"version", "enabled", "branches", "method", "max_lines", "max_files", "protected", "rules"}
RULE_KEYS = {"name", "paths", "kinds", "max_lines", "max_files", "checks", "review"}


@dataclass(frozen=True)
class Rule:
    name: str
    paths: tuple[str, ...]
    kinds: tuple[str, ...] = ()
    max_lines: int | None = None
    max_files: int | None = None
    checks: tuple[str, ...] = ()
    review: str = "clean"


@dataclass(frozen=True)
class Policy:
    enabled: bool
    branches: tuple[str, ...]
    rules: tuple[Rule, ...]
    method: str = ""
    max_lines: int = DEFAULT_MAX_LINES
    max_files: int = DEFAULT_MAX_FILES
    protected: tuple[str, ...] = ()


@dataclass
class Parsed:
    """A policy (None when it cannot be used) and the errors to show the owner."""
    policy: Policy | None
    errors: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Globs
# --------------------------------------------------------------------------- #

@lru_cache(maxsize=512)
def _glob_regex(glob: str) -> re.Pattern:
    glob = glob.strip().lstrip("/")
    if glob.startswith("./"):
        glob = glob[2:]
    if glob.endswith("/"):
        glob += "**"
    if "/" not in glob:
        glob = "**/" + glob
    out, index = [], 0
    while index < len(glob):
        if glob.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            out.append(".*")
            index += 2
        elif glob[index] == "*":
            out.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(out) + r"\Z")


def matches(path: str, glob: str) -> bool:
    """`path` (relative, with /) matches `glob` (see the module docstring)."""
    return bool(_glob_regex(glob).match(path.lstrip("/")))


def first_match(path: str, globs) -> str:
    """The first glob of `globs` that `path` matches ("" = none)."""
    return next((glob for glob in globs if matches(path, glob)), "")


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def _strings(value: Any, where: str, errors: list[str], required: bool = False) -> tuple[str, ...]:
    if value is None and not required:
        return ()
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item.strip() for item in value):
        errors.append(f"{where}: a list of non-empty texts is expected")
        return ()
    return tuple(item.strip() for item in value)


def _limit(value: Any, where: str, cap: int, errors: list[str]) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= cap:
        errors.append(f"{where}: a whole number from 1 to {cap} is expected")
        return None
    return value


def _unknown(data: dict, known: set[str], where: str, errors: list[str]) -> None:
    for key in data:
        if key not in known:
            errors.append(f"{where}: unknown key '{key}' (known: {', '.join(sorted(known))})")


def _rule(raw: Any, index: int, top_lines: int, top_files: int, errors: list[str]) -> Rule | None:
    where = f"rules[{index}]"
    if not isinstance(raw, dict):
        errors.append(f"{where}: a mapping is expected")
        return None
    before = len(errors)
    _unknown(raw, RULE_KEYS, where, errors)
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append(f"{where}: 'name' is required")
        name = f"#{index + 1}"
    where = f"rule '{name}'"
    paths = _strings(raw.get("paths"), f"{where} paths", errors, required=True)
    kinds = tuple(kind.lower().lstrip(".") for kind in _strings(raw.get("kinds"), f"{where} kinds", errors))
    max_lines = _limit(raw.get("max_lines"), f"{where} max_lines", top_lines, errors)
    max_files = _limit(raw.get("max_files"), f"{where} max_files", top_files, errors)
    checks = _strings(raw.get("checks"), f"{where} checks", errors)
    review = raw.get("review", "clean")
    if review not in REVIEW_MODES:
        errors.append(f"{where} review: one of {', '.join(REVIEW_MODES)} is expected")
    if len(errors) > before:
        return None
    return Rule(name.strip(), paths, kinds, max_lines, max_files, checks, str(review))


def parse(text: str | None) -> Parsed:
    """The policy of the file's text (None = no file). Any error makes the policy unusable (policy None)."""
    import yaml

    if text is None:
        return Parsed(None, [f"no {POLICY_FILE} on the base branch"])
    if len(text.encode("utf-8", errors="replace")) > MAX_POLICY_BYTES:
        return Parsed(None, [f"{POLICY_FILE} is larger than {MAX_POLICY_BYTES // 1024} KB"])
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return Parsed(None, [f"{POLICY_FILE} is not valid YAML: {' '.join(str(exc).split())[:300]}"])
    if not isinstance(data, dict):
        return Parsed(None, [f"{POLICY_FILE}: a mapping is expected at the top"])
    errors: list[str] = []
    _unknown(data, TOP_KEYS, "policy", errors)
    if data.get("version") != VERSION:
        errors.append(f"version: {VERSION} is expected")
    enabled = data.get("enabled", False)
    if not isinstance(enabled, bool):
        errors.append("enabled: true or false is expected")
    branches = _strings(data.get("branches"), "branches", errors, required=True)
    method = data.get("method", "")
    if method not in ("", *METHODS):
        errors.append(f"method: one of {', '.join(METHODS)} is expected")
    max_lines = _limit(data.get("max_lines"), "max_lines", MAX_LINES_CAP, errors) or DEFAULT_MAX_LINES
    max_files = _limit(data.get("max_files"), "max_files", MAX_FILES_CAP, errors) or DEFAULT_MAX_FILES
    protected = _strings(data.get("protected"), "protected", errors)
    raw_rules = data.get("rules")
    rules: list[Rule] = []
    if not isinstance(raw_rules, list) or not raw_rules:
        errors.append("rules: a non-empty list is expected")
    elif len(raw_rules) > MAX_RULES:
        errors.append(f"rules: at most {MAX_RULES}")
    else:
        for index, raw in enumerate(raw_rules):
            rule = _rule(raw, index, max_lines, max_files, errors)
            if rule is not None:
                rules.append(rule)
        names = [rule.name for rule in rules]
        for name in sorted({name for name in names if names.count(name) > 1}):
            errors.append(f"rule '{name}' is named twice")
    if errors:
        return Parsed(None, errors)
    return Parsed(Policy(bool(enabled), branches, tuple(rules), str(method), max_lines, max_files, protected))
