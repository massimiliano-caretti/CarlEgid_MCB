"""
Where every file under tests/ goes: the test tree mirrors the NEW engine layout.

  tests/unit/<engine path>/test_*.py   a test of engine code, in the folder of the engine package it tests most
  tests/interface/                     node-driven tests of the web interface (interface/)
  tests/clients/                       CLI, VS Code, JetBrains, browser extension, python client
  tests/tooling/                       benches, evals, release gate, maintenance scripts (scripts/; not named
                                       "scripts": a test folder must never shadow the scripts package)
  tests/integration/                   everything else that tests no single engine package
  tests/support/samples|fakes/         helper modules shared by many test files (sample builders, fake servers)
  tests/conftest.py, tests/fixtures/   stay

The folder of a test module is chosen from what it imports (every `engine.*` import, patch target and
`engine/...py` path it names, mapped to the new layout): the package named most often, infrastructure packages
(core, the tool framework, the services container, the domain framework, storage) counting less. A test whose
name starts with a domain agent's name goes to that agent's folder. Backlog codes leave the file name
(`test_naval_I166_engine.py` -> `test_naval_engine.py`); when two files would collide the code stays.
Deterministic: the same tree gives the same map.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

SUPPORT_SAMPLES = ("academic_samples audio_samples cad_samples finance_samples legislation_samples "
                   "signature_samples society_samples sysadmin_samples legaldocs_fixtures domain_agent_sample").split()
SUPPORT_FAKES = ("fake_lsp_server ha_fake_server steering_torch_checks").split()
SUPPORT_FILES = {"tests/domain_agent_sample_playbook.md": "tests/support/samples/domain_agent_sample_playbook.md"}

LIGHT = ("engine/core", "engine/tools/framework", "engine/app", "engine/domains/framework", "engine/storage")
CODE = re.compile(r"^(?!i18n$|l10n$)(?:[iI]\d+[a-z]?|[A-Z]{1,3}\d+[a-z]?|[a-uw-z]\d{1,3}[a-z]?|wave\d+|block\d+|round\d+)$")
DOTTED = re.compile(r"(?<![\w.])engine(?:\.[A-Za-z_]\w*)+")
SLASHED = re.compile(r"(?<![\w/.])engine(?:/[A-Za-z_]\w*)+\.py")

INTERFACE = re.compile(r"interface|(^|_)ui(_|$)|slash|intent_card|badge|web_commands|browser_markdown")
CLIENTS = re.compile(r"(^|_)(cli|clients|jetbrains|acp|ides|vscode|python_client)(_|$)")
SCRIPTS = re.compile(r"scripts|bench|(^|_)eval|release_gate|waste_report|comprehension|lora|evolve|trajector")


def strip_codes(stem: str) -> str:
    """test_naval_I166_engine -> test_naval_engine (backlog / review codes removed)."""
    parts = stem.split("_")
    kept = [parts[0]] + [part for part in parts[1:] if not CODE.match(part)]
    return "_".join(kept) if len(kept) > 1 else stem


def _module_dir(module: str, modules: dict[str, str]) -> str | None:
    """New directory of an old dotted engine module (or of the longest module prefix of an attribute path)."""
    parts = module.split(".")
    for end in range(len(parts), 1, -1):
        new = modules.get(".".join(parts[:end]))
        if new:
            return new
    return None


def _references(source: str) -> list[str]:
    refs: list[str] = []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return refs
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            refs += [alias.name for alias in node.names if alias.name.startswith("engine.")]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level and \
                (node.module == "engine" or node.module.startswith("engine.")):
            refs += [f"{node.module}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            refs += DOTTED.findall(node.value)
            refs += [match[:-3].replace("/", ".") for match in SLASHED.findall(node.value)]
    return refs


def resolve(root: Path, files: list[str], engine_map: dict[str, str | None],
            domain_dirs: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """old -> new for every file under tests/ (identity for the ones that stay), plus the unmapped ones."""
    # old dotted module -> new DIRECTORY of that module (packages map to their own directory)
    modules: dict[str, str] = {}
    for old, new in engine_map.items():
        if not new or not old.endswith(".py"):
            continue
        dotted = old[:-3].replace("/", ".")
        new_dir = new.rsplit("/", 1)[0]
        if dotted.endswith(".__init__"):
            modules[dotted[: -len(".__init__")]] = new_dir
        else:
            modules[dotted] = new_dir
    mapping: dict[str, str] = {}
    taken: dict[str, str] = {}
    pending: list[tuple[str, str, str]] = []
    for path in sorted(files):
        if not path.startswith("tests/"):
            continue
        name = path[len("tests/"):]
        stem = Path(name).stem
        if "/" in name or name in ("conftest.py", "__init__.py", "test_structure.py"):
            mapping[path] = path                              # fixtures/ and already-placed files stay
            continue
        if path in SUPPORT_FILES:
            mapping[path] = SUPPORT_FILES[path]
            continue
        if stem in SUPPORT_SAMPLES:
            mapping[path] = f"tests/support/samples/{name}"
            continue
        if stem in SUPPORT_FAKES:
            mapping[path] = f"tests/support/fakes/{name}"
            continue
        if not (stem.startswith("test_") and name.endswith(".py")):
            # any other helper module at the root (added after the rehearsal) is support code too
            mapping[path] = f"tests/support/{name}" if name.endswith(".py") else path
            continue
        folder = _folder(stem, (root / path).read_text(encoding="utf-8", errors="replace"), modules, domain_dirs)
        pending.append((path, folder, strip_codes(stem)))
    # collisions: the second file with the same clean name in a folder keeps its full name
    for path, folder, clean in pending:
        target = f"{folder}/{clean}.py"
        if target in taken:
            target = f"{folder}/{Path(path).name}"
        taken[target] = path
        mapping[path] = target
    unmapped = [path for path in files if path.startswith("tests/") and path not in mapping]
    return mapping, unmapped


def _folder(stem: str, source: str, modules: dict[str, str], domain_dirs: dict[str, str]) -> str:
    words = stem.split("_")[1:]
    hint = domain_dirs.get(words[0]) if words else None
    score: Counter[str] = Counter()
    order: dict[str, int] = {}
    for ref in _references(source):
        new_dir = _module_dir(ref, modules)
        if not new_dir:
            continue
        weight = 0.3 if new_dir.startswith(LIGHT) else 1.0
        score[new_dir] += weight
        order.setdefault(new_dir, len(order))
    if hint and (hint in score or not score):
        return "tests/unit/" + hint[len("engine/"):]
    if score:
        best = max(score, key=lambda key: (score[key], -order[key]))
        return "tests/unit/" + best[len("engine/"):] if best != "engine" else "tests/integration"
    clean = "_".join(words)
    if CLIENTS.search(clean):
        return "tests/clients"
    if INTERFACE.search(clean):
        return "tests/interface"
    if SCRIPTS.search(clean):
        return "tests/tooling"
    return "tests/integration"
