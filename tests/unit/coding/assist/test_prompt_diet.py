"""
agent.prompt_diet (engine/coding/assist/prompt_diet.py, CODE-SPEED; docs/research/2026-12-22-prompt-diet.md):

  - off (the default): the system prompt, the notes, the step back and the pre-fetched failure byte for byte as before
  - the coding system prompt loses the general method that CODING_MODE replaces and keeps its sandbox lines and the
    answer rules; a conversation turn is never touched; the replay's coding_system() builds the same text
  - a note's lines quoted from the step's tool result become one pointer; a short quote, another step's result and
    find_tools' rewritten result are never sources
  - the project root leaves the notes' paths, never inside a URL or a longer path
  - pytest's own frames and warnings summary leave the failure, the project's frames stay
  - the step back lists only the attempts the previous one did not (exact, by the attempts' turn-wide numbers)
  - the notes are dieted once, at the step boundary, before the transcript keeps them
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from engine.agents.loop.prompting import PromptMixin
from engine.agents.prompts.prompts import (ANSWER_RULES, CODING_MODE, CODING_SANDBOX, PromptContext,
                                           build_orchestrator_prompt)
from engine.agents.strategy.attempts import Attempt, AttemptsLog
from engine.coding.analysis.failing_test_prefetch import failure_text
from engine.coding.assist import prompt_diet as D

ROOT = "/home/user/work/projects/demo"
RUN = """Tests (pytest): THERE ARE FAILURES - 0 passed, 1 failed, 0 errors, 0 skipped

[1] tests/test_slug.py::test_accented
AssertionError: assert 'cr-me' == 'creme'
tests/test_slug.py:19: in test_accented
    assert slugify("Crème") == "creme"
E     - creme
E     + cr-me
Target: tests/test_slug.py::test_accented"""
NATIVE = """=================================== FAILURES ===================================
____________________________ test_accented ____________________________
Traceback (most recent call last):
  File "/env/lib/python3.12/site-packages/_pytest/runner.py", line 361, in from_call
    result: TResult | None = func()
                             ^^^^^^
  File "/env/lib/python3.12/site-packages/pluggy/_hooks.py", line 512, in __call__
    return self._hookexec(self.name, self._hookimpls.copy(), kwargs, firstresult)
  File "/home/user/work/projects/demo/tests/test_slug.py", line 19, in test_accented
    assert slugify("Crème") == "creme"
AssertionError: assert 'cr-me' == 'creme'
=============================== warnings summary ===============================
../env/lib/python3.12/site-packages/_pytest/config/__init__.py:1345
  PytestAssertRewriteWarning: Module already imported so cannot be rewritten; anyio

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED tests/test_slug.py::test_accented - AssertionError: assert 'cr-me' == 'creme'
1 failed, 1 warning in 0.06s"""


def _context(**fields):
    return PromptContext(model_name="m", model_has_vision=False, model_has_tools=True, workspace=Path("/w"),
                         computer_access=True, **fields)


# --------------------------------------------------------------------------- system prompt

def test_off_the_coding_prompt_is_as_before_and_on_it_drops_only_the_general_method():
    before = build_orchestrator_prompt(_context(coding_task=True)).stable
    after = build_orchestrator_prompt(_context(coding_task=True, prompt_diet=True)).stable
    assert "## Working method" in before and "## Working method" not in after
    assert CODING_SANDBOX in after and CODING_MODE in after and ANSWER_RULES.split("\n")[0] in after
    assert "network=true" in after and "install_package" in after and "denies a permission" in after
    assert len(before) - len(after) > 600
    assert D.coding_system(before) == after                  # the replay builds what the engine sends


def test_a_conversation_turn_is_never_dieted():
    plain = build_orchestrator_prompt(_context()).stable
    assert build_orchestrator_prompt(_context(prompt_diet=True)).stable == plain
    assert D.coding_system(plain) == plain                     # no coding method: nothing replaced


# --------------------------------------------------------------------------- pure functions

def test_a_quote_of_the_result_above_becomes_one_pointer():
    note = ("[Debugging] The reproduction still fails after your fix:\n" + RUN[20:] +
            "\nYour hypothesis was probably wrong: go back to the hypotheses.")
    out = D.requoted(note, [("run_tests", RUN + "\n\nNext step: read the code")])
    assert out.startswith("[Debugging] The reproduction still fails after your fix:\n[the same ")
    assert "lines as the run_tests result above]" in out and out.endswith("go back to the hypotheses.")
    assert "cr-me" not in out


def test_short_quotes_other_texts_and_rewritten_results_stay():
    short = "[Note] two lines:\nTarget: tests/test_slug.py::test_accented\nE     + cr-me"
    assert D.requoted(short, [("run_tests", RUN)]) == short
    note = "[Debugging]\n" + RUN
    assert D.requoted(note, [("read_file", "something else")]) == note
    assert D.requoted(note, [("find_tools", RUN)]) == note
    assert D.requoted(note, []) == note


def test_the_project_root_leaves_paths_but_not_urls_or_longer_paths():
    text = (f"- edit_file {ROOT.lstrip('/')}/pkg/a.py (f)\n- write_file {ROOT}/tests/t.py\n"
            f"at file://{ROOT}/src/x.js:6:1 and /mnt{ROOT}/b.py; root {ROOT}")
    out = D.relative_paths(text, ROOT)
    assert "- edit_file pkg/a.py (f)" in out and "- write_file tests/t.py" in out
    assert f"file://{ROOT}/src/x.js" in out and f"/mnt{ROOT}/b.py" in out and out.endswith(f"root {ROOT}")
    assert D.relative_paths("/a/b/x.py", "/a/b") == "/a/b/x.py"     # a short root is too generic


def test_pytest_noise_leaves_and_the_project_frames_stay():
    out = D.drop_pytest_noise(NATIVE)
    assert "_pytest/runner.py" not in out and "pluggy" not in out and "PytestAssertRewriteWarning" not in out
    assert "[2 frames inside pytest itself, not shown]" in out
    assert f'File "{ROOT}/tests/test_slug.py", line 19' in out and 'assert slugify("Crème")' in out
    assert "[pytest's warnings summary (4 lines) not shown]" in out
    assert "short test summary info" in out and out.endswith("1 failed, 1 warning in 0.06s")
    assert failure_text(NATIVE) == NATIVE.strip()                       # off: as before
    assert failure_text(NATIVE, quiet=True) == D.drop_pytest_noise(NATIVE.strip())


# --------------------------------------------------------------------------- step back

def _log(*lines: str) -> AttemptsLog:
    log = AttemptsLog()
    for line in lines:
        log._log(Attempt("command", "run_tests", line, False, "AssertionError", 1))
    return log


def test_the_second_step_back_lists_only_what_is_new():
    log = _log("a", "b", "c")
    first = log.step_back_note("1. x", since_previous=True)
    assert first == _log("a", "b", "c").step_back_note("1. x")          # the first note as before
    for line in ("d", "e"):
        log._log(Attempt("command", "run_tests", line, True))
    second = log.step_back_note("1. x", since_previous=True)
    assert "- ... 3 earlier attempts (the last 3 of them listed in the previous step back)" in second
    assert "run_tests a ->" not in second and "- run_tests d -> OK" in second and "- run_tests e -> OK" in second
    third = log.step_back_note("1. x", since_previous=True)
    assert "- nothing new since the previous step back" in third


def test_the_window_and_a_resume_keep_the_count_exact():
    log = _log(*"abcdefghij")                                          # 10 shown
    log.step_back_note(since_previous=True)
    for line in "klm":
        log._log(Attempt("command", "run_tests", line, True))
    text = log.attempts_since_note()
    assert text.splitlines()[0] == "- ... 10 earlier attempts (the last 7 of them listed in the previous step back)"
    assert [ln.split()[2] for ln in text.splitlines()[1:]] == ["k", "l", "m"]
    resumed = AttemptsLog.from_state(log.to_state())
    assert resumed.attempts_since_note() == resumed.attempts_text()   # resumed: all listed again


# --------------------------------------------------------------------------- the loop glue

def _loop(mode: str, outputs=(), names=()):
    agent = SimpleNamespace(prompt_diet=mode)
    return SimpleNamespace(_config=SimpleNamespace(coding=True, model=SimpleNamespace(name="qwen3.5:9b")),
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                           _ctx=SimpleNamespace(project_root=Path(ROOT)), tool_outputs=list(outputs),
                           tool_log=[(n, True) for n in names], _trace=SimpleNamespace(event=lambda *a, **k: None))


def test_off_the_notes_are_untouched_and_on_each_step_sees_only_its_results():
    note = "[Debugging] fails:\n" + RUN + f"\n- edit_file {ROOT}/pkg/a.py"
    off = _loop("off", [RUN], ["run_tests"])
    assert D.notes(off, [note]) == [note] and not D.on(off)
    loop = _loop("on", [RUN], ["run_tests"])
    out = D.notes(loop, [note, "[Other] plain"])
    assert out[0].startswith("[Debugging] fails:\n[the same ") and out[0].endswith("- edit_file pkg/a.py")
    assert out[1] == "[Other] plain"
    assert D.notes(loop, [note])[0] == note.replace(f"{ROOT}/", "")    # the next step: no result of its own


def test_flush_keeps_the_notes_as_the_diet_sends_them():
    kept: list[str] = []
    loop = _loop("on", [RUN], ["run_tests"])
    loop._pending_notes = ["[Debugging] fails:\n" + RUN]
    loop._note_requirements = lambda: None
    loop._transcript = SimpleNamespace(add_step_note=kept.append)
    PromptMixin._flush_notes(loop)
    assert len(kept) == 1 and "[the same " in kept[0] and loop._pending_notes == []
    off = _loop("off")
    off._pending_notes, off._note_requirements = ["[N] x"], (lambda: None)
    off._transcript = SimpleNamespace(add_step_note=kept.append)
    PromptMixin._flush_notes(off)
    assert kept[-1] == "[N] x"


def test_auto_follows_the_size_class(monkeypatch):
    from engine.llm.catalogue import model_profile
    monkeypatch.setattr(model_profile, "profile_of", lambda model, settings=None: SimpleNamespace(
        size_class=model_profile.SMALL if "9b" in model.name else "large"))
    assert D.wanted(SimpleNamespace(prompt_diet="auto"), SimpleNamespace(name="qwen3.5:9b"))
    assert not D.wanted(SimpleNamespace(prompt_diet="auto"), SimpleNamespace(name="big:120b"))
    assert not D.wanted(SimpleNamespace(prompt_diet="off"), SimpleNamespace(name="qwen3.5:9b"))
    assert not D.wanted_for_turn(SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(prompt_diet="on"))),
                                 False, SimpleNamespace(name="qwen3.5:9b"))
