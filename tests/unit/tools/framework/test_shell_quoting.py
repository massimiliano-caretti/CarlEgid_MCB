"""Known folders with spaces written without quotes are quoted before the shell runs them (live 2026-10-23)."""

from __future__ import annotations

import pytest

from engine.tools.framework.shell_quoting import quote_known_paths

FOLDERS = ["/home/me/PYTHON CODE/WEBCAM_FACE_TAGGER", "/home/me/PYTHON CODE/CarlEgid/data", None]


@pytest.mark.parametrize("command, expected", [
    ("cp downloads/x.onnx /home/me/PYTHON CODE/WEBCAM_FACE_TAGGER/models/",
     'cp downloads/x.onnx "/home/me/PYTHON CODE/WEBCAM_FACE_TAGGER/models/"'),
    ("python3 /home/me/PYTHON CODE/CarlEgid/data/a.py && cat /home/me/PYTHON CODE/b.txt",
     'python3 "/home/me/PYTHON CODE/CarlEgid/data/a.py" && cat "/home/me/PYTHON CODE/b.txt"'),
    ("cmd --out=/home/me/PYTHON CODE/out.txt", 'cmd --out="/home/me/PYTHON CODE/out.txt"'),
    ("cp '/home/me/PYTHON CODE/x' /tmp", "cp '/home/me/PYTHON CODE/x' /tmp"),
    ("ls /home/me/PYTHON\\ CODE/", "ls /home/me/PYTHON\\ CODE/"),
    ('echo "/home/me/PYTHON CODE/x"', 'echo "/home/me/PYTHON CODE/x"'),
    ("echo /home/me/PYTHON CODE/$HOME", "echo /home/me/PYTHON CODE/$HOME"),
])
def test_quoting(command, expected):
    assert quote_known_paths(command, FOLDERS)[0] == expected
