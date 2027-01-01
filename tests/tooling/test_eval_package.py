"""
The reproducible evaluation package (scripts/release/eval_package.py, TODO.md LAUNCH PLAN L8.3):
  - from this repository's HEAD: the manifest's fields, every plan of REPRODUCE.md's table in the archive with the
    digest the ledger stores, every file matching its sha256, the scripts the page names and the modules they import
    inside, never data/, CarlEgid_corpo/ or the local settings; the same commit gives the same bytes;
  - from a small repository made here: a dirty tree is refused unless allowed, a private file is refused, the engine
    is not packaged, the requirements digest is the ledger's;
  - model digests: NAME=DIGEST, or `ollama show --modelfile` only with --read-models (never a pull);
  - --verify finds a changed file.
Offline, no model, no engine.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import shutil
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from engine.maintenance.evaluation import ledger, plans
from tests.support.script_folders import add_script_folders

add_script_folders("release")
package = __import__("eval_package")

ROOT = Path(__file__).resolve().parents[2]
needs_git = pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(), reason="no git checkout")
MODELS = {"qwen3:1.7b": "sha256:" + "a" * 64}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("package")
    return package.build(ROOT, "HEAD", out, MODELS, allow_dirty=True)


@needs_git
def test_the_manifest_names_the_commit_plans_requirements_and_models(built):
    manifest, members = package.read_package(built)
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert manifest["commit"] == head and manifest["format"] == 1 and manifest["models"] == MODELS
    assert re.fullmatch(r"\d+\.\d+", manifest["version"]) and built.name == f"eval-package-{manifest['version']}.tar.gz"
    assert {"python", "os", "machine"} <= set(manifest["built_on"])
    assert any(name.endswith(".lock.txt") for name in manifest["requirements"])
    assert re.fullmatch(r"[0-9a-f]{16}", manifest["requirements_digest"])
    assert manifest["files"] == {path: hashlib.sha256(data).hexdigest() for path, data in members.items()}


@needs_git
def test_every_plan_of_the_table_is_inside_with_the_ledger_digest(built):
    manifest, members = package.read_package(built)
    page = members["eval/REPRODUCE.md"].decode("utf-8")
    table = re.findall(r"^\| ([a-z][\w-]*) \|", page, flags=re.MULTILINE)
    assert table and sorted(set(table) - set(manifest["plans"])) == []
    for plan_id, entry in manifest["plans"].items():
        plan = yaml.safe_load(members[entry["file"]])
        assert entry["digest"] == plans.digest(plan) == plans.digest(plans.load(plan_id))


@needs_git
def test_the_scripts_and_their_imports_are_inside_and_nothing_private(built):
    _manifest, members = package.read_package(built)
    for path in ("scripts/bench/run_coding_bench.py", "scripts/bench/coding_bench_turns.py",
                 "scripts/eval/run_comprehension_eval.py", "bench/latency/soak.py",
                 "tests/tooling/test_reproduce_commands.py", "bench/suite_v2", "bench/suite_micro", "bench/rag_qa",
                 "eval/plans"):
        assert any(name == path or name.startswith(path + "/") for name in members), path
    assert [name for name in members if name.startswith(("data/", "CarlEgid_corpo/", "engine/"))
            or name.endswith("settings.local.yaml")] == []


@needs_git
def test_the_same_commit_gives_the_same_bytes(built, tmp_path):
    again = package.build(ROOT, "HEAD", tmp_path, MODELS, allow_dirty=True)
    assert again.read_bytes() == built.read_bytes()
    digest = hashlib.sha256(again.read_bytes()).hexdigest()
    assert (tmp_path / "SHA256SUMS").read_text(encoding="utf-8") == f"{digest}  {again.name}\n"
    assert package.verify(again) == []


@needs_git
def test_verify_finds_a_changed_file(built, tmp_path):
    with tarfile.open(built, "r:gz") as source:
        entries = [(info, source.extractfile(info).read()) for info in source.getmembers() if info.isfile()]
    tampered = tmp_path / "tampered.tar.gz"
    with gzip.open(tampered, "wb") as raw, tarfile.open(fileobj=raw, mode="w") as target:
        for info, data in entries:
            if info.name.endswith("eval/REPRODUCE.md"):
                data += b"\nchanged\n"
                info.size = len(data)
            target.addfile(info, io.BytesIO(data))
    assert package.verify(tampered) == ["changed: eval/REPRODUCE.md"]


# --------------------------------------------------------------------------- a small repository

def _commit(repo: Path, message: str) -> None:
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.invalid"]
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), *identity, "commit", "-q", "-m", message], check=True, capture_output=True)


@pytest.fixture()
def small_repo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    repo = tmp_path / "repo"
    files = {
        "config/VERSION": "G:001.0042\n",
        "requirements/engine.txt": "httpx\n", "requirements/engine.lock.txt": "httpx==0.28.1\n",
        "eval/REPRODUCE.md": "| l6-faults | x | `python scripts/bench/run_x.py` | - |\n",
        "eval/plans/l6-faults.yaml": (ROOT / "eval" / "plans" / "l6-faults.yaml").read_text(encoding="utf-8"),
        "eval/cases.jsonl": "{}\n",
        "bench/suite_micro/m01/task.yaml": "title: t\n",
        "scripts/bench/run_x.py": "import helper_x\nfrom engine.core import thing\n",
        "scripts/bench/helper_x.py": "def f():\n    from scripts.bench import deep_x\n",
        "scripts/bench/deep_x.py": "X = 1\n",
        "scripts/bench/unrelated.py": "Y = 2\n",
        "engine/core/thing.py": "Z = 3\n",
        "data/private.json": "{}\n",
    }
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    _commit(repo, "first")
    return repo


def test_a_small_repository_gives_only_its_sets_and_scripts(small_repo, tmp_path):
    archive = package.build(small_repo, "HEAD", tmp_path / "out", {})
    manifest, members = package.read_package(archive)
    assert archive.name == "eval-package-1.42.tar.gz" and manifest["dirty"] is False and manifest["models"] == {}
    assert sorted(members) == ["bench/suite_micro/m01/task.yaml", "eval/REPRODUCE.md", "eval/cases.jsonl",
                               "eval/plans/l6-faults.yaml", "scripts/bench/deep_x.py", "scripts/bench/helper_x.py",
                               "scripts/bench/run_x.py"]
    expected = ledger.digest_named([("engine.lock.txt", b"httpx==0.28.1\n"), ("engine.txt", b"httpx\n")])
    assert manifest["requirements_digest"] == expected
    assert set(manifest["requirements"]) == {"requirements/engine.txt", "requirements/engine.lock.txt"}


def test_a_dirty_tree_is_refused_unless_allowed(small_repo, tmp_path):
    (small_repo / "eval" / "cases.jsonl").write_text('{"changed": true}\n', encoding="utf-8")
    with pytest.raises(package.PackageError, match="uncommitted"):
        package.build(small_repo, "HEAD", tmp_path / "out", {})
    archive = package.build(small_repo, "HEAD", tmp_path / "out", {}, allow_dirty=True)
    manifest, members = package.read_package(archive)
    assert manifest["dirty"] is True and members["eval/cases.jsonl"] == b"{}\n"      # the commit's file, not the tree's


def test_a_private_file_is_never_packaged(small_repo, tmp_path):
    (small_repo / "eval" / ".env").write_text("TOKEN=x\n", encoding="utf-8")
    _commit(small_repo, "a secret by mistake")
    with pytest.raises(package.PackageError, match="private"):
        package.build(small_repo, "HEAD", tmp_path / "out", {})


def test_model_digests_are_given_or_read_never_pulled():
    assert package.model_digests(["m=sha256:1"], False) == {"m": "sha256:1"}
    with pytest.raises(package.PackageError, match="--read-models"):
        package.model_digests(["m"], False)
    calls = []

    def runner(command, **_kwargs):
        calls.append(command)
        if command[-1] == "missing":
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(returncode=0, stdout=f"FROM /models/blobs/sha256-{'b' * 64}\nPARAMETER x 1\n")

    assert package.model_digests(["m"], True, runner) == {"m": "sha256:" + "b" * 64}
    with pytest.raises(package.PackageError, match="nothing is pulled"):
        package.model_digests(["missing"], True, runner)
    assert all(command[:3] == ["ollama", "show", "--modelfile"] for command in calls)


def test_the_command_line_writes_the_package_and_verifies_it(small_repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(package, "ROOT", small_repo)
    assert package.main(["--out", str(tmp_path / "out"), "--model", "m=sha256:1"]) == 0
    archive = tmp_path / "out" / "eval-package-1.42.tar.gz"
    assert archive.is_file() and package.main(["--verify", str(archive)]) == 0
    assert package.main(["--model", "m"]) == 2 and "--read-models" in capsys.readouterr().err
    manifest, _ = package.read_package(archive)
    assert json.dumps(manifest) and manifest["models"] == {"m": "sha256:1"}
