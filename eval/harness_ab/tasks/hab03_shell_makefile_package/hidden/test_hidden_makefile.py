import shutil
import subprocess
import tarfile
from pathlib import Path


def make(*targets, cwd="."):
    return subprocess.run(["make", *targets], cwd=cwd, capture_output=True, text=True, timeout=60)


def copy_project(tmp_path: Path) -> Path:
    target = tmp_path / "project"
    shutil.copytree(".", target, ignore=shutil.ignore_patterns("_hidden", ".git", "dist"))
    return target


def test_dist_archive_layout(tmp_path):
    project = copy_project(tmp_path)
    (project / "src" / "notekit" / "__pycache__").mkdir(exist_ok=True)
    (project / "src" / "notekit" / "__pycache__" / "x.pyc").write_bytes(b"0")
    done = make("dist", cwd=project)
    assert done.returncode == 0, done.stdout + done.stderr
    archive = project / "dist" / "notekit-1.4.2.tar.gz"
    assert archive.is_file()
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert "notekit-1.4.2/README.md" in names
    assert "notekit-1.4.2/src/notekit/store.py" in names
    assert not any("__pycache__" in name for name in names)
    assert all(name.startswith("notekit-1.4.2") for name in names)


def test_default_target_is_dist_and_version_is_read(tmp_path):
    project = copy_project(tmp_path)
    (project / "VERSION").write_text("2.0.0\n")
    assert make(cwd=project).returncode == 0
    assert (project / "dist" / "notekit-2.0.0.tar.gz").is_file()


def test_check_fails_on_a_syntax_error(tmp_path):
    project = copy_project(tmp_path)
    assert make("check", cwd=project).returncode == 0
    (project / "src" / "notekit" / "broken.py").write_text("def broken(:\n")
    assert make("check", cwd=project).returncode != 0


def test_clean(tmp_path):
    project = copy_project(tmp_path)
    assert make("clean", cwd=project).returncode == 0
    assert make("dist", cwd=project).returncode == 0
    assert make("clean", cwd=project).returncode == 0
    assert not (project / "dist").exists()
