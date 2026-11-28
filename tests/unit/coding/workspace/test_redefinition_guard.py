"""
An edit that writes `class X:` (or a def) a second time in the same scope is refused (redefinition_guard.py via
edit_guard.check_edit). Live 2026-11-17, FACE_TAG: two new methods written as a second `class FaceDetector:` above the
real one, silently lost.
"""

from __future__ import annotations

from engine.coding.workspace.edit_guard import NOT_APPLIED, check_edit
from engine.coding.workspace.redefinition_guard import check

BEFORE = "import cv2\n\n\nclass FaceDetector:\n    def detect(self):\n        return []\n"
LIVE = ("import cv2\n\n\nclass FaceDetector:\n    def _load_opencv_haar(self):\n        pass\n\n\n"
        "class FaceDetector:\n    def detect(self):\n        return []\n")


def test_a_second_class_with_the_same_name_is_refused():
    refusal = check_edit("src/core/face_detector.py", BEFORE, LIVE)
    assert refusal and "Class FaceDetector would be defined 2 times" in refusal and "lines 4, 9" in refusal
    assert "INSIDE the existing class" in refusal and refusal.endswith(NOT_APPLIED)


def test_methods_and_functions_repeated_in_their_scope_are_refused():
    method = BEFORE + "    def detect(self):\n        return [1]\n"
    assert "Method FaceDetector.detect would be defined 2 times" in check("f.py", BEFORE, method)
    function = "def f():\n    return 1\n"
    assert "Function f" in check("f.py", function, function + "\n\ndef f():\n    return 2\n")


def test_what_repeats_a_name_on_purpose_or_was_already_there_goes_through():
    prop = ("class A:\n    @property\n    def x(self):\n        return 1\n\n    @x.setter\n    def x(self, v):\n"
            "        pass\n")
    assert check("a.py", "class A:\n    pass\n", prop) is None                           # property setter
    overloads = ("from typing import overload\n\n@overload\ndef f(x: int) -> int: ...\n@overload\n"
                 "def f(x: str) -> str: ...\ndef f(x):\n    return x\n")
    assert check("a.py", "", overloads) is None
    alternatives = "try:\n    def f():\n        return 1\nexcept Exception:\n    def f():\n        return 2\n"
    assert check("a.py", "", alternatives) is None                                     # only direct bodies count
    assert check_edit("a.py", LIVE, LIVE.replace("return []", "return [0]")) is None   # already twice: editable
    assert check_edit("a.py", None, BEFORE) is None and check_edit("a.txt", BEFORE, LIVE) is None
