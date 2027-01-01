"""Model files that do not exist and errors swallowed by name."""

import argparse
import ast
from pathlib import Path

import pytest

from engine.coding.analysis.argparse_text import argparse_problems
from engine.coding.analysis.write_smells import smell_note

LEAF_SCAN = '''
import cv2

def load():
    return cv2.dnn.readNetFromONNX("models/leafnet_resnet50.onnx")

def detect(frame):
    try:
        leaves = cascade.detectMultiScale(frame)
    except Exception as e:
        leaves = []
    return leaves
'''


def test_the_vision_script_mistakes_are_reported(tmp_path):
    path = tmp_path / "core" / "engine.py"
    path.parent.mkdir()
    note = smell_note(path, None, LEAF_SCAN, tmp_path)
    assert note.startswith("WARNING") and "models/leafnet_resnet50.onnx" in note and "broad except" in note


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


# --------------------------------------------------------------------------- #
# argparse texts that raise when the help is printed
# --------------------------------------------------------------------------- #

HELP_TEXTS = ["keep [default: %default]", "50% of the size", "use 100%", "%d files", "a %(default) b", "%%%",
              "keep [default: %(default)s]", "50%% of the size", "%(prog)s", "%(default)5.2f", "%(type)r", "plain", ""]


@pytest.mark.parametrize("text", HELP_TEXTS)
def test_a_help_text_is_named_exactly_when_argparse_cannot_print_it(text):
    parser = argparse.ArgumentParser(prog="tool")
    try:
        parser.add_argument("--keep", type=float, default=7.0, help=text)      # Python 3.14 refuses it here already
        parser.format_help()
        fails = False
    except (ValueError, TypeError):
        fails = True
    code = f"import argparse\nparser = argparse.ArgumentParser()\nparser.add_argument('--keep', help={text!r})\n"
    assert bool(argparse_problems(ast.parse(code))) is fails


def test_the_note_says_what_to_write_and_only_for_the_lines_of_this_write(tmp_path):
    before = "import argparse\np = argparse.ArgumentParser()\np.add_argument('-k', help='[default: %default]')\n"
    after = before + "p.add_argument('-n', help='up to 50% more')\n"
    note = smell_note(tmp_path / "cli.py", before, after, tmp_path)
    assert "cli.py:4" in note and "cli.py:3" not in note and "%(default)s" in note
    assert "--help would crash" in smell_note(tmp_path / "cli.py", None, before, tmp_path)


@pytest.mark.parametrize("code", [
    "from optparse import OptionParser\np = OptionParser()\np.add_option('-k', help='[default: %default]')\n",
    "import click\n@click.command(help='100%')\ndef f(): pass\n",
    "import argparse\np = argparse.ArgumentParser(description='100% sure')\n",          # printed as it is
    "import argparse\np = argparse.ArgumentParser()\np.add_argument('-k', help='%d days' % 5)\n",
    "import argparse\np = argparse.ArgumentParser()\np.add_argument('-k', help=argparse.SUPPRESS)\n",
])
def test_what_argparse_does_not_expand_is_left_alone(code):
    assert argparse_problems(ast.parse(code)) == []
