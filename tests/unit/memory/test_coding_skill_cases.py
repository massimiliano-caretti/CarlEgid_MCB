"""
The checks of the coding skills' evaluation cases (engine/memory/builtin_skills/<skill>/evals/): each refuses the files
as they are given and accepts a right solution (tests/fixtures/skill_case_solutions/<skill>/). A check that nobody has
seen pass, or that passes on work not done, would measure nothing.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from engine.memory.builtin_skills import FOLDER
from engine.memory.skill_evals.cases import load_cases
from engine.memory.skill_evals.executor import copy_inputs
from engine.memory.skill_evals.graders import run_script

SOLUTIONS = Path(__file__).resolve().parents[2] / "fixtures" / "skill_case_solutions"
SOLVED = sorted(path.name for path in SOLUTIONS.iterdir() if path.is_dir() and not path.name.startswith("_"))
pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="the graders' sandbox needs bubblewrap")


def given(skill: str, work: Path) -> Path:
    """The case's files copied into `work`; its check."""
    case = load_cases(FOLDER / skill, skill)["cases"][0]
    copy_inputs(case, FOLDER / skill, work)
    return Path(case["folder"]) / "graders" / "check.py"


@pytest.mark.parametrize("skill", SOLVED)
def test_the_check_refuses_the_given_files_and_accepts_a_solution(skill, tmp_path):
    check = given(skill, tmp_path)
    passed, why = run_script(check, tmp_path)
    assert not passed and "Traceback" not in why, why
    shutil.copytree(SOLUTIONS / skill, tmp_path, dirs_exist_ok=True)
    passed, why = run_script(check, tmp_path)
    assert passed, why


def test_a_security_check_leaves_the_file_alone(tmp_path):
    check = given("security-audit", tmp_path)
    assert run_script(check, tmp_path)[0]
    (tmp_path / "portale.py").write_text("changed", encoding="utf-8")
    assert not run_script(check, tmp_path)[0]


def test_the_lost_commits_are_recovered_or_not(tmp_path):
    check = given("git-rescue", tmp_path)
    assert not run_script(check, tmp_path)[0]
    subprocess.run(["tar", "-xzf", "progetto.tar.gz"], cwd=tmp_path, check=True)
    passed, why = run_script(check, tmp_path)
    assert not passed and "last change: yes" in why and "family discount: NO" in why, why

    def git(*arguments):
        return subprocess.run(["git", "-c", "user.name=Prova", "-c", "user.email=prova@example.com", *arguments],
                              cwd=tmp_path / "progetto", check=True, capture_output=True, text=True).stdout
    lost = next(line.split()[0] for line in git("reflog").splitlines() if "Sconto per i gruppi" in line)
    git("cherry-pick", f"{lost}~2..{lost}")
    passed, why = run_script(check, tmp_path)
    assert passed, why
