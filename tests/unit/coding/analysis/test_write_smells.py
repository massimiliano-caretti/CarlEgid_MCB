"""Model files that do not exist and errors swallowed by name (live 2026-11-06, FACE_TAG core/engine.py)."""

from pathlib import Path

from engine.coding.analysis.write_smells import smell_note

FACE_TAG = '''
import cv2

def load():
    return cv2.dnn.readNetFromONNX("models/retinaface_resnet50.onnx")

def detect(frame):
    try:
        faces = cascade.detectMultiScale(frame)
    except Exception as e:
        faces = []
    return faces
'''


def test_the_face_tag_mistakes_are_reported(tmp_path):
    path = tmp_path / "core" / "engine.py"
    path.parent.mkdir()
    note = smell_note(path, None, FACE_TAG, tmp_path)
    assert note.startswith("WARNING") and "models/retinaface_resnet50.onnx" in note and "broad except" in note


def test_existing_files_built_paths_writers_and_deliberate_best_effort_are_left_alone(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "net.onnx").write_bytes(b"")
    text = '''
import os, torch
a = load("models/net.onnx")
b = load(os.path.join(base, "models/x.onnx"))
c = load(base + "/models/x.onnx")
d = load(f"{base}/models/x.onnx")
torch.save(model, "out/model.pt")
name = "yamnet.tflite"
try:
    risky()
except Exception:
    pass
try:
    risky()
except Exception as error:
    log.warning("failed: %s", error)
'''
    assert smell_note(tmp_path / "x.py", None, text, tmp_path) == ""
    assert smell_note(tmp_path / "x.js", None, 'load("models/nope.onnx")', tmp_path) == ""


def test_only_the_lines_of_this_write_are_reported(tmp_path):
    before = 'x = load("models/old.onnx")\n'
    after = before + "y = 1\n"
    assert smell_note(tmp_path / "x.py", before, after, tmp_path) == ""
    assert "new.onnx" in smell_note(tmp_path / "x.py", before, after + 'z = load("models/new.onnx")\n', tmp_path)
