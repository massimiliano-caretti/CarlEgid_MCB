"""
The structure ratchet of the code base (I205): the layout agreed in the restructure stays, and large files only shrink.

  - engine/ holds the 17 packages and nothing else (plus the package marker and the two entry-point shims);
  - every built-in domain agent is a folder engine/domains/<family>/<name>/ with agent.py (its code) and ONE
    `<agent name>.md` (its declaration + playbook, I172), listed once in BUILTIN_MODULES (or OPTIONAL_MODULES, the
    opt-in agents); a family folder holds only agent folders;
  - tests mirror the engine: tests/unit/<path> exists only where engine/<path> exists; test modules live in
    tests/{unit, integration, interface, clients, tooling}; helpers in tests/support; no backlog codes in names;
  - no file over the line limit (code 600, tests 800, JS 600) unless it is in tests/support/structure_allowlist.json
    with its current length: a listed file may not grow, and a file that dropped under the limit or disappeared must
    leave the list (the list only shrinks). `python tests/test_structure.py --shrink` lowers the recorded lengths
    and removes the entries that are done; nothing ever adds an entry automatically;
  - the import-direction contracts of .importlinter hold (AR-10, import-linter, D99): a static parse of the engine,
    no engine import; their ignored imports only shrink (IMPORT_IGNORES);
  - no loose files (I215): no tracked file directly under scripts/, every scripts/ folder a kind of SCRIPT_KINDS, the
    repository root only ROOT_FILES, and no tracked text file names a script's path from before the layout move
    (the history files HISTORY_FILES excepted).

Stdlib only (import-linter for the import contracts), no engine import but the stdlib-only foreign-folder rule
(engine/core/foreign_dirs.py): runs in about a second.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.core import foreign_dirs  # noqa: E402  (stdlib only: the foreign-folder rule, nothing else of the engine)

# TEST-PORT-1: a core test never skips (scripts/ci/verify.py fails the suite stage when one does)
pytestmark = pytest.mark.core

ENGINE = ROOT / "engine"
TESTS = ROOT / "tests"
ALLOWLIST = TESTS / "support" / "structure_allowlist.json"
IMPORT_CONTRACTS = ROOT / ".importlinter"
IMPORT_IGNORES = 4          # ignore_imports lines of .importlinter today: lower it when one goes, never raise it

TOP_LEVEL = {"app", "core", "sandbox", "storage", "security", "llm", "formats", "knowledge", "memory", "tools",
             "coding", "domains", "agents", "assistant", "integrations", "maintenance", "api"}
ENGINE_ROOT_FILES = {"__init__.py", "main.py", "launch.py"}
TEST_AREAS = {"unit", "integration", "interface", "clients", "tooling", "support", "fixtures"}
LIMITS = {"code": 600, "tests": 800, "js": 600}
SKIP_PARTS = {"__pycache__", "node_modules", "vendor", ".git", "fixtures", "dist", "out", "build"}
SKIP_FILES = {"highlight.min.js"}
SKIP_PREFIXES = ("scripts/dev/restructure/",)          # the one-off migration tooling of the restructure itself
# The root holds folders, and only the files a program or GitHub looks for there
ROOT_FILES = {".gitignore", ".importlinter", ".pytest.ini", ".ruff.toml",
              "README.md",
              "CLAUDE.md",                                          # the project's rules (the owner's)
              "CHANGELOG.md",                                       # read there by every installed copy's Updates page
              "LICENSE"}                                            # MIT for the project's own code
# What one operating system needs is in the folder of its name; what they share stays in scripts/
SYSTEM_FOLDERS = {"WINDOWS": {".cmd", ".ps1", ".in", ".md"}, "LINUX": {".sh", ".py", ".md"},
                  "MAC_OS": {".command", ".sh", ".in", ".md"}}
ROOT_FOLDERS = {*SYSTEM_FOLDERS, "engine", "interface", "integrations", "native", "scripts", "config", "requirements",
                "tests", "bench", "eval", "docs", ".githooks"}
SCRIPT_KINDS = {"bench", "eval", "evolve", "release", "install", "launch", "training", "i18n", "dev", "ci",
                "trials"}                                   # the owner's trials runner (2026-12-10)
# The scripts that sat loose under scripts/ (and in scripts/windows, scripts/macos) before the layout move (I215)
MOVED_SCRIPTS = (
    "agent_eval_metrics.py", "bench_external.py", "bench_gate.py", "bench_hygiene.py", "bench_identity.py",
    "browser_bench_sites.py", "check_ui.sh", "coding_bench_cli.py", "coding_bench_env.py", "coding_bench_grading.py",
    "coding_bench_results.py", "coding_bench_tasks.py", "coding_bench_turns.py", "comprehension_cases.py",
    "comprehension_grading.py", "comprehension_runner.py", "constrained_recovery_ab.py", "eval_grading.py",
    "eval_runners.py", "evolve_comprehension.py", "evolve_harness.py", "evolve_harness_search.py",
    "evolve_harness_stats.py", "evolve_harness_variants.py", "export_trajectories.py", "extract_i18n.py",
    "install_browser_extension.sh", "install_cli.sh", "install_desktop.sh", "install_engine.ps1", "install_engine.sh",
    "install_vscode_extension.sh", "long_context_probe.py", "ollama_tuning.sh", "open_carlegid.sh",
    "profile_runs.py", "release_gate.py", "release_gate.sh", "run_agent_eval.py",
    "run_browser_bench.py", "run_coding_bench.py", "run_comprehension_eval.py", "run_delegation_eval.py", "run_eval.py",
    "run_rag_bench.py", "smoke_live.py", "start_carlegid.sh", "stop_carlegid.sh",
    "train_lora.py", "waste_report.py", "windows/carlegid.ps1", "windows/install_shortcuts.ps1",
    "windows/open_carlegid.cmd", "windows/start_carlegid.cmd", "windows/stop_carlegid.cmd", "macos/CarlEgid.command")
# Files that keep what was true when they were written: the to-do lists, the dated reviews / audits / reports
HISTORY_FILES = re.compile(r"^(TODO\.md|docs/[^/]*_20\d\d-[^/]*\.md|docs/MIGRATION_REPORT_TOOL_MODEL\.md)$")
BACKLOG_CODE = re.compile(r"_(?!(?:i18n|l10n)(?:_|\.py$))(?:[iI]\d+[a-z]?|[A-Z]{1,3}\d+[a-z]?|[a-uw-z]\d{1,3}[a-z]?|wave\d+|block\d+"
                          r"|round\d+)(?=_|\.py$)")


def _kind(path: Path) -> str | None:
    relative = path.relative_to(ROOT)
    if set(relative.parts) & SKIP_PARTS or path.name in SKIP_FILES or str(relative).startswith(SKIP_PREFIXES):
        return None
    if path.suffix == ".py":
        return "tests" if relative.parts[0] == "tests" else "code"
    if path.suffix == ".js":
        return "js"
    return None


def measured() -> dict[str, int]:
    """Line counts of every file the limits apply to (engine, scripts, tests, interface, integrations); a foreign
    folder below them (engine/core/foreign_dirs.py: an extension's manifest or a repository of its own) is not
    CarlEgid's code and is never measured."""
    sizes = {}
    inside = foreign_dirs.checker(ROOT)
    for top in ("engine", "scripts", "tests", "interface", "integrations"):
        for path in (ROOT / top).rglob("*"):
            if path.is_file() and _kind(path) and not inside(path.relative_to(ROOT).parts):
                with path.open("rb") as handle:
                    sizes[str(path.relative_to(ROOT))] = sum(1 for _ in handle)
    return sizes


def over_limit(sizes: dict[str, int]) -> dict[str, int]:
    return {name: lines for name, lines in sizes.items() if lines > LIMITS[_kind(ROOT / name)]}


def load_allowlist() -> dict[str, int]:
    return json.loads(ALLOWLIST.read_text(encoding="utf-8"))["files"] if ALLOWLIST.exists() else {}


def write_allowlist(files: dict[str, int]) -> None:
    ALLOWLIST.write_text(json.dumps({
        "note": "Files over the line limit (code 600, tests 800, JS 600) with their length when listed. The list only "
                "shrinks: split a file, then run `python tests/test_structure.py --shrink`.",
        "files": dict(sorted(files.items()))}, indent=1) + "\n", encoding="utf-8")


# ----------------------------------------------------------------------------------------------------------------

def test_engine_has_only_the_agreed_packages():
    entries = {path.name for path in ENGINE.iterdir() if path.name != "__pycache__"}
    packages = {name for name in entries if (ENGINE / name).is_dir()}
    assert packages - TOP_LEVEL == set(), "a new top-level package of engine/: put it inside one of the 17"
    assert entries - packages - ENGINE_ROOT_FILES == set()
    assert all((ENGINE / name / "__init__.py").exists() for name in packages & TOP_LEVEL)


def _registry_modules(name: str) -> list[str]:
    """The module names of registry.py's BUILTIN_MODULES (a tuple) or OPTIONAL_MODULES (a dict: its keys)."""
    tree = ast.parse((ENGINE / "domains" / "framework" / "registry.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == name:
            elements = node.value.keys if isinstance(node.value, ast.Dict) else node.value.elts
            return [element.value for element in elements]
    raise AssertionError(f"{name} not found")


def _builtin_modules() -> list[str]:
    return _registry_modules("BUILTIN_MODULES")


def test_every_domain_agent_is_its_own_folder():
    modules = _builtin_modules()
    assert modules == sorted(modules), "keep BUILTIN_MODULES sorted"
    optional = _registry_modules("OPTIONAL_MODULES")     # the opt-in agents (off by default): the same layout
    assert optional == sorted(optional) and not set(optional) & set(modules), "OPTIONAL_MODULES: sorted, not built in"
    folders = []
    for module in modules + optional:
        parts = module.split(".")
        assert len(parts) == 5 and parts[:2] == ["engine", "domains"] and parts[-1] == "agent", module
        folder = ENGINE.joinpath(*parts[1:-1])
        assert (folder / "agent.py").exists(), folder
        files = sorted(folder.glob("*.md"))
        assert len(files) == 1, f"{folder}: one <agent name>.md (the declaration and the playbook), found {files}"
        head = files[0].read_text(encoding="utf-8").split("\n---", 1)[0]
        assert head.startswith("---\n") and f"\nname: {files[0].stem}\n" in head, f"{files[0]}: frontmatter name"
        assert f'with_name("{files[0].name}")' in (folder / "agent.py").read_text(encoding="utf-8"), \
            f"{folder}/agent.py does not load {files[0].name}"
        folders.append(folder)
    assert len(set(folders)) == len(folders)
    for family in (ENGINE / "domains").iterdir():
        if not family.is_dir() or family.name in ("framework", "__pycache__"):
            continue
        for entry in family.iterdir():
            if entry.name in ("__init__.py", "__pycache__"):
                continue
            assert entry.is_dir() and entry in folders, f"{entry}: a family folder holds only agent folders"


def test_tests_mirror_the_engine():
    for entry in TESTS.iterdir():
        if entry.name in ("__pycache__",):
            continue
        if entry.is_dir():
            assert entry.name in TEST_AREAS, f"{entry}: tests live in {sorted(TEST_AREAS)}"
        else:
            assert entry.name in ("__init__.py", "conftest.py", "test_structure.py"), \
                f"{entry}: test modules go to tests/unit/<engine path>/ or another test area"
    for folder in (TESTS / "unit").rglob("*"):
        if folder.is_dir() and folder.name != "__pycache__":
            mirror = ENGINE / folder.relative_to(TESTS / "unit")
            assert mirror.is_dir(), f"{folder} has no engine counterpart {mirror}"


def test_test_names_carry_no_backlog_codes():
    allowed = set(load_allowlist_names())
    found = [str(path.relative_to(ROOT)) for path in TESTS.rglob("test_*.py") if BACKLOG_CODE.search(path.name)]
    assert sorted(set(found) - allowed) == [], "backlog codes go to the docstring, not to the file name"


def load_allowlist_names() -> list[str]:
    return json.loads(ALLOWLIST.read_text(encoding="utf-8")).get("coded_names", []) if ALLOWLIST.exists() else []


def test_large_files_only_shrink():
    allowed = load_allowlist()
    sizes = measured()
    offenders = over_limit(sizes)
    new = sorted(name for name in offenders if name not in allowed)
    grown = sorted(f"{name}: {sizes[name]} > {allowed[name]}" for name in offenders
                   if name in allowed and sizes[name] > allowed[name])
    done = sorted(name for name in allowed if name not in offenders)
    assert new == [], f"over the line limit, split by responsibility: {new}"
    assert grown == [], f"listed files may not grow: {grown}"
    assert done == [], f"under the limit or gone: run `python tests/test_structure.py --shrink` ({done})"


def _ignored_imports(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.startswith("    engine.") and " -> " in line]


def _lint_imports(config: Path) -> bool:
    """True when every contract of `config` is kept (import-linter's use case: its CLI would reconfigure logging)."""
    try:
        from importlinter import configuration
        from importlinter.application import use_cases
    except ImportError:                       # import-linter is a development tool (D99), absent from a plain install
        pytest.skip("import-linter is not installed")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))         # the engine is found from the repository root
    configuration.configure()
    return use_cases.lint_imports(config_filename=str(config), cache_dir=None, no_logo=True)


def test_import_directions_hold():
    assert _lint_imports(IMPORT_CONTRACTS), "an import breaks a contract: run `lint-imports` from the root"
    ignored = len(_ignored_imports(IMPORT_CONTRACTS.read_text(encoding="utf-8")))
    assert ignored <= IMPORT_IGNORES, "a new ignored import: move the import down instead (the list only shrinks)"
    assert ignored == IMPORT_IGNORES, f"{ignored} ignored imports now: lower IMPORT_IGNORES to {ignored}"


def test_import_contracts_catch_an_upward_import(tmp_path):
    text = IMPORT_CONTRACTS.read_text(encoding="utf-8")
    edge = "    engine.sandbox.core.runner -> engine.security.permissions.impact\n"
    assert edge in text
    broken = tmp_path / ".importlinter"
    broken.write_text(text.replace(edge, ""), encoding="utf-8")
    assert not _lint_imports(broken)


# ----------------------------------------------------------------------------------------------------------------
# Repository layout (I215): no loose files; every script in a folder named for its kind

def _tracked() -> list[str]:
    try:
        done = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("not a git checkout")
    return foreign_dirs.outside_foreign(ROOT, [path for path in done.stdout.decode("utf-8").split("\0") if path])


def test_no_loose_file_under_scripts():
    loose = [path for path in _tracked() if path.startswith("scripts/") and path.count("/") == 1]
    assert loose == [], f"a script goes into the scripts/ folder of its kind ({sorted(SCRIPT_KINDS)}): {loose}"


def test_scripts_folders_are_kinds():
    folders = {path.split("/")[1] for path in _tracked() if path.startswith("scripts/") and path.count("/") > 1}
    assert folders - SCRIPT_KINDS == set(), "a new kind of script: add the folder to SCRIPT_KINDS with the owner's OK"


def test_repository_root_holds_only_the_allowlist():
    extra = sorted(path for path in _tracked() if "/" not in path and path not in ROOT_FILES)
    assert extra == [], f"the root holds only {sorted(ROOT_FILES)} (a new entry only with the owner's OK): {extra}"


def test_repository_root_holds_only_the_known_folders():
    extra = sorted({path.split("/")[0] for path in _tracked() if "/" in path} - ROOT_FOLDERS)
    assert extra == [], f"a new folder in the root only with the owner's OK: {extra}"


def test_each_system_folder_holds_that_systems_files():
    for folder, kinds in SYSTEM_FOLDERS.items():
        files = [path for path in _tracked() if path.startswith(folder + "/")]
        assert files, folder
        strange = [path for path in files if Path(path).suffix not in kinds]
        assert strange == [], f"{folder}/ holds only {sorted(kinds)} files: {strange}"


def test_no_file_names_an_old_script_path():
    """The paths of the scripts before the layout move are gone everywhere but in the history files."""
    stems = sorted({Path(name).stem for name in MOVED_SCRIPTS if "/" not in name}, key=len, reverse=True)
    names = "|".join(re.escape(name) for name in sorted(MOVED_SCRIPTS, key=len, reverse=True))
    old = re.compile(rf"(?<![\w.])scripts[/\\](?:{names.replace('/', r'[/\\]')})(?![\w])"
                     rf"|(?<![\w.])scripts\.(?:{'|'.join(stems)})\b|from scripts import (?:{'|'.join(stems)})\b")
    found = []
    for path in _tracked():
        if HISTORY_FILES.match(path) or not (ROOT / path).is_file():
            continue
        try:
            text = (ROOT / path).read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "scripts" in text:
            found += [f"{path}: {match.group(0)}" for match in old.finditer(text)]
    assert found == [], f"old script paths (write the new scripts/<kind>/ path): {found[:20]}"


if __name__ == "__main__":
    current = over_limit(measured())
    data = json.loads(ALLOWLIST.read_text(encoding="utf-8")) if ALLOWLIST.exists() else {"coded_names": []}
    if "--init" in sys.argv:                 # once, when the ratchet is introduced
        files = current
        coded = sorted(str(p.relative_to(ROOT)) for p in TESTS.rglob("test_*.py") if BACKLOG_CODE.search(p.name))
    elif "--shrink" in sys.argv:
        files = {name: min(lines, current[name]) for name, lines in load_allowlist().items() if name in current}
        coded = [name for name in data.get("coded_names", []) if (ROOT / name).exists()
                 and BACKLOG_CODE.search(Path(name).name)]
    else:
        sys.exit("usage: python tests/test_structure.py --shrink   (--init only when the ratchet is introduced)")
    write_allowlist(files)
    data = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    data["coded_names"] = coded
    ALLOWLIST.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    print(f"{ALLOWLIST.relative_to(ROOT)}: {len(files)} large files, {len(coded)} coded names")
