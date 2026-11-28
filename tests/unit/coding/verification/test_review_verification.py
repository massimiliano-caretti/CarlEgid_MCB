"""
Review R3 (engine/coding/verification): regressions of the defects found in the line-by-line review.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from engine.coding.verification import impact
from engine.coding.verification.failure_classes import ASSERTION, ENVIRONMENT, classify_failure
from engine.coding.verification.security_gate import SecurityGate
from engine.coding.verification.session import VerificationReport, VerificationSession

TOKEN_A = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
TOKEN_B = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"


def test_the_word_display_in_an_assertion_is_not_an_environment_problem():
    text = 'E   AssertionError: assert user.display_name == "Ann"\ntests/test_user.py:10: AssertionError'
    assert classify_failure(text).kind == ASSERTION
    # the real environment cases stay environment problems
    assert classify_failure("_tkinter.TclError: no display name and no $DISPLAY environment variable").kind == ENVIRONMENT
    assert classify_failure("cannot run: DISPLAY is not set").kind == ENVIRONMENT


def test_a_new_secret_on_the_line_of_a_pre_existing_one_is_reported(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "cfg.py").write_text(f'A = "{TOKEN_A}"; B = "{TOKEN_B}"\n')
    gate = SecurityGate(root, level="light", external_secret_tools=False, work_dir=tmp_path / "work")
    outcome = asyncio.run(gate.check({"cfg.py": f'A = "{TOKEN_A}"\n'}))
    assert outcome.secrets_pre_existing == 1
    assert len(outcome.blocking_secrets) == 1 and outcome.blocking_secrets[0].line == 1


def test_secret_finding_keeps_every_line_of_a_file(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "cfg.py").write_text(f'A = "{TOKEN_A}"\nx = 1\nB = "{TOKEN_B}"\n')
    gate = SecurityGate(root, level="light", external_secret_tools=False, work_dir=tmp_path / "work")
    outcome = asyncio.run(gate.check({"cfg.py": None}))
    leak = [f for f in outcome.findings() if f.kind == "secret_leak"][0]
    assert leak.lines == {"cfg.py": [1, 3]}


def test_original_check_never_runs_the_whole_suite_for_pseudo_ids(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store", work_dir=tmp_path / "work")
    runs: list[dict] = []

    async def fake_run(phase, source, **options):
        runs.append(options)
        return None

    async def copy_provider():
        return tmp_path, ""

    session._run = fake_run                                   # type: ignore[method-assign]
    verdict = asyncio.run(session._check_in_original(["[run]::pytest", "?::TestX"], "final",
                                                     VerificationReport("final"), copy_provider))
    assert verdict == {} and runs == []                        # an empty selection = the whole suite: never started
    session.cleanup()


def test_python_imports_cache_keeps_one_entry_per_file(tmp_path):
    module = tmp_path / "mod.py"
    module.write_text("import os\n")
    impact._python_imports(module, "mod.py")
    module.write_text("import sys\n")
    stat = module.stat()
    os.utime(module, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    assert impact._python_imports(module, "mod.py") == ["sys"]
    assert sum(1 for key in impact._py_imports_cache if str(module) in str(key)) == 1


def test_selection_still_uses_the_import_graph(tmp_path):
    for name, text in {"pkg/__init__.py": "", "pkg/util.py": "X = 1\n",
                       "tests/test_a.py": "from pkg.util import X\n"}.items():
        path = Path(tmp_path, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert impact.select_tests(tmp_path, ["pkg/util.py"], "pytest").files == ["tests/test_a.py"]
