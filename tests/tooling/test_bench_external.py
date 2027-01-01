"""
Standard-benchmark adapters of the coding bench (scripts/bench/bench_external.py, scripts/bench/run_coding_bench.py):

  - SWE-bench: instances from a local JSONL, the fetch command when they are missing, checkout at base_commit from a
    local mirror (never cloned without --allow-network), test_patch + FAIL_TO_PASS / PASS_TO_PASS grading, test logs of
    pytest / django / sympy; a predictions JSONL of another tool graded the same way
  - Aider Polyglot: exercise layout, prompt, .meta hidden from the agent, tests restored before grading, toolchain skip
  - --raw baseline: the bare model through a fake Ollama, whole-file answers written back, graded like CarlEgid
  - --compare-tool: another tool's patch / working copy per task graded like CarlEgid
  - the new suite-v2 languages (Go, Rust, Java, TypeScript) are listed and skipped with the reason when missing
Tiny fixtures only: no network, no model, no long benchmark.
"""

from __future__ import annotations

import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")
ext = importlib.import_module("bench_external")
HAS_GIT = shutil.which("git") is not None
RealClient = httpx.Client
needs_git = pytest.mark.skipif(not HAS_GIT, reason="git not installed")
PYTHON = str(bench.check_python())


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main", *args],
                          cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


# --------------------------------------------------------------------------- #
# SWE-bench
# --------------------------------------------------------------------------- #

TEST_PATCH = """diff --git a/tests/test_calc.py b/tests/test_calc.py
--- a/tests/test_calc.py
+++ b/tests/test_calc.py
@@ -4,3 +4,7 @@ from calc import add

 def test_add():
     assert add(2, 3) == 5
+
+
+def test_add_negative():
+    assert add(-2, -3) == -5
"""
GOLD_PATCH = """diff --git a/calc.py b/calc.py
--- a/calc.py
+++ b/calc.py
@@ -1,4 +1,2 @@
 def add(a, b):
-    if a < 0 and b < 0:
-        return abs(a) + abs(b)
     return a + b
"""


def make_swebench(tmp_path: Path) -> tuple[dict, Path]:
    """An upstream repository with a bug, its local mirror and one instance (test_patch + FAIL/PASS lists)."""
    upstream = tmp_path / "upstream"
    (upstream / "tests").mkdir(parents=True)
    (upstream / "calc.py").write_text("def add(a, b):\n    if a < 0 and b < 0:\n        return abs(a) + abs(b)\n"
                                      "    return a + b\n")
    (upstream / "tests" / "test_calc.py").write_text("import sys\nsys.path.insert(0, '.')\nfrom calc import add\n\n"
                                                     "def test_add():\n    assert add(2, 3) == 5\n")
    git(upstream, "init", "-q")
    git(upstream, "add", "-A")
    git(upstream, "commit", "-qm", "base")
    commit = git(upstream, "rev-parse", "HEAD")
    repos = tmp_path / "repos"
    repos.mkdir()
    subprocess.run(["git", "clone", "-q", "--mirror", str(upstream), str(ext.mirror_path(repos, "acme/calc"))],
                   check=True, capture_output=True)
    instance = {"instance_id": "acme__calc-1", "repo": "acme/calc", "base_commit": commit,
                "problem_statement": "add(-2, -3) returns 5 instead of -5.", "test_patch": TEST_PATCH,
                "patch": GOLD_PATCH, "FAIL_TO_PASS": json.dumps(["tests/test_calc.py::test_add_negative"]),
                "PASS_TO_PASS": json.dumps(["tests/test_calc.py::test_add"])}
    return instance, repos


@needs_git
def test_swebench_checkout_grading_and_gold_patch(tmp_path):
    instance, repos = make_swebench(tmp_path)
    data = tmp_path / "verified.jsonl"
    data.write_text(json.dumps(instance) + "\n")
    rows = ext.load_swebench(str(data))
    assert [r["instance_id"] for r in rows] == ["acme__calc-1"]
    assert "add(-2, -3)" in ext.swebench_prompt(rows[0]) and "do not modify the existing tests" in ext.swebench_prompt(rows[0])

    unsolved = tmp_path / "w1"
    ext.prepare_swebench(instance, unsolved, repos)
    assert git(unsolved, "rev-parse", "HEAD") == instance["base_commit"]
    # the agent "cheats" on the test file: it is reset before the test patch is applied
    (unsolved / "tests" / "test_calc.py").write_text("def test_add():\n    pass\n")
    graded = ext.grade_swebench(instance, unsolved, PYTHON, sandbox=False)
    assert not graded["passed"] and graded["target_failures"] == 1 and graded["regressions"] == 0
    assert "FAIL_TO_PASS 0/1, PASS_TO_PASS 1/1" in graded["output"]

    solved = tmp_path / "w2"
    ext.prepare_swebench(instance, solved, repos)
    assert ext.apply_patch_text(solved, GOLD_PATCH) == (True, "")
    graded = ext.grade_swebench(instance, solved, PYTHON, sandbox=False)
    assert graded["passed"], graded["output"]
    assert "calc.py" in graded["model_patch"] and ext.patch_files(graded["model_patch"]) == ["calc.py"]


@needs_git
def test_swebench_never_downloads(tmp_path, monkeypatch):
    monkeypatch.setattr(ext, "DATA_DIR", tmp_path / "bench")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setitem(sys.modules, "datasets", None)                     # not installed
    with pytest.raises(ext.BenchDataMissing) as missing:
        ext.load_swebench(None, "lite")
    assert "load_dataset('princeton-nlp/SWE-bench_Lite', split='test')" in str(missing.value)
    assert "huggingface-cli download" in str(missing.value)
    instance, _ = make_swebench(tmp_path)
    with pytest.raises(ext.BenchDataMissing) as no_mirror:
        ext.prepare_swebench(instance, tmp_path / "w", tmp_path / "empty-repos", allow_network=False)
    assert "git clone --mirror https://github.com/acme/calc.git" in str(no_mirror.value)
    assert not (tmp_path / "w").exists()


def test_test_logs_of_pytest_django_and_sympy():
    pytest_log = "PASSED tests/test_a.py::test_one\nFAILED tests/test_a.py::test_two - assert 1 == 2\n"
    status = ext.parse_test_log(pytest_log)
    assert status == {"tests/test_a.py::test_one": "PASSED", "tests/test_a.py::test_two": "FAILED"}
    django_log = ("test_ok (admin.tests.AdminTests) ... ok\n"
                  "test_bad (admin.tests.AdminTests.test_bad) ... FAIL\n")
    status = ext.parse_test_log(django_log, "django/django")
    assert ext._passed(status, "test_ok (admin.tests.AdminTests)")
    assert not ext._passed(status, "test_bad (admin.tests.AdminTests.test_bad)")
    sympy_log = "test_simplify ok\ntest_expand F\n"
    status = ext.parse_test_log(sympy_log, "sympy/sympy")
    assert ext._passed(status, "test_simplify") and not ext._passed(status, "test_expand")
    assert "runtests.py" in ext.test_command({"repo": "django/django"}, "py", ["tests/admin/test_x.py"])
    assert "admin.test_x" in ext.test_command({"repo": "django/django"}, "py", ["tests/admin/test_x.py"])
    assert ext.test_command({"repo": "x/y"}, "py", ["t.py"], "{python} -m pytest -x {tests}") == "py -m pytest -x t.py"
    for repo in ("django/django", "sympy/sympy", "x/y"):            # the working copy is imported, never installed
        assert ext.test_command({"repo": repo}, "py", ["t.py"]).startswith('PYTHONPATH="$PWD')


@needs_git
def test_swebench_suite_and_predictions_through_main(tmp_path, monkeypatch, capsys):
    instance, repos = make_swebench(tmp_path)
    data = tmp_path / "lite.jsonl"
    data.write_text(json.dumps(instance) + "\n")
    predictions = tmp_path / "preds.jsonl"
    predictions.write_text(json.dumps({"instance_id": "acme__calc-1", "model_patch": GOLD_PATCH,
                                       "model_name_or_path": "other"}) + "\n")
    results = tmp_path / "results"
    monkeypatch.setattr(bench, "RESULTS_DIR", results)
    results.mkdir()
    monkeypatch.setattr(bench, "harness_version", lambda: {"hash": "h"})
    monkeypatch.setattr(bench, "ollama_facts", lambda *a, **k: {})
    monkeypatch.setattr(bench, "ollama_client", lambda url: lambda path, body=None: None)   # start / fingerprint probes
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--suite", "swebench", "--swebench-data", str(data),
                                      "--swebench-repos", str(repos), "--swebench-python", PYTHON, "--no-sandbox",
                                      "--compare-tool", str(predictions), "--tool-name", "other",
                                      "--work-root", str(tmp_path / "work"), "--label", "cmp"])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    assert exit_info.value.code == 0, capsys.readouterr().out
    rows = bench.load_results(results / "results.jsonl")
    assert len(rows) == 1 and rows[0]["passed"] and rows[0]["mode"] == "compare:other"
    assert rows[0]["task"] == "swebench/acme__calc-1" and rows[0]["category"] == "swebench"


# --------------------------------------------------------------------------- #
# Aider Polyglot
# --------------------------------------------------------------------------- #

def make_polyglot(root: Path, language: str = "python", slug: str = "two-fer") -> Path:
    exercise = root / language / "exercises" / "practice" / slug
    (exercise / ".docs").mkdir(parents=True)
    (exercise / ".meta").mkdir()
    (exercise / ".docs" / "instructions.md").write_text("# Two Fer\n\nReturn 'One for X, one for me.' (X = you).\n")
    (exercise / ".meta" / "config.json").write_text(json.dumps({"files": {
        "solution": ["two_fer.py"], "test": ["two_fer_test.py"], "example": [".meta/example.py"]}}))
    (exercise / ".meta" / "example.py").write_text("def two_fer(name='you'):\n    return f'One for {name}, one for me.'\n")
    (exercise / "two_fer.py").write_text("def two_fer(name='you'):\n    pass\n")
    (exercise / "two_fer_test.py").write_text(
        "from two_fer import two_fer\n\n\ndef test_default():\n    assert two_fer() == 'One for you, one for me.'\n\n\n"
        "def test_name():\n    assert two_fer('Ann') == 'One for Ann, one for me.'\n")
    return exercise


def test_polyglot_exercise_prepare_prompt_and_grading(tmp_path):
    root = tmp_path / "polyglot"
    make_polyglot(root)
    exercises = ext.load_polyglot(root, ["python"])
    assert [e.id for e in exercises] == ["python/two-fer"]
    exercise = exercises[0]
    prompt = ext.polyglot_prompt(exercise)
    assert "# Two Fer" in prompt and "two_fer.py" in prompt and "two_fer_test.py" in prompt
    work = tmp_path / "work"
    ext.prepare_polyglot(exercise, work)
    assert (work / "two_fer.py").is_file() and not (work / ".meta").exists()   # the example solution is never shown
    assert not ext.grade_polyglot(exercise, work, PYTHON)["passed"]
    (work / "two_fer.py").write_text("def two_fer(name='you'):\n    return f'One for {name}, one for me.'\n")
    (work / "two_fer_test.py").write_text("def test_nothing():\n    pass\n")      # tampering: the tests are restored
    graded = ext.grade_polyglot(exercise, work, PYTHON)
    assert graded["passed"], graded["output"]
    assert "def test_name" in (work / "two_fer_test.py").read_text()


def test_polyglot_missing_data_and_toolchain(tmp_path, monkeypatch):
    with pytest.raises(ext.BenchDataMissing) as missing:
        ext.load_polyglot(tmp_path / "nothing")
    assert f"git clone --depth 1 {ext.POLYGLOT_REPO}" in str(missing.value)
    make_polyglot(tmp_path / "pg", "go", "hello")
    exercise = ext.load_polyglot(tmp_path / "pg", ["go"])[0]
    monkeypatch.setattr(ext.shutil, "which", lambda name: None)
    assert ext.polyglot_missing_toolchain(exercise) == ["go"]


# --------------------------------------------------------------------------- #
# --raw baseline and --compare-tool on suite v2
# --------------------------------------------------------------------------- #

def _v2(prefix: str):
    return next(t for t in bench.load_tasks("v2") if t.id.startswith(prefix))


def test_raw_file_selection_and_whole_file_answers(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "totals.py").write_text("def invoice_total(lines):\n    return 0\n")
    (tmp_path / "pkg" / "other.py").write_text("X = 1\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_totals.py").write_text("from pkg.totals import invoice_total\n")
    chosen = [name for name, _ in ext.select_files(tmp_path, "Fix invoice_total in pkg/totals.py")]
    assert chosen[0] == "pkg/totals.py" and chosen.index("tests/test_totals.py") > chosen.index("pkg/totals.py")
    answer = ("Here:\nFILE: pkg/totals.py\n```python\ndef invoice_total(lines):\n    return sum(lines)\n```\n"
              "FILE: ../escape.py\n```\nboom\n```\nFILE: .git/config\n```\nx\n```\n")
    assert ext.apply_whole_files(tmp_path, answer) == ["pkg/totals.py"]
    assert "sum(lines)" in (tmp_path / "pkg" / "totals.py").read_text()
    assert not (tmp_path.parent / "escape.py").exists()


@needs_git
def test_raw_mode_and_compare_tool_through_main(tmp_path, monkeypatch, capsys):
    task = _v2("01_")
    solution = task.path / "solution"
    files = {p.relative_to(solution).as_posix(): p.read_text() for p in solution.rglob("*") if p.is_file()}
    requests = []

    def ollama(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        assert request.url.path == "/api/chat" and body["model"] == "bare-model" and not body["stream"]
        answer = "".join(f"FILE: {name}\n```python\n{text.rstrip()}\n```\n" for name, text in files.items())
        return httpx.Response(200, json={"message": {"content": answer}, "prompt_eval_count": 900, "eval_count": 120,
                                         "total_duration": 3e9})

    results = tmp_path / "results"
    results.mkdir()
    monkeypatch.setattr(bench, "RESULTS_DIR", results)
    monkeypatch.setattr(bench, "environment_facts", lambda **k: {"gpu_busy": False, "other_gpu_processes": []})
    monkeypatch.setattr(bench, "ollama_facts", lambda *a, **k: {})
    monkeypatch.setattr(bench, "ollama_client", lambda url: lambda path, body=None: None)   # start / fingerprint probes
    monkeypatch.setattr(bench.httpx, "Client", lambda *a, **k: RealClient(transport=httpx.MockTransport(ollama)))
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--suite", "v2", "--task", "01", "--raw", "--model",
                                      "bare-model", "--ollama", "http://ollama", "--work-root", str(tmp_path / "work"),
                                      "--label", "raw"])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    assert exit_info.value.code == 0, capsys.readouterr().out
    row = bench.load_results(results / "results.jsonl")[-1]
    assert row["passed"] and row["mode"] == "raw" and row["prompt_tokens"] == 900 and row["steps"] == 1
    assert "TASK:" in requests[0]["messages"][1]["content"] and "invoicing/totals.py" in requests[0]["messages"][1]["content"]
    assert "memory" not in row                                               # no engine was involved

    # --compare-tool: a patch for task 01, a full working copy for task 19 (left by another tool), nothing for 11
    answers = tmp_path / "cline-runs"
    answers.mkdir()
    work = tmp_path / "patched"
    bench.prepare_workdir(task, work)
    for name, text in files.items():
        (work / name).write_text(text)
    (answers / "01_invoice_rounding.diff").write_text(git(work, "diff"))
    other = _v2("19_")
    copy = answers / "19_js_double_discount"
    bench.prepare_workdir(other, copy)
    shutil.rmtree(copy / ".git")
    for source in (other.path / "solution").rglob("*"):
        if source.is_file():
            target = copy / source.relative_to(other.path / "solution")
            target.write_text(source.read_text())
    monkeypatch.setattr(bench, "environment_facts", lambda **k: (_ for _ in ()).throw(AssertionError("no GPU check")))
    monkeypatch.setattr(bench.httpx, "Client", lambda *a, **k: RealClient(transport=httpx.MockTransport(
        lambda request: (_ for _ in ()).throw(AssertionError(f"no request expected: {request.url}")))))
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--suite", "v2", "--task", "01", "--task", "19",
                                      "--task", "11", "--compare-tool", str(answers), "--tool-name", "cline", "--work-root",
                                      str(tmp_path / "work2"), "--label", "cline"])
    with pytest.raises(SystemExit):
        bench.main()
    rows = {r["task"]: r for r in bench.load_results(results / "results.jsonl") if r["label"] == "cline"}
    assert rows["v2/01_invoice_rounding"]["passed"] and rows["v2/01_invoice_rounding"]["answer"] == "patch"
    assert rows["v2/19_js_double_discount"]["answer"] == "tree"
    if not bench.missing_toolchains(other.spec):
        assert rows["v2/19_js_double_discount"]["passed"], rows["v2/19_js_double_discount"]["check_output"]
    assert "no answer of cline" in rows["v2/11_failing_test_slug"]["skipped"]
    assert {r["mode"] for r in rows.values()} == {"compare:cline"}


# --------------------------------------------------------------------------- #
# New suite-v2 languages
# --------------------------------------------------------------------------- #

def test_new_languages_are_listed_and_skipped_without_toolchain(monkeypatch):
    tasks = bench.load_tasks("v2")
    by_language: dict[str, list] = {}
    for task in tasks:
        by_language.setdefault(task.spec["language"], []).append(task)
    for language, toolchain in (("go", "go"), ("rust", "cargo"), ("java", "javac"), ("typescript", "tsc")):
        assert 2 <= len(by_language[language]) <= 3, language
        for task in by_language[language]:
            assert toolchain in task.spec["requires"] and (task.path / "hidden").is_dir()
            assert task.spec["check"]["kind"] == "command" and "'{work}'" in task.spec["check"]["target_command"][2]
    monkeypatch.setattr(bench.shutil, "which", lambda name: None if name in ("go", "cargo", "javac", "tsc") else "/bin/x")
    listing = bench.format_task_list(by_language["go"] + by_language["rust"])
    assert listing.count("SKIP: missing") == len(by_language["go"]) + len(by_language["rust"])
    assert "SKIP: missing go" in listing and "SKIP: missing cargo" in listing
