"""
The FACE_TAG chat of 2026-11-17 evening (chat 00000000, trace 20261117-190324): "fai il punto della situazione e poi
procedi per finire l'app" after a turn that Plan mode had refused.

  - the closing facts carried the plan refusal's own text ("write the plan (Goal, Files involved, Steps...)"), and the
    note ended "Answer from these facts": qwen3.5:9b wrote a plan with exactly those sections and stopped. A plan
    refusal is now recorded as a fact only, and a request to go on gets "carry the task on now";
  - multi_edit with 3 edits, the 2nd unchanged (old_text == new_text), refused all three: the unchanged one is now
    skipped and said, the others applied.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import coding_close
from engine.agents.modes.plan_mode import PLAN_MODE_REFUSAL
from engine.coding.turn.work_question import facts_note
from tests.unit.coding.test_procedure_fixes import FakeStore
from tests.unit.tools.files.test_coding_tools_v2 import make_context, run


def test_a_plan_refusal_is_a_fact_never_its_instruction(tmp_path):
    loop = SimpleNamespace(_ctx=SimpleNamespace(code_root=tmp_path), modified_files=[],
                           tool_log=[("read_file", True), ("edit_file", False)],
                           tool_outputs=["...", "ERROR: " + PLAN_MODE_REFUSAL.format(name="edit_file")])
    facts = coding_close.facts(loop)
    assert facts[-1] == "- Last failed call: edit_file: refused because the chat was in Plan mode in that turn"
    assert not any("write the plan" in line or "Goal" in line for line in facts)


def test_a_request_to_go_on_gets_the_facts_and_carries_the_task_on():
    store = FakeStore([{"id": "r1", "coding": 1, "status": "error"}],
                      {"r1": {"closing_facts": ["- Tests: never run in this turn"]}})
    services = SimpleNamespace(task_store=store)
    go_on = facts_note(services, "c", act=True)
    question = facts_note(services, "c")
    assert "never run" in go_on and "carry the task on now with the tools" in go_on
    assert "Answer from these facts" not in go_on and "Answer from these facts" in question


def test_an_unchanged_edit_among_others_is_skipped_and_said(services, tmp_path):
    from engine.tools.files.edit import MultiEditTool
    from engine.tools.files.files import ReadFileTool

    target = tmp_path / "f.py"
    target.write_text("a = 1\nb = 2\nc = 3\n")
    context = make_context(services, project_root=tmp_path)
    run(ReadFileTool(), {"path": "f.py"}, context)
    done = run(MultiEditTool(), {"path": "f.py", "edits": [
        {"old_text": "a = 1", "new_text": "a = 10"}, {"old_text": "b = 2", "new_text": "b = 2"},
        {"old_text": "c = 3", "new_text": "c = 30"}]}, context)
    assert done.ok and target.read_text() == "a = 10\nb = 2\nc = 30\n"
    assert "edit 2 skipped" in done.output
    nothing = run(MultiEditTool(), {"path": "f.py", "edits": [
        {"old_text": "a = 10", "new_text": "a = 10"}, {"old_text": "b = 2", "new_text": "b = 2"}]}, context)
    assert not nothing.ok and "identical" in nothing.output and target.read_text() == "a = 10\nb = 2\nc = 30\n"


def test_the_library_frame_that_raised_stays_in_a_compacted_traceback():
    """Live 20:15: '[3 library frames omitted]' hid torch.hub's `repo_owner, repo_name = repo_info.split("/")`."""
    from engine.coding.analysis.output_digest import compact_tracebacks

    lib = "/env/lib/python3.12/site-packages/torch/hub.py"
    trace = ("Traceback (most recent call last):\n"
             '  File "/p/src/core/face_detector.py", line 137, in _initialize_model\n    self.model = torch.hub.load(\n'
             f'  File "{lib}", line 640, in load\n    repo_or_dir = _get_cache_or_reload(repo_or_dir)\n'
             f'  File "{lib}", line 170, in _parse_repo_info\n    repo_owner, repo_name = repo_info.split("/")\n'
             "ValueError: not enough values to unpack (expected 2, got 1)\n\n"
             "During handling of the above exception, another exception occurred:\n\n"
             "Traceback (most recent call last):\n"
             f'  File "{lib}", line 1, in a\n    a()\n'
             '  File "/p/src/core/face_detector.py", line 57, in _load_opencv_haar\n    cv2.CascadeClassifier(\n'
             "AttributeError: module 'cv2' has no attribute 'CascadeClassifier'")
    short = compact_tracebacks(trace)
    assert "[1 library frames omitted]" in short and 'repo_owner, repo_name = repo_info.split("/")' in short
    assert "line 640" not in short and "line 1, in a" not in short          # a library frame calling the project: summarised
    assert short.count("library frames omitted") == 2 and short.endswith("no attribute 'CascadeClassifier'")
