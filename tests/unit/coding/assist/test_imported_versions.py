"""A project without declared dependencies gets the installed versions of what it imports, and what is missing
(live 2026-11-06, FACE_TAG: deepface and RetinaFace planned, neither installed)."""

from pathlib import Path

from engine.coding.assist.api_cards import project_python_imports, version_header


def fake_environment(tmp_path: Path) -> str:
    site = tmp_path / "env" / "lib" / "python3.12" / "site-packages"
    dist = site / "opencv_python-5.0.0.93.dist-info"
    dist.mkdir(parents=True)
    (dist / "top_level.txt").write_text("cv2\n")
    numpy = site / "numpy-2.5.3.dist-info"
    numpy.mkdir()
    (numpy / "RECORD").write_text("numpy/__init__.py,sha256=x,1\nnumpy-2.5.3.dist-info/METADATA,,\n")
    (site / "condapkg").mkdir()
    (site / "condapkg" / "__init__.py").write_text("")
    python = tmp_path / "env" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    return str(python)


def test_imports_found_and_missing_are_listed(tmp_path):
    python = fake_environment(tmp_path)
    project = tmp_path / "FACE_TAG"
    (project / "core").mkdir(parents=True)
    (project / "core" / "engine.py").write_text(
        "import os, json\nimport cv2\nimport numpy as np\nfrom deepface import DeepFace\nimport condapkg\n"
        "from core import helpers\nfrom . import local\n")
    (project / ".venv").mkdir()
    (project / ".venv" / "x.py").write_text("import ignored_pkg\n")
    assert project_python_imports(project) == ["cv2", "numpy", "deepface", "condapkg"]
    line = version_header(project, python)
    assert line.startswith("Installed versions: ")
    assert "opencv_python 5.0.0.93 (import cv2)" in line and "numpy 2.5.3" in line and "condapkg" in line
    assert "NOT INSTALLED: deepface" in line


def test_an_empty_project_has_no_line(tmp_path):
    python = fake_environment(tmp_path)
    (tmp_path / "empty").mkdir()
    assert version_header(tmp_path / "empty", python) == ""
