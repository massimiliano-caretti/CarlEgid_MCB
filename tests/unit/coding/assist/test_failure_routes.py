"""Specific tool failures must suggest the actual recovery before generic retry advice."""

import pytest

from engine.coding.assist.next_step import LoopFacts, advise

TOOLS = {"read_file", "edit_file", "write_file", "replace_symbol", "run_python", "run_shell", "run_tests",
         "install_package", "find_files", "download_file"}


@pytest.mark.parametrize("tool", ["write_file", "edit_file", "multi_edit", "replace_symbol"])
def test_unread_file_is_read_even_after_repeated_rejections(tool):
    facts = LoopFacts(tools_available=TOOLS)
    for _ in range(3):
        hint = advise(facts, tool, {"path": "src/core/shape_counter.py"}, False,
                      "ERROR: read the file first with read_file (shape_counter.py): only what has been read can be "
                      "edited")
        assert "read_file src/core/shape_counter.py" in hint and "not applied" in hint
        assert "try run_python" not in hint


def test_numbered_display_indentation_is_not_copied_into_old_text():
    hint = advise(LoopFacts(tools_available=TOOLS), "edit_file", {"path": "shape_counter.py"}, False,
                  "ERROR: text to replace not found. Only whitespace differs from lines 75-97.\n"
                  "Closest lines 75-97 (current content, numbered; copy old_text exactly from here):\n"
                  "   75      def _initialize_model(self):")
    assert "start_line=65" in hint and "replace_symbol" in hint
    assert "display" in hint or "number" in hint


@pytest.mark.parametrize("module", ["src.web.interface", "tests.test_missing", "my_package.submodule"])
def test_a_missing_submodule_is_not_treated_as_a_missing_distribution(module):
    hint = advise(LoopFacts(tools_available=TOOLS), "run_tests", {}, False,
                  f"ModuleNotFoundError: No module named '{module}'")
    assert "install_package" not in hint and "find_files" in hint


def test_a_missing_top_level_library_still_uses_install_package():
    hint = advise(LoopFacts(tools_available=TOOLS), "run_tests", {}, False,
                  "ModuleNotFoundError: No module named 'cv2'")
    assert "install_package ['opencv-python']" in hint


def test_model_weights_are_a_file_to_obtain_not_another_pip_install():
    facts = LoopFacts(tools_available=TOOLS)
    error = "FileNotFoundError: [Errno 2] No such file or directory: 'yolov8n-shapes.pt'"
    for _ in range(2):
        hint = advise(facts, "run_python", {}, False, error)
        assert "yolov8n-shapes.pt" in hint and "model" in hint and "install_package" not in hint
        assert "download_file" in hint or "find_files" in hint


def test_a_timeout_with_network_enabled_is_not_reported_as_a_network_block():
    hint = advise(LoopFacts(tools_available=TOOLS), "run_shell", {"command": "pip install torch"}, False,
                  "Timed out after 300 seconds: process terminated.\n[sandbox task, network on: stopped: time limit]")
    assert "install_package" in hint and "timeout" in hint.lower()
    assert "not" in hint and "network" in hint
