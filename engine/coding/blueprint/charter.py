"""
The project's charter: its principles, each a rule that a program checks wherever it can.

    rules:
      - id: no-raw-http            kind: no_import      module: requests     where: "src/**"
      - id: no-build-output        kind: no_path        where: "dist/**"
      - id: small-files            kind: line_cap       limit: 600           where: "**/*.py"
      - id: every-need-proved      kind: proof_per_need
      - id: lint-clean             kind: command        run: "ruff check ."  timeout_s: 120
      - id: plain-names            kind: prose          says: "names say what a thing is, never how it is built"

Every rule may carry `says` (why it exists, told to whoever works on the project). A prose rule is never "checked":
it is listed for the work's prompt. A command rule runs only when asked (run_commands): it may be slow, the other
rules read the files once and stay within milliseconds on a mid-size project.
"""

from __future__ import annotations

import ast
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from engine.coding.blueprint import listing, store
from engine.coding.blueprint.finding import Finding

KINDS = ("no_import", "no_path", "line_cap", "proof_per_need", "command", "prose")
COMMAND_TIMEOUT_S = 300


@dataclass
class Rule:
    id: str
    kind: str
    says: str = ""
    options: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, **({"says": self.says} if self.says else {}), **self.options}


@dataclass
class Charter:
    rules: list[Rule] = field(default_factory=list)

    def of(self, kind: str) -> list[Rule]:
        return [rule for rule in self.rules if rule.kind == kind]

    def prose(self) -> list[str]:
        """Every rule's reason, for the work's prompt: the checkable ones too (the reason is what guides)."""
        return [f"{rule.id}: {rule.says}" for rule in self.rules if rule.says]


def parse(data: object) -> tuple[Charter, list[Finding]]:
    problems: list[Finding] = []
    rules = []
    items = (data or {}).get("rules") if isinstance(data, dict) else None
    for position, item in enumerate(items or []):
        if not isinstance(item, dict) or item.get("kind") not in KINDS:
            problems.append(Finding("high", "charter.unknown_rule", f"rule {position + 1}",
                                    f"not a rule of a known kind ({', '.join(KINDS)})"))
            continue
        options = {key: value for key, value in item.items() if key not in ("id", "kind", "says")}
        rules.append(Rule(str(item.get("id") or f"rule-{position + 1}"), item["kind"], str(item.get("says") or ""),
                          options))
    return Charter(rules), problems


def load(project: Path | str) -> tuple[Charter, list[Finding]]:
    path = store.charter_path(project)
    if not path.is_file():
        return Charter(), []
    try:
        return parse(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        return Charter(), [Finding("high", "charter.unreadable", store.CHARTER_FILE, str(exc))]


def _imports(text: str) -> set[str]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
    return found


def _read(root: Path, relative: str) -> str:
    try:
        return (root / relative).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def check(project: Path | str, charter: Charter, files: list[str] | None = None,
          run_commands: bool = False) -> list[Finding]:
    """The findings of the executable rules (proof_per_need is applied by the audit, which knows the proofs)."""
    root = Path(project)
    files = listing.source_files(root) if files is None else files
    found: list[Finding] = []
    texts: dict[str, str] = {}

    def text(relative: str) -> str:
        if relative not in texts:
            texts[relative] = _read(root, relative)
        return texts[relative]

    for rule in charter.of("no_import"):
        module, where = str(rule.options.get("module") or ""), str(rule.options.get("where") or "")
        if not module:
            continue
        for relative in files:
            if relative.endswith(".py") and listing.matches(relative, where) and module in text(relative):
                hits = {name for name in _imports(text(relative)) if name == module or name.startswith(module + ".")}
                if hits:
                    found.append(Finding("high", "charter.no_import", relative,
                                         f"{rule.id}: imports {', '.join(sorted(hits))}"))
    for rule in charter.of("no_path"):
        where = str(rule.options.get("where") or "")
        for relative in files:
            if where and listing.matches(relative, where):
                found.append(Finding("high", "charter.no_path", relative, f"{rule.id}: this path is not allowed"))
    for rule in charter.of("line_cap"):
        limit, where = int(rule.options.get("limit") or 0), str(rule.options.get("where") or "")
        if limit <= 0:
            continue
        for relative in files:
            if listing.matches(relative, where):
                lines = text(relative).count("\n")
                if lines > limit:
                    found.append(Finding("medium", "charter.line_cap", relative,
                                         f"{rule.id}: {lines} lines, the cap is {limit}"))
    if run_commands:
        for rule in charter.of("command"):
            found += _command(root, rule)
    return found


def _command(root: Path, rule: Rule) -> list[Finding]:
    run = rule.options.get("run")
    argv = shlex.split(run) if isinstance(run, str) else [str(item) for item in run or []]
    if not argv:
        return [Finding("high", "charter.command", rule.id, "a command rule without its command")]
    timeout = float(rule.options.get("timeout_s") or COMMAND_TIMEOUT_S)
    try:
        done = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=timeout)   # noqa: S603
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [Finding("high", "charter.command", rule.id, f"{' '.join(argv)}: {exc}")]
    if done.returncode == 0:
        return []
    tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
    return [Finding("high", "charter.command", rule.id,
                    f"{' '.join(argv)} exited {done.returncode}" + (f": {' | '.join(tail)}" if tail else ""))]


__all__ = ["Charter", "KINDS", "Rule", "check", "load", "parse"]
