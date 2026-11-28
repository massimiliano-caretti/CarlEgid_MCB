"""
search_code's order (found by a flaky byte-identity test under load): ripgrep searches files in parallel, so its
file order changed from run to run. Now the hits are in path order, each file's lines in their own order — the same
as ripgrep's serial `--sort path` — in every mode.
"""

from __future__ import annotations

import asyncio
import subprocess

import pytest

from engine.tools.files.search import ripgrep_executable, run_search


@pytest.fixture
def tree(tmp_path):
    for number in range(60):
        folder = tmp_path / f"pkg{number % 7}"
        folder.mkdir(exist_ok=True)
        (folder / f"mod{number}.py").write_text("".join(f"def f{n}():\n    return {n}\n" for n in range(5)))
    return tmp_path


@pytest.mark.skipif(ripgrep_executable() is None, reason="ripgrep not installed")
@pytest.mark.parametrize("mode,context", [("content", 0), ("content", 1), ("files", 0), ("count", 0)])
def test_the_hits_are_in_ripgreps_sorted_order(tree, mode, context):
    lines, error = asyncio.run(run_search("def", tree, None, False, mode, context))
    assert error is None and lines
    flag = {"files": ["--files-with-matches"], "count": ["--count"]}.get(mode, [])
    flag += ["--context", str(context)] if context else []
    reference = subprocess.run([ripgrep_executable(), "--no-heading", "--line-number", "--color", "never", *flag,
                                "--sort", "path", "--regexp", "def", str(tree)], capture_output=True,
                               text=True).stdout.splitlines()
    assert lines == reference
    again, _ = asyncio.run(run_search("def", tree, None, False, mode, context))
    assert again == lines
