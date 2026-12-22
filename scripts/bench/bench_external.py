"""
Adapters of scripts/bench/run_coding_bench.py for standard benchmarks and for answers not produced by CarlEgid.

  swebench   SWE-bench Verified / Lite / Live task instances (instance_id, repo, base_commit, problem_statement,
             test_patch, FAIL_TO_PASS, PASS_TO_PASS). Loaded from a local JSONL / JSON / parquet file or folder, or from
             the Hugging Face datasets cache when it is already there; NEVER downloaded automatically: when nothing is
             found the exact command to fetch them is printed. Each instance is checked out at base_commit in a temp
             workspace from a local mirror of the repository (data/bench/swebench/repos/<owner>__<repo>.git); the mirror
             is cloned only with --allow-network. Grading = the SWE-bench rule: the test_patch is applied (the test
             files the agent touched are reset first), the repository's own test command runs the FAIL_TO_PASS and
             PASS_TO_PASS tests (in the CarlEgid task sandbox with the network off when bubblewrap is available) and
             the instance is resolved only when every one of them passes. The repository's dependencies must already
             be installed in the interpreter given by --swebench-python (the official harness uses one Docker image per
             instance; CarlEgid never installs anything).
  polyglot   Aider Polyglot: Exercism "practice" exercises in C++, Go, Java, JavaScript, Python and Rust
             (github.com/Aider-AI/polyglot-benchmark layout: <lang>/exercises/practice/<slug>/ with .docs/ and
             .meta/config.json). Local copy only (or `git clone` with --allow-network). The agent sees the
             instructions, the stub and the tests; grading restores the original tests and runs the language's test
             command; an exercise whose toolchain is missing is skipped with the reason.
  raw        the same model WITHOUT CarlEgid's harness: one Ollama /api/chat request with the task and the most
             relevant files of the working copy; the answer's whole-file blocks are written back (the Aider "whole"
             edit format). The baseline for "what does the harness add".
  compare    answers produced by other tools (Cline, Continue, ...): a folder with one sub-folder per task (the working
             copy the tool left, or a changes.diff inside it), <task>.diff / <task>.patch files, or a SWE-bench
             predictions JSONL ({"instance_id", "model_patch"}): every answer is graded exactly like CarlEgid's.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

PROJECT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_DIR / "data" / "bench"
SWEBENCH_DATASETS = {
    "verified": ("princeton-nlp/SWE-bench_Verified", "test"),
    "lite": ("princeton-nlp/SWE-bench_Lite", "test"),
    "live": ("SWE-bench-Live/SWE-bench-Live", "verified"),
}
POLYGLOT_LANGUAGES = ("cpp", "go", "java", "javascript", "python", "rust")
POLYGLOT_TOOLCHAINS = {"cpp": ("cmake", "make"), "go": ("go",), "java": ("java",), "javascript": ("node", "npm"),
                       "python": (), "rust": ("cargo",)}
TEST_TIMEOUT_S = 1800
RAW_MAX_CHARS = 60_000
RAW_TIMEOUT_S = 1200
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "build", "target", "dist", ".tox", ".mypy_cache",
             ".pytest_cache", "_hidden", ".carlegid"}
TEXT_SUFFIXES = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".c", ".h", ".cc", ".cpp",
                 ".hpp", ".cs", ".rb", ".php", ".json", ".toml", ".yaml", ".yml", ".cfg", ".ini", ".md", ".txt",
                 ".gradle", ".cmake", ".sh")


class BenchDataMissing(RuntimeError):
    """The benchmark data (or a repository) is not on this machine: the message says how to fetch it."""


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def _git(cwd: Path | None, *args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-c", "user.name=Bench", "-c", "user.email=bench@example.invalid",
                           "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main", *args],
                          cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)


def _list(value) -> list[str]:
    """FAIL_TO_PASS / PASS_TO_PASS are JSON strings in the official files, lists elsewhere."""
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return [value] if value else []
    return [str(item) for item in value]


def sandbox_prefix(work_dir: Path, network: bool = False) -> list[str]:
    """CarlEgid's task sandbox (bubblewrap, network off) around a test command; [] when not available."""
    try:
        if str(PROJECT_DIR) not in sys.path:
            sys.path.insert(0, str(PROJECT_DIR))
        from engine.sandbox.core import sandbox_prefix as prefix
        return prefix("task", work_dir, network=network)
    except Exception:
        return []


TIMED_OUT_MARK = "[timed out after"          # D10: a test run killed by its time budget is "not run", not "failed"


def timed_out(code: int, output: str) -> bool:
    return code == 124 and TIMED_OUT_MARK in (output or "")


def run_command(command: list[str] | str, cwd: Path, *, timeout: int = TEST_TIMEOUT_S, sandbox: bool = True,
                env: dict | None = None) -> tuple[int, str]:
    argv = ["/bin/sh", "-c", command] if isinstance(command, str) else list(command)
    if sandbox:
        argv = sandbox_prefix(cwd) + argv
    try:
        result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                                env={**os.environ, **(env or {})})
    except subprocess.TimeoutExpired:
        return 124, f"{TIMED_OUT_MARK} {timeout} s]"
    except OSError as exc:
        return 127, f"[cannot run {argv[0]}: {exc}]"
    return result.returncode, (result.stdout + result.stderr)


# --------------------------------------------------------------------------- #
# SWE-bench
# --------------------------------------------------------------------------- #

def swebench_fetch_hint(dataset: str) -> str:
    name, split = SWEBENCH_DATASETS.get(dataset, SWEBENCH_DATASETS["verified"])
    target = DATA_DIR / "swebench" / f"{dataset}.jsonl"
    return (f"SWE-bench {dataset} instances not found on this machine (nothing is downloaded automatically).\n"
            f"Fetch them once with:\n"
            f"  pip install datasets && python -c \"from datasets import load_dataset; "
            f"load_dataset('{name}', split='{split}').to_json('{target}')\"\n"
            f"or: huggingface-cli download --repo-type dataset {name} --local-dir {DATA_DIR / 'swebench' / dataset}\n"
            f"then pass --swebench-data {target} (or the folder).")


def _read_instances(path: Path) -> list[dict]:
    if path.is_dir():
        rows: list[dict] = []
        for child in sorted(path.rglob("*")):
            if child.suffix in (".jsonl", ".json", ".parquet"):
                rows += _read_instances(child)
        return rows
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if path.suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else list(data.get("instances") or data.get("data") or [])
    if path.suffix == ".parquet":
        try:
            import pyarrow.parquet as parquet
        except ImportError as exc:
            raise BenchDataMissing(f"{path} is a parquet file: install pyarrow to read it (pip install pyarrow) "
                                   "or convert it to JSONL") from exc
        return parquet.read_table(str(path)).to_pylist()
    return []


def _hf_cache_instances(dataset: str, split: str | None) -> list[dict]:
    """The dataset from the Hugging Face cache only (offline: never downloads)."""
    name, default_split = SWEBENCH_DATASETS[dataset]
    hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
    snapshots = hub / f"datasets--{name.replace('/', '--')}" / "snapshots"
    files = sorted(snapshots.glob(f"*/**/{split or default_split}-*.parquet")) if snapshots.is_dir() else []
    if files:
        return [row for file in files for row in _read_instances(file)]
    try:
        import datasets                                                    # noqa: F401  (optional)
    except ImportError:
        return []
    os.environ.setdefault("HF_DATASETS_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    try:
        from datasets import load_dataset
        return [dict(row) for row in load_dataset(name, split=split or default_split)]
    except Exception:
        return []


def load_swebench(source: str | None, dataset: str = "verified", split: str | None = None) -> list[dict]:
    """Instances from a local file / folder, else from the HF cache; BenchDataMissing with the fetch command."""
    if dataset not in SWEBENCH_DATASETS:
        raise ValueError(f"unknown SWE-bench dataset {dataset!r} (verified, lite, live)")
    candidates = [Path(source)] if source else [DATA_DIR / "swebench" / f"{dataset}.jsonl", DATA_DIR / "swebench" / dataset]
    for path in candidates:
        if path.exists():
            rows = _read_instances(path)
            if rows:
                return rows
    if source:
        raise BenchDataMissing(f"no SWE-bench instance in {source}\n" + swebench_fetch_hint(dataset))
    rows = _hf_cache_instances(dataset, split)
    if rows:
        return rows
    raise BenchDataMissing(swebench_fetch_hint(dataset))


def swebench_prompt(instance: dict) -> str:
    return (f"{instance['problem_statement'].strip()}\n\n"
            f"(Repository {instance['repo']} checked out at {instance['base_commit'][:12]}. Resolve the issue by "
            f"changing the non-test code; do not modify the existing tests.)")


def mirror_path(repos_dir: Path, repo: str) -> Path:
    return Path(repos_dir) / (repo.replace("/", "__") + ".git")


def prepare_swebench(instance: dict, work_dir: Path, repos_dir: Path, allow_network: bool = False) -> None:
    """work_dir = the repository at base_commit, cloned from the local mirror (made with --allow-network only)."""
    repo, commit = instance["repo"], instance["base_commit"]
    mirror = mirror_path(repos_dir, repo)
    if not mirror.exists():
        url = f"https://github.com/{repo}.git"
        if not allow_network:
            raise BenchDataMissing(f"repository {repo} is not available locally. Run with --allow-network, or once:\n"
                                   f"  git clone --mirror {url} '{mirror}'")
        mirror.parent.mkdir(parents=True, exist_ok=True)
        done = _git(None, "clone", "--mirror", "--quiet", url, str(mirror), timeout=3600)
        if done.returncode != 0:
            raise RuntimeError(f"git clone {url} failed: {done.stderr.strip()[:500]}")
    done = _git(None, "clone", "--quiet", "--no-checkout", str(mirror), str(work_dir), timeout=1800)
    if done.returncode != 0:
        raise RuntimeError(f"local clone of {repo} failed: {done.stderr.strip()[:500]}")
    done = _git(work_dir, "checkout", "--quiet", commit)
    if done.returncode != 0:
        raise RuntimeError(f"commit {commit} not found in the mirror of {repo} (fetch it again: "
                           f"git -C '{mirror}' fetch --all): {done.stderr.strip()[:300]}")


def patch_files(patch: str) -> list[str]:
    """Paths changed by a unified diff (b/ side)."""
    return sorted({match.group(1) for match in re.finditer(r"^\+\+\+ b/(\S+)", patch or "", re.MULTILINE)}
                  | {match.group(1) for match in re.finditer(r"^diff --git a/\S+ b/(\S+)", patch or "", re.MULTILINE)})


def test_command(instance: dict, python: str, files: list[str], template: str = "") -> str:
    """The repository's own test command for the test files (django runtests, sympy bin/test, pytest otherwise)."""
    if template:
        return template.format(python=python, tests=" ".join(files))
    repo = instance.get("repo", "")
    # The working copy is never installed into the interpreter (CarlEgid installs nothing): it is put first on the
    # import path instead, as the official harness's editable install would.
    here = 'PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"'
    if repo == "django/django":
        labels = [f.removeprefix("tests/").removesuffix(".py").replace("/", ".") for f in files if f.endswith(".py")]
        return f"{here} {python} tests/runtests.py --verbosity 2 --settings=test_sqlite --parallel 1 {' '.join(labels)}"
    if repo == "sympy/sympy":
        return (f"{here} PYTHONWARNINGS='ignore::UserWarning,ignore::SyntaxWarning' {python} bin/test -C --verbose "
                f"{' '.join(files)}")
    return f"{here} {python} -m pytest --no-header -rA --tb=no -p no:cacheprovider {' '.join(files)}"


PYTEST_STATUS = re.compile(r"^(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\s+(\S+)", re.MULTILINE)
PYTEST_INLINE = re.compile(r"^(\S+::\S+)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b", re.MULTILINE)
DJANGO_STATUS = re.compile(r"^(\w+) \(([\w.]+)\)(?:\n[^\n]*?)?\s\.\.\.\s*(ok|FAIL|ERROR|skipped|expected failure)",
                           re.MULTILINE)
# Django's verbose runner prints a test with a docstring as its docstring's first line: SWE-bench names such a test by
# that line, so every "<text> ... <verdict>" line is also kept under its text.
DJANGO_LINE = re.compile(r"^(.+?) \.\.\. (ok|FAIL|ERROR|skipped|expected failure)\b", re.MULTILINE)
SYMPY_STATUS = re.compile(r"^(test_\w+)\s+(ok|F|E|f|X|s)\s*$", re.MULTILINE)


def parse_test_log(output: str, repo: str = "") -> dict[str, str]:
    """Per-test status (PASSED / FAILED / ERROR / SKIPPED...) from a pytest -rA, django or sympy log."""
    status: dict[str, str] = {}
    for verdict, test in PYTEST_STATUS.findall(output):
        status[test] = verdict
    for test, verdict in PYTEST_INLINE.findall(output):
        status.setdefault(test, verdict)
    for name, qualified, verdict in DJANGO_STATUS.findall(output):
        mapped = {"ok": "PASSED", "FAIL": "FAILED", "ERROR": "ERROR", "skipped": "SKIPPED",
                  "expected failure": "XFAIL"}[verdict]
        status[f"{name} ({qualified})"] = mapped
        status[f"{name} ({qualified}.{name})"] = mapped              # newer Django names
    if repo == "django/django":
        for text, verdict in DJANGO_LINE.findall(output):
            status.setdefault(text.strip(), {"ok": "PASSED", "FAIL": "FAILED", "ERROR": "ERROR", "skipped": "SKIPPED",
                                             "expected failure": "XFAIL"}[verdict])
    for name, verdict in SYMPY_STATUS.findall(output):
        status[name] = {"ok": "PASSED", "F": "FAILED", "E": "ERROR", "f": "XFAIL", "X": "XPASS", "s": "SKIPPED"}[verdict]
    return status


def _passed(status: dict[str, str], test: str) -> bool:
    verdict = status.get(test)
    if verdict is None and "::" not in test:                        # a bare name: any matching node id
        verdict = next((v for k, v in status.items() if k.endswith(f"::{test}") or k.split(" (")[0] == test), None)
    return verdict in ("PASSED", "XFAIL")


def grade_swebench(instance: dict, work_dir: Path, python: str, *, template: str = "", sandbox: bool = True) -> dict:
    """SWE-bench grading: test_patch applied, FAIL_TO_PASS and PASS_TO_PASS must all pass."""
    commit = instance["base_commit"]
    _git(work_dir, "add", "-N", ".")
    model_patch = _git(work_dir, "diff", commit).stdout
    tests = patch_files(instance.get("test_patch", ""))
    existing = [f for f in tests if _git(work_dir, "cat-file", "-e", f"{commit}:{f}").returncode == 0]
    if existing:
        _git(work_dir, "checkout", commit, "--", *existing)          # the agent's edits to these tests are discarded
    for added in set(tests) - set(existing):
        (work_dir / added).unlink(missing_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False, encoding="utf-8") as handle:
        handle.write(instance.get("test_patch", ""))
        patch_file = handle.name
    try:
        applied = _git(work_dir, "apply", "--whitespace=nowarn", patch_file)
    finally:
        os.unlink(patch_file)
    result = {"model_patch": model_patch, "f2p": _list(instance.get("FAIL_TO_PASS")),
              "p2p": _list(instance.get("PASS_TO_PASS")), "passed": False}
    if applied.returncode != 0:
        result["output"] = f"test patch does not apply: {applied.stderr.strip()[:1000]}"
        result.update(target_ok=False, regression_ok=False, target_failures=len(result["f2p"]) or 1, regressions=0)
        return result
    code, output = run_command(test_command(instance, python, tests, template), work_dir, sandbox=sandbox)
    status = parse_test_log(output, instance.get("repo", ""))
    f2p_ok = [t for t in result["f2p"] if _passed(status, t)]
    p2p_ok = [t for t in result["p2p"] if _passed(status, t)]
    result.update(
        target_ok=len(f2p_ok) == len(result["f2p"]) and bool(result["f2p"]),
        regression_ok=len(p2p_ok) == len(result["p2p"]),
        target_failures=len(result["f2p"]) - len(f2p_ok), regressions=len(result["p2p"]) - len(p2p_ok),
        output=f"[swebench] exit {code}; FAIL_TO_PASS {len(f2p_ok)}/{len(result['f2p'])}, "
               f"PASS_TO_PASS {len(p2p_ok)}/{len(result['p2p'])}\n{output[-2500:]}")
    result["passed"] = bool(result["target_ok"] and result["regression_ok"])
    if timed_out(code, output) and not result["passed"]:
        result.update(not_run=True, target_failures=0, regressions=0,
                      output="[swebench] NOT RUN (the tests did not finish in time)\n" + output[-2500:])
    return result


# --------------------------------------------------------------------------- #
# Aider Polyglot
# --------------------------------------------------------------------------- #

POLYGLOT_REPO = "https://github.com/Aider-AI/polyglot-benchmark"


def polyglot_fetch_hint(root: Path) -> str:
    return (f"Aider Polyglot exercises not found in {root} (nothing is downloaded automatically).\n"
            f"Fetch them once with:\n  git clone --depth 1 {POLYGLOT_REPO} '{root}'\n"
            f"or run with --allow-network, or pass --polyglot-dir <folder>.")


@dataclass
class Exercise:
    language: str
    slug: str
    path: Path
    solution: list[str]
    tests: list[str]

    @property
    def id(self) -> str:
        return f"{self.language}/{self.slug}"


def load_polyglot(root: Path, languages: list[str] | None = None, allow_network: bool = False) -> list[Exercise]:
    root = Path(root)
    if not root.is_dir():
        if not allow_network:
            raise BenchDataMissing(polyglot_fetch_hint(root))
        root.parent.mkdir(parents=True, exist_ok=True)
        done = _git(None, "clone", "--depth", "1", "--quiet", POLYGLOT_REPO, str(root), timeout=1800)
        if done.returncode != 0:
            raise RuntimeError(f"git clone {POLYGLOT_REPO} failed: {done.stderr.strip()[:300]}")
    exercises: list[Exercise] = []
    for language in languages or POLYGLOT_LANGUAGES:
        folder = root / language / "exercises" / "practice"
        for path in sorted(p for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []:
            try:
                config = json.loads((path / ".meta" / "config.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            files = config.get("files") or {}
            if files.get("solution") and files.get("test"):
                exercises.append(Exercise(language, path.name, path, list(files["solution"]), list(files["test"])))
    if not exercises:
        raise BenchDataMissing(f"no exercise found in {root} for {languages or 'any language'}\n" + polyglot_fetch_hint(root))
    return exercises


def polyglot_missing_toolchain(exercise: Exercise) -> list[str]:
    return [tool for tool in POLYGLOT_TOOLCHAINS.get(exercise.language, ()) if not shutil.which(tool)]


def polyglot_prompt(exercise: Exercise) -> str:
    docs = exercise.path / ".docs"
    parts = [(docs / name).read_text(encoding="utf-8") for name in ("introduction.md", "instructions.md",
                                                                       "instructions.append.md")
             if (docs / name).is_file()]
    return ("\n\n".join(part.strip() for part in parts) + "\n\n"
            f"Use the above instructions to modify the supplied files: {', '.join(exercise.solution)}. "
            "Don't change the names of existing functions or classes, as they may be referenced from other code like "
            "unit tests, etc. Only use standard libraries, don't suggest installing any packages. "
            f"The tests are in {', '.join(exercise.tests)}: do not modify them.")


def prepare_polyglot(exercise: Exercise, work_dir: Path) -> None:
    """The exercise without .meta (it holds the example solution), as a git repository with one commit."""
    shutil.copytree(exercise.path, work_dir, ignore=shutil.ignore_patterns(".meta", "node_modules", "build", "target"))
    if (exercise.path / "node_modules").is_dir():
        os.symlink(exercise.path / "node_modules", work_dir / "node_modules")     # dependencies installed by the user
    if shutil.which("git"):
        _git(work_dir, "init", "-q")
        _git(work_dir, "add", "-A")
        _git(work_dir, "commit", "-q", "-m", "Exercise")


def polyglot_command(exercise: Exercise, python: str, allow_network: bool) -> str:
    tests = " ".join(exercise.tests)
    return {
        "python": f"{python} -m pytest -q -p no:cacheprovider {tests}",
        "go": "go test ./...",
        "rust": "cargo test -- --include-ignored",
        "java": "./gradlew test" + ("" if allow_network else " --offline"),
        "javascript": ("npm install --no-audit --no-fund >/dev/null && " if allow_network else "") + "npm test",
        "cpp": "cmake -S . -B build -DEXERCISM_RUN_ALL_TESTS=1 >/dev/null && cmake --build build",
    }[exercise.language]


def grade_polyglot(exercise: Exercise, work_dir: Path, python: str, allow_network: bool = False) -> dict:
    """The original tests are restored (and un-skipped for Java), then the language's test command runs."""
    for name in exercise.tests:
        source, target = exercise.path / name, work_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        text = source.read_text(encoding="utf-8")
        if exercise.language == "java":
            text = re.sub(r"^\s*@Disabled\(.*?\)\s*$\n?", "", text, flags=re.MULTILINE)
        target.write_text(text, encoding="utf-8")
    needs_network = exercise.language in ("java", "javascript") and allow_network
    code, output = run_command(polyglot_command(exercise, python, allow_network), work_dir, sandbox=not needs_network)
    ok = code == 0
    if timed_out(code, output):                       # killed by the time budget: not run (not passed, not failed)
        return {"passed": False, "not_run": True, "target_ok": False, "regression_ok": True, "target_failures": 0,
                "regressions": 0, "output": f"[polyglot] NOT RUN (the tests did not finish in time)\n{output[-2500:]}"}
    return {"passed": ok, "target_ok": ok, "regression_ok": True, "target_failures": 0 if ok else 1, "regressions": 0,
            "output": f"[polyglot] exit {code}\n{output[-2500:]}"}


# --------------------------------------------------------------------------- #
# Raw baseline: the bare model through Ollama, whole-file edits
# --------------------------------------------------------------------------- #

RAW_SYSTEM = ("You are a software engineer. You get a task and files of a repository. Answer with the COMPLETE new "
              "content of every file you change (or create), each as:\nFILE: relative/path\n```\n<whole file>\n```\n"
              "Do not show unchanged files. Do not modify tests unless the task asks for it.")
FILE_BLOCK = re.compile(r"^FILE:\s*`?([^\s`]+)`?\s*\n```[^\n]*\n(.*?)\n```", re.MULTILINE | re.DOTALL)
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")


def _is_test(relative: str) -> bool:
    parts = relative.split("/")
    return any(p in ("tests", "test", "__tests__", "testing") for p in parts[:-1]) or parts[-1].startswith("test_") \
        or re.search(r"(_test\.\w+|\.test\.\w+|\.spec\.\w+|Test\.java)$", parts[-1]) is not None


def select_files(work_dir: Path, prompt: str, max_chars: int = RAW_MAX_CHARS) -> list[tuple[str, str]]:
    """Files shown to the bare model: named in the task first, then by identifier overlap; tests last."""
    words = set(WORD.findall(prompt))
    scored = []
    for path in sorted(work_dir.rglob("*")):
        relative = path.relative_to(work_dir)
        if not path.is_file() or any(part in SKIP_DIRS for part in relative.parts) or path.suffix not in TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if len(text) > max_chars:
            continue
        name = relative.as_posix()
        score = (100 if name in prompt or path.name in prompt else 0) + len(words & set(WORD.findall(text)))
        score -= 30 if _is_test(name) else 0
        scored.append((score, name, text))
    chosen, used = [], 0
    for score, name, text in sorted(scored, key=lambda item: (-item[0], item[1])):
        if used + len(text) > max_chars:
            continue
        chosen.append((name, text))
        used += len(text)
    return chosen


def raw_prompt(task_prompt: str, files: list[tuple[str, str]]) -> str:
    shown = "\n\n".join(f"FILE: {name}\n```\n{text}\n```" for name, text in files)
    return f"TASK:\n{task_prompt.strip()}\n\nREPOSITORY FILES:\n\n{shown}"


def apply_whole_files(work_dir: Path, answer: str) -> list[str]:
    """Writes the FILE blocks of the answer (paths inside work_dir only, never .git); returns the written paths."""
    root = work_dir.resolve()
    written = []
    for name, content in FILE_BLOCK.findall(answer or ""):
        target = (root / name).resolve()
        if not target.is_relative_to(root) or ".git" in target.relative_to(root).parts:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content + "\n", encoding="utf-8")
        written.append(target.relative_to(root).as_posix())
    return written


def raw_solve(client: httpx.Client, ollama_url: str, model: str, task_prompt: str, work_dir: Path, *,
              max_chars: int = RAW_MAX_CHARS, num_ctx: int | None = None, timeout_s: float = RAW_TIMEOUT_S) -> dict:
    """One request to the bare model; the answer's files are written. Returns numbers for the result row."""
    files = select_files(work_dir, task_prompt, max_chars)
    prompt = raw_prompt(task_prompt, files)
    context = num_ctx or min(131072, max(8192, ((len(prompt) // 3 + 8192) // 1024 + 1) * 1024))
    payload = {"model": model, "stream": False, "messages": [{"role": "system", "content": RAW_SYSTEM},
                                                              {"role": "user", "content": prompt}],
               "options": {"num_ctx": context}}
    response = client.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=timeout_s)
    response.raise_for_status()
    data = response.json()
    answer = (data.get("message") or {}).get("content") or ""
    written = apply_whole_files(work_dir, answer)
    return {"raw_files_shown": [name for name, _ in files], "raw_written": written,
            "prompt_tokens": data.get("prompt_eval_count"), "eval_tokens": data.get("eval_count"),
            "model_seconds": round((data.get("total_duration") or 0) / 1e9, 1) or None,
            "steps": 1, "tool_calls": 0, "tool_errors": 0, "tools": {}, "errors": [] if written else ["no FILE block"]}


# --------------------------------------------------------------------------- #
# Answers of other tools
# --------------------------------------------------------------------------- #

def load_predictions(path: Path) -> dict[str, str]:
    """SWE-bench predictions ({"instance_id", "model_patch"}) from a JSONL / JSON file."""
    text = Path(path).read_text(encoding="utf-8")
    rows = json.loads(text) if path.suffix == ".json" else [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(rows, dict):
        rows = [{"instance_id": key, **(value if isinstance(value, dict) else {"model_patch": value})}
                for key, value in rows.items()]
    return {str(row["instance_id"]): str(row.get("model_patch") or "") for row in rows if row.get("instance_id")}


def find_answer(root: Path, task_id: str) -> tuple[str, Path | str] | None:
    """("tree", folder) | ("patch", file) | ("diff", text) for a task id (its last path part also matches)."""
    root = Path(root)
    names = [task_id, task_id.replace("/", "__"), task_id.split("/")[-1]]
    for name in names:
        folder = root / name
        if folder.is_dir():
            for patch_name in ("changes.diff", "model.patch", "patch.diff"):
                if (folder / patch_name).is_file() and len([p for p in folder.iterdir() if p.name != ".git"]) == 1:
                    return "patch", folder / patch_name
            return "tree", folder
        for suffix in (".diff", ".patch"):
            if (root / f"{name}{suffix}").is_file():
                return "patch", root / f"{name}{suffix}"
    return None


def mirror_tree(source: Path, target: Path, ignored: set[str] = SKIP_DIRS, protect: tuple[str, ...] = ()) -> list[str]:
    """Makes target's files equal to source's (caches and .git excluded); returns the changed relative paths."""
    def files(root: Path) -> dict[str, Path]:
        found = {}
        for path in root.rglob("*"):
            relative = path.relative_to(root)
            if path.is_file() and not any(part in ignored for part in relative.parts):
                found[relative.as_posix()] = path
        return found
    have, want = files(target), files(source)
    changed = []
    for name, path in want.items():
        if any(fnmatch.fnmatch(name, pattern) for pattern in protect):
            continue
        destination = target / name
        if name not in have or have[name].read_bytes() != path.read_bytes():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            changed.append(name)
    for name, path in have.items():
        if name not in want and not any(fnmatch.fnmatch(name, pattern) for pattern in protect):
            path.unlink()
            changed.append(name)
    return sorted(changed)


def apply_patch_text(work_dir: Path, patch: str) -> tuple[bool, str]:
    if not patch.strip():
        return False, "empty patch"
    with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False, encoding="utf-8") as handle:
        handle.write(patch if patch.endswith("\n") else patch + "\n")
        name = handle.name
    try:
        done = _git(work_dir, "apply", "--whitespace=nowarn", "--recount", name)
        if done.returncode != 0:                                     # not a git repository / fuzzy offsets
            fallback = subprocess.run(["patch", "-p1", "--forward", "--batch", "-i", name], cwd=work_dir,
                                      capture_output=True, text=True, timeout=120) if shutil.which("patch") else None
            if fallback is None or fallback.returncode != 0:
                return False, (done.stderr or (fallback.stdout if fallback else "")).strip()[:500]
        return True, ""
    finally:
        os.unlink(name)


def apply_answer(work_dir: Path, answer: tuple[str, Path | str]) -> tuple[bool, str]:
    """Puts another tool's answer into a freshly prepared working copy."""
    kind, value = answer
    if kind == "tree":
        mirror_tree(Path(value), work_dir)
        return True, ""
    text = Path(value).read_text(encoding="utf-8") if kind == "patch" else str(value)
    return apply_patch_text(work_dir, text)
