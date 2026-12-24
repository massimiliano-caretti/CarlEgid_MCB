"""
engine/core/foreign_dirs.py and every walker wired to it: a NESTED folder holding an extension's manifest
(extension.json) or a repository of its own (.git, a folder or a file) is never walked, listed, searched, measured,
collected or tracked as part of the tree it sits in. The rule is the marker, never a folder name; the walk's root is
never foreign to its own walk.

Each walker runs on one temporary tree with an extension folder (manifest), a nested clone (.git folder) and a
submodule-like folder (.git file) beside the tree's own code; for the os.walk walkers a spy on os.walk proves the
foreign folders are never even entered.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import foreign_dirs
from engine.core.foreign_dirs import checker, foreign, inside_foreign, outside_foreign, prune

ROOT = Path(__file__).resolve().parents[3]
FOREIGN = ("AnyExtension", "nested_clone", "linked")
OWN_FILES = ("src/app.py", "src/util.js", "src/app_test.go", "tests/test_app.py", "README.md", "package.json")
FOREIGN_FILES = ("AnyExtension/extension.json", "AnyExtension/000_ENGINE/engine/main.py",
                 "AnyExtension/Some_Entry/notes.py", "AnyExtension/js/kit.test.js", "nested_clone/lib.py",
                 "nested_clone/test_lib.py", "linked/mod.py", "linked/mod.test.js")


@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    """app/ with its own code, an extension (manifest), a nested clone (its own .git folder) and a submodule-like
    folder (a .git file); app/.git is the tree's own repository."""
    root = tmp_path / "app"
    for relative in OWN_FILES + FOREIGN_FILES:
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text("import os\nx = 1  # uses util and helper\n", encoding="utf-8")
    (root / "package.json").write_text('{"name": "app"}\n', encoding="utf-8")
    (root / "nested_clone" / ".git").mkdir()
    (root / "linked" / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    (root / ".git").mkdir()
    return root


def _foreign_part(text: str) -> bool:
    return any(part in FOREIGN for part in Path(str(text)).parts)


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def test_markers_make_a_folder_foreign_and_the_root_never(tree):
    assert all(foreign(tree / name) for name in FOREIGN)
    assert not foreign(tree / "src") and not foreign(tree / "tests")
    assert foreign_dirs.MARKERS == ("extension.json", ".git")
    walked = [Path(current).relative_to(tree).as_posix() for current, _dirs, _files in foreign_dirs.walk(tree)]
    assert "." in walked and not any(_foreign_part(folder) for folder in walked)   # the root's own .git: its own


def test_prune_and_paths(tree):
    assert sorted(prune(tree, ["src", "AnyExtension", "nested_clone", "linked", "tests"])) == ["src", "tests"]
    paths = ["src/app.py", "AnyExtension/extension.json", "AnyExtension/000_ENGINE/engine/main.py",
             "nested_clone/lib.py", "linked/mod.py", "top.py", "nested_clone/", "AnyExtension"]
    # git's "folder/" entry of an untracked repository is left out; a bare folder name is the entry itself
    assert outside_foreign(tree, paths) == ["src/app.py", "top.py", "AnyExtension"]
    assert inside_foreign(tree, tree / "linked" / "mod.py") and not inside_foreign(tree, tree / "src" / "app.py")
    assert not inside_foreign(tree, "/elsewhere/file.py")
    inside = checker(tree)
    assert inside(("nested_clone", "x", "y.py")) and not inside(("src", "app.py"))


def test_no_name_is_listed_in_the_rule():
    source = (ROOT / "engine" / "core" / "foreign_dirs.py").read_text(encoding="utf-8")
    assert "Synthetic" not in source and "Human" not in source


# --------------------------------------------------------------------------- #
# The os.walk walkers: a spy proves the foreign folders are never entered
# --------------------------------------------------------------------------- #

def _knowledge_candidates(root: Path):
    from engine.knowledge.index_build import IndexingMixin

    fake = SimpleNamespace(_indexes_images=lambda: False, _skipped_directory=lambda folder: False,
                           _file_verdict=lambda path, folder, images: "")
    return [str(path) for path in IndexingMixin._candidate_files(fake, root).files]


def _module(name: str):
    import importlib

    return importlib.import_module(name)


WALKERS = {
    "repo index (walk)": lambda r: _module("engine.coding.repo_index.walker")._walk_files(r, 1000),
    "lsp languages": lambda r: _module("engine.coding.lsp.servers").detect_languages(r),
    "lsp mentions": lambda r: _module("engine.coding.lsp.mentions").files_mentioning(r, r / "src" / "app.py", "util"),
    "api cards imports": lambda r: _module("engine.coding.assist.api_cards").project_python_imports(r),
    "usage examples": lambda r: _module("engine.coding.assist.usage_examples")._example_files(r, time.monotonic() + 30),
    "security scan walk": lambda r: _module("engine.coding.strategies.repo_security_scan")._walked(r, set()),
    "node test files": lambda r: _module("engine.coding.strategies.test_runner").node_test_files(r),
    "toolchain files": lambda r: _module("engine.coding.language_packs.toolchains").project_files(r, (".py", ".js"), 1000),
    "python pack files": lambda r: _module("engine.coding.python_pack.analysis").python_files(r),
    "harness snapshot": lambda r: _module("engine.coding.harnesses.runner")._snapshot(r),
    "failing test import": lambda r: _module("engine.coding.analysis.failing_test_reproduced")._imported(
        "nothing_imports_this", r, r / "tests" / "test_app.py"),
    "code map": lambda r: _module("engine.coding.analysis.code_map").source_files(r),
    "acceptance": lambda r: _module("engine.coding.verification.acceptance")._test_beside_module(r),
    "request checks": lambda r: _module("engine.coding.verification.request_checks").project_files(r),
    "js test detection": lambda r: _module("engine.coding.verification.frameworks.detection").js_test_files(r, 1000),
    "adapter scan": lambda r: _module("engine.coding.verification.adapters.common").scan_files(r, lambda p: True),
    "knowledge sources": lambda r: _module("engine.coding.knowledge.base").walk_sources(r),
    "project vocabulary": lambda r: _module("engine.coding.turn.conversation_detection").project_vocabulary(r),
    "folder layout": lambda r: _module("engine.coding.workspace.folder_layout").duplicate_note(r),
    "worktree copy": lambda r: _module("engine.coding.workspace.worktrees").walk_project(r),
    "scratch probes": lambda r: list(_module("engine.coding.workspace.scratch")._walk(r)),
    "project profile": lambda r: _module("engine.coding.workspace.project").project_profile(r),
    "command snapshot": lambda r: _module("engine.coding.workspace.command_snapshot")._scan(r),
    "instruction files": lambda r: _module("engine.coding.knowledge.instruction_lint").instruction_files(r),
    "large project": lambda r: _module("engine.agents.tool_choice.tool_selector.coding_base").is_large_project(r),
    "expert outline": lambda r: _module("engine.agents.strategy.expert_call.payload").project_outline(r, 1000),
    "claimed files": lambda r: _module("engine.agents.loop.claimed_files")._names_under(r),
    "intent scan": lambda r: _module("engine.agents.intent.resolve").scan_files(r),
    "reviewer tests": lambda r: _module("engine.agents.review.reviewer").project_test_files(r, 1000),
    "document index": _knowledge_candidates,
}


@pytest.mark.parametrize("name", sorted(WALKERS))
def test_each_os_walk_walker_never_enters_a_foreign_folder(name, tree, monkeypatch):
    entered: list[str] = []
    real_walk = os.walk

    def spy(top, *args, **kwargs):
        for current, dirs, files in real_walk(top, *args, **kwargs):
            entered.append(os.path.relpath(current, tree))
            yield current, dirs, files

    monkeypatch.setattr(os, "walk", spy)
    result = WALKERS[name](tree)
    assert entered and entered[0] == ".", f"{name}: the walk did not start at the root"
    assert not any(_foreign_part(folder) for folder in entered), f"{name} entered {entered}"
    shown = repr(result)
    assert not any(f"{part}{os.sep}" in shown or f"{part}/" in shown for part in FOREIGN), f"{name}: {shown[:300]}"


def test_every_os_walk_of_a_wired_module_goes_through_the_rule():
    """No direct os.walk is left in the modules wired here (a new one must use foreign_dirs.walk too)."""
    import re

    wired = {path for path in (ROOT / "engine").rglob("*.py") if "foreign_dirs.walk(" in path.read_text(encoding="utf-8")}
    assert len(wired) >= 30
    left = [str(p.relative_to(ROOT)) for p in wired if re.search(r"(?<![\w.])os\.walk\(", p.read_text(encoding="utf-8"))]
    assert left == []


# --------------------------------------------------------------------------- #
# The other walkers: git lists, ripgrep, glob, rglob, scandir, the checks of the repository
# --------------------------------------------------------------------------- #

def test_the_repo_index_skips_foreign_folders_in_a_work_tree_too(tree):
    from engine.coding.repo_index.walker import list_source_files

    files, truncated = list_source_files(tree, 100)          # a bare .git folder: the walk
    assert not truncated and files and not any(_foreign_part(path) for path in files)
    subprocess.run(["rm", "-rf", str(tree / ".git")], check=True)
    subprocess.run(["git", "init", "-q"], cwd=tree, check=True)
    files, _ = list_source_files(tree, 100)                  # a work tree: git's list, filtered the same way
    assert "src/app.py" in files and not any(_foreign_part(path) for path in files)


def test_the_git_lists_of_the_coding_tools_go_through_the_rule():
    """Untracked / ignored / tracked lists of the coding tools (reviews, worktree copies, proofs, snapshots)."""
    modules = ["engine/coding/strategies/review_on_demand.py", "engine/coding/strategies/review_targets.py",
               "engine/coding/workspace/worktrees.py", "engine/coding/harnesses/runner.py",
               "engine/coding/analysis/localization/fix_records.py", "engine/coding/verification/proof.py",
               "engine/agents/projects/base.py", "engine/coding/strategies/repo_security_scan.py",
               "engine/coding/workspace/ignored_snapshot.py", "engine/coding/repo_index/walker.py"]
    assert [m for m in modules if "foreign_dirs.outside_foreign(" not in (ROOT / m).read_text(encoding="utf-8")] == []


def test_the_ignored_snapshot_leaves_foreign_files_out(tree):
    from engine.coding.workspace.ignored_snapshot import listed_ignored

    listing = "\0".join(["AnyExtension/js/kit.test.js", "local.cfg", "build/", "nested_clone/test_lib.py"])
    git = lambda *args: SimpleNamespace(returncode=0, stdout=listing)          # noqa: E731
    assert listed_ignored(git, tree, ".") == ["local.cfg"]


def test_the_language_census_skips_foreign_folders(tree):
    from engine.coding.language_packs.census import _walk

    counts, extensions = _walk(tree)
    assert sum(counts.values()) == 4 and extensions[".py"] == 2 and extensions[".js"] == 1   # src + tests only


@pytest.mark.parametrize("ripgrep", [True, False])
def test_the_text_search_never_answers_from_a_foreign_folder(tree, ripgrep, monkeypatch):
    from engine.tools.files import search

    if not ripgrep:
        monkeypatch.setattr(search, "ripgrep_executable", lambda: None)
    elif search.ripgrep_executable() is None:
        pytest.skip("ripgrep not installed")
    for mode in ("content", "files", "count"):
        lines, error = asyncio.run(search.run_search("import os", tree, None, False, mode))
        assert error is None and lines, mode
        assert not any(_foreign_part(line.split(":")[0]) for line in lines), (mode, lines)
    lines, _ = asyncio.run(search.run_search("x = 1", tree, None, False, "content", 1))
    assert lines and not any(part in line for line in lines for part in FOREIGN)


def test_ripgrep_null_lines_are_rebuilt_in_their_ordinary_form(tree):
    from engine.tools.files.search_foreign import ripgrep_lines

    a, b = f"{tree}/src/app.py", f"{tree}/nested_clone/lib.py"
    output = f"{a}\x001:import os\n--\n{b}\x001:import os\n--\n{a}\x002-x = 1\n"
    assert ripgrep_lines(output, "content", tree) == [f"{a}:1:import os", "--", f"{a}-2-x = 1"]
    assert ripgrep_lines(f"{a}\x002\n{b}\x001\n", "count", tree) == [f"{a}:2"]
    assert ripgrep_lines(f"{b}\x00{a}\x00", "files", tree) == [a]
    assert ripgrep_lines("1:import os\n", "content", tree / "src" / "app.py") == ["1:import os"]   # one file: no path


def test_find_files_never_lists_a_foreign_folder(tree):
    from engine.tools.files.search import FindFilesTool

    tool = FindFilesTool()
    tool.path_base = lambda context: tree
    context = SimpleNamespace(project_root=tree, services=None, workspace=tree, settings=None)
    import engine.tools.files.search as search

    search_root = tree
    original = search.resolve_code_path
    search.resolve_code_path = lambda raw, context: search_root
    try:
        result = asyncio.run(tool.run({"path": str(tree), "pattern": "**/*.py"}, context))
    finally:
        search.resolve_code_path = original
    files = result.structured["files"]
    assert "src/app.py" in files and not any(_foreign_part(path) for path in files)


def test_the_privacy_check_flags_a_tracked_foreign_path(tree):
    import importlib

    folder = str(ROOT / "scripts" / "ci")
    sys.path.insert(0, folder) if folder not in sys.path else None
    privacy = importlib.import_module("check_privacy")
    paths = ["src/app.py", "AnyExtension/000_ENGINE/engine/main.py", "nested_clone"]
    assert privacy.foreign_path_problems(tree, paths) == [
        "a foreign folder's path is tracked: AnyExtension/000_ENGINE/engine/main.py",
        "a foreign folder's path is tracked: nested_clone"]


def test_the_size_ratchet_never_measures_a_foreign_folder(tree, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location("structure_for_foreign", ROOT / "tests" / "test_structure.py")
    structure = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(structure)
    (tree / "engine" / "AnyExtension").mkdir(parents=True)
    (tree / "engine" / "AnyExtension" / "extension.json").write_text("{}", encoding="utf-8")
    (tree / "engine" / "AnyExtension" / "big.py").write_text("x = 1\n" * 900, encoding="utf-8")
    (tree / "engine" / "own.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(structure, "ROOT", tree)
    assert structure.measured() == {"engine/own.py": 1, "tests/test_app.py": 2}


def test_the_translation_catalogs_never_read_a_foreign_folder(tree):
    import importlib.util

    spec = importlib.util.spec_from_file_location("extract_for_foreign", ROOT / "scripts" / "i18n" / "extract_i18n.py")
    extract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extract)
    found = [path.relative_to(tree).as_posix() for path in extract._own(tree, "*.py")]
    assert "src/app.py" in found and not any(_foreign_part(path) for path in found)


def test_pytest_never_collects_a_foreign_folder(tree):
    from tests import conftest         # the module pytest loaded: a plain "conftest" would be a second copy, whose
                                       # own session folder would replace the configuration of every later test

    config = SimpleNamespace(rootpath=tree)
    assert conftest.pytest_ignore_collect(tree / "nested_clone", config) is True
    assert conftest.pytest_ignore_collect(tree / "AnyExtension", config) is True
    assert conftest.pytest_ignore_collect(tree / "tests", config) is None
    assert conftest.pytest_ignore_collect(tree, config) is None                 # the root's own .git


def test_git_tracks_nothing_inside_a_foreign_folder():
    """No tracked file lies in a folder of the checkout that holds its own .git or extension.json (a local add-on)."""
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True)
    files = [name for name in tracked.stdout.split("\0") if name]
    assert files and outside_foreign(ROOT, files) == files