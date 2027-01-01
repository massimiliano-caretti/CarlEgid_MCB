"""
Safe-mode acceptance and resampling (engine/coding/strategies/agentless.py, agentless_checks.py):
  - select() on recorded candidate sets: bench v2/11 (the majority patch left the user-named test failing while a
    minority sample made it pass: the latter wins; with no sample passing it the best is PARTIAL, or nothing with
    agent.agentless_require_named_test) and v2/12 (4 of 4 samples invalid: nothing to select)
  - named_tests / assertion_line helpers
  - the pipeline with a fake model on a slug project: a PARTIAL patch is applied with the partial note (what still
    fails, the fix hint, never "validated"); with the setting on it is rejected and the project is untouched; a full
    fix beats a partial majority; samples the static checks reject are resampled once (the prompt says what was wrong)
"""

from __future__ import annotations

import pytest

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.coding.strategies import agentless as A
from engine.coding.strategies.agentless_checks import assertion_line, named_tests
from tests.unit.agents.loop.test_agentless_and_best_state import make_loop, patch

REQUEST = ("tests/test_slug.py::test_accented_titles fails. The test is correct: fix the code in slugkit so it passes, "
           "without breaking the other tests. Do not modify anything under tests/.")
NAMED = "tests/test_slug.py::test_accented_titles"
SLUG = 'import re\n\n\ndef slugify(text):\n    text = text.lower()\n    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")\n'
TESTS = ('from slugkit.slug import slugify\n\n\ndef test_basic():\n    assert slugify("Hello World") == "hello-world"\n\n\n'
         'def test_accented_titles():\n    assert slugify("Æble Café") == "aeble-cafe"\n')
PARTIAL = patch("    text = text.lower()", '    text = text.lower().replace("é", "e")', "slugkit/slug.py")
FULL = (patch("import re", "import re\nimport unicodedata", "slugkit/slug.py")
        + patch("    text = text.lower()", '    text = text.lower().replace("æ", "ae")\n'
                '    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()', "slugkit/slug.py"))
BROKEN = patch("    text = text.lower()", "    text = text.lower(", "slugkit/slug.py")          # syntax error
LOCALIZATION = SimpleNamespace(ranges=[], files=[SimpleNamespace(path="slugkit/slug.py")], tests=["tests/test_slug.py"],
                               failing_tests=[NAMED], symbols=[])


def make_project(root: Path) -> Path:
    for relative, content in {"pytest.ini": "[pytest]\npythonpath = .\n", "slugkit/__init__.py": "", "slugkit/slug.py": SLUG,
                              "tests/__init__.py": "", "tests/test_slug.py": TESTS}.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(content, encoding="utf-8")
    return root


class SlugModel:
    """Fake side model: no reproduction test (the named test is the criterion), then the scripted patch samples."""

    def __init__(self, samples):
        self.samples = list(samples)
        self.prompts: list[str] = []

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        prompt = str(messages[-1]["content"])
        self.prompts.append(prompt)
        if prompt.startswith("You fix a bug"):
            return {"content": self.samples.pop(0) if self.samples else ""}
        return {"content": ""}


def run_safe_mode(services, tmp_path, samples, name, **settings):
    project = make_project(tmp_path / name)
    fake = SlugModel(samples)
    services.ollama.chat = fake.chat
    services.settings.agent.agentless_mode = "on"
    services.settings.agent.agentless_samples = 2
    for key, value in settings.items():
        setattr(services.settings.agent, key, value)
    loop, _ = make_loop(services, project)
    loop.localization = LOCALIZATION
    result = asyncio.run(A.run_safe_mode(loop, REQUEST))
    return project, loop, fake, result


# --------------------------------------------------------------------------- #
# Recorded sample sets
# --------------------------------------------------------------------------- #

def test_select_on_the_recorded_bench_sample_sets():
    # bench v2/11 (slug, accented titles): the majority patch (an ASCII mapping of é only) left the named test failing;
    # one sample (unicode normalisation + the Æ/ø/ß/Œ mapping) made it pass but was alone
    v2_11 = [
        A.Candidate(1, 0.0, "", problem="syntax error: unexpected EOF while parsing"),
        A.Candidate(2, 0.4, "", normalized="ascii-map", diff="+a\n+b", tests_ran=True, failures=1, passed=1,
                    named_failures=1, named_failure="assert 'ble-caf' == 'aeble-cafe'"),
        A.Candidate(3, 0.7, "", normalized="normalise", diff="+a\n+b\n+c\n+d\n+e", tests_ran=True, failures=1, passed=1,
                    named_failures=0),
        A.Candidate(4, 0.9, "", normalized="ascii-map", diff="+a\n+b", tests_ran=True, failures=1, passed=1,
                    named_failures=1, named_failure="assert 'ble-caf' == 'aeble-cafe'"),
    ]
    A.vote(v2_11)
    assert [c.votes for c in v2_11] == [1, 2, 1, 2]
    assert A.select(v2_11, 1).number == 3                                   # the named test first, before the majority
    only_partial = [c for c in v2_11 if c.number != 3]
    chosen = A.select(only_partial, 1)
    assert chosen.number == 2 and chosen.partial                            # the best patch is PARTIAL...
    assert A.select(only_partial, 1, require_named=True) is None            # ... or nothing when the named test must pass
    # bench v2/12 (monthly recurrence): 4 of 4 samples syntactically invalid
    v2_12 = [A.Candidate(n, 0.0, "", problem="syntax error: invalid syntax") for n in range(1, 5)]
    A.vote(v2_12)
    assert A.select(v2_12, None) is None


def test_named_tests_and_assertion_line(tmp_path):
    root = make_project(tmp_path / "helpers")
    localization = SimpleNamespace(failing_tests=[NAMED, "tests/missing.py::test_x"])
    assert named_tests(localization, REQUEST, root) == [NAMED]                  # only tests whose file exists
    assert named_tests(SimpleNamespace(), REQUEST, root) == [NAMED]             # parsed from the request itself
    assert named_tests(SimpleNamespace(), "Fix the crash in slugify", root) == []
    pytest_output = ("FAILED tests/test_slug.py::test_accented_titles\n>       assert slugify('Æble Café') == 'aeble-cafe'\n"
                     "E       assert 'ble-caf' == 'aeble-cafe'\n")
    assert assertion_line(pytest_output) == "assert 'ble-caf' == 'aeble-cafe'"
    assert assertion_line("[1] tests/test_slug.py::test_accented_titles: AssertionError: assert 'ble' == 'aeble'"
                          ).startswith("[1] tests/test_slug.py::test_accented_titles: AssertionError")
    assert assertion_line("ZeroDivisionError: division by zero") == "ZeroDivisionError: division by zero"
    assert assertion_line("") == ""


# --------------------------------------------------------------------------- #
# The pipeline with a fake model
# --------------------------------------------------------------------------- #

def test_partial_patch_is_applied_and_labelled_partial(services, tmp_path):
    project, loop, fake, result = run_safe_mode(services, tmp_path, [PARTIAL, PARTIAL], "partial",
                                                agentless_require_proof=False)
    assert result is not None and result.applied and result.named == [NAMED]
    assert result.chosen.partial and result.chosen.named_failures == 1 and result.chosen.votes == 2
    assert 'replace("é", "e")' in (project / "slugkit" / "slug.py").read_text()
    note = loop._pending_notes[-1]
    assert note.startswith("[Safe mode: a PARTIAL fix was applied]") and "validated" not in note
    assert f"({NAMED}) STILL FAILS on:" in note and ("assert" in note.lower() or "aeble-cafe" in note)
    assert f"fix what is still wrong until {NAMED} passes" in note and "Do not call the bug fixed" in note
    assert "makes the named test" not in note


def test_required_named_test_rejects_a_partial_patch(services, tmp_path):
    project, loop, fake, result = run_safe_mode(services, tmp_path, [PARTIAL, PARTIAL], "strict",
                                                agentless_require_named_test=True)
    assert result is not None and not result.applied and result.chosen is None
    assert (project / "slugkit" / "slug.py").read_text() == SLUG and not loop.modified_files
    note = loop._pending_notes[-1]
    assert note.startswith("[Safe mode: no validated patch]") and f"the named test {NAMED} still fails on:" in note


def test_a_full_fix_beats_a_partial_one(services, tmp_path):
    project, loop, fake, result = run_safe_mode(services, tmp_path, [PARTIAL, FULL], "full")
    assert result.applied and not result.chosen.partial and result.chosen.number == 2
    assert result.candidates[0].partial and result.candidates[0].named_failures == 1
    assert "unicodedata" in (project / "slugkit" / "slug.py").read_text()
    note = loop._pending_notes[-1]
    assert note.startswith("[Safe mode: a validated fix was applied]") and f"makes the named test {NAMED} pass" in note


def test_invalid_samples_are_resampled_once(services, tmp_path):
    project, loop, fake, result = run_safe_mode(services, tmp_path, [BROKEN, BROKEN, FULL, FULL], "resample")
    assert result.applied and result.resampled == 2 and len(result.candidates) == 4
    assert [c.resample_of for c in result.candidates] == [0, 0, 1, 2]
    assert all(c.problem.startswith("syntax error") for c in result.candidates[:2])
    resample_prompts = [p for p in fake.prompts if "previous attempt was rejected" in p]
    assert len(resample_prompts) == 2 and "syntax error" in resample_prompts[0]
    assert result.chosen.number in (3, 4) and result.chosen.votes == 2 and not result.chosen.partial
    # a resample is never resampled again: two more invalid ones end the pipeline with nothing applied
    project, loop, fake, result = run_safe_mode(services, tmp_path, [BROKEN] * 4, "resample-twice")
    assert not result.applied and len(result.candidates) == 4 and result.resampled == 2
    assert (project / "slugkit" / "slug.py").read_text() == SLUG


def test_differently_indented_patches_are_validated_separately(services, tmp_path):
    # review 2026-10-29: the twin key ignored whitespace, so B inherited A's results without being tested
    inner = patch("    text = text.lower()", '    text = text.lower()\n    if "zzz" in text:\n'
                  '        text = text.replace("é", "e")\n        text = text.upper()', "slugkit/slug.py")
    outer = patch("    text = text.lower()", '    text = text.lower()\n    if "zzz" in text:\n'
                  '        text = text.replace("é", "e")\n    text = text.upper()', "slugkit/slug.py")
    project, loop, fake, result = run_safe_mode(services, tmp_path, [inner, outer], "indent")
    first, second = result.candidates[:2]
    assert first.normalized == second.normalized and first.diff != second.diff
    assert first.failures == 1 and second.failures == 2               # the upper() outside the `if` breaks test_basic


def test_a_file_edited_during_the_run_is_not_overwritten(services, tmp_path):
    # review 2026-10-29: the chosen patch replaced the whole file, losing an edit made after the snapshot
    edited = SLUG + "\n\nEXTRA = 1\n"
    project = make_project(tmp_path / "edited")

    class EditingModel(SlugModel):
        async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
            if str(messages[-1]["content"]).startswith("You fix a bug") and len(self.samples) == 1:
                (project / "slugkit" / "slug.py").write_text(edited, encoding="utf-8")
            return await super().chat(model, messages, tools, think, options, **kwargs)

    services.ollama.chat = EditingModel([FULL, FULL]).chat
    services.settings.agent.agentless_mode = "on"
    services.settings.agent.agentless_samples = 2
    loop, _ = make_loop(services, project)
    loop.localization = LOCALIZATION
    result = asyncio.run(A.run_safe_mode(loop, REQUEST))
    assert result.chosen is not None and not result.applied and "changed after" in result.reason
    assert (project / "slugkit" / "slug.py").read_text() == edited


@pytest.mark.parametrize("request_text, skipped", [
    ("Le funzioni di src/validate.js non hanno test. Scrivi una suite completa con node:test che ne fissi il "
     "comportamento: casi validi, casi limite e tutti i messaggi di errore.", True),      # bench 14: 189 s of samples
    ("Refactor shapes/ so the failing validation lives in one place", True),
    ("Fix the crash and add a test for it", False),
    ("Il test tests/test_recurrence.py::test_monthly fallisce: correggi il codice", False),
    ("tests/test_slug.py::test_accented fails. The test is correct: fix slugkit", False),
])
def test_safe_mode_is_for_fixes(request_text, skipped):
    from engine.coding.strategies.agentless import not_a_fix
    assert not_a_fix(request_text) is skipped


# --------------------------------------------------------------------------- #
# agent.agentless_require_proof (docs/research/2026-12-24-coding-failure-analysis.md: v2/02, 5 of 5 arms)
# --------------------------------------------------------------------------- #

UNNAMED = "slugify has a bug: accented titles get a wrong slug (Æble Café should become aeble-cafe). Fix it."
PASSING_TESTS = 'from slugkit.slug import slugify\n\n\ndef test_basic():\n    assert slugify("Hello World") == "hello-world"\n'


def run_unnamed(services, tmp_path, samples, name, tests=PASSING_TESTS, **settings):
    """No test named, no reproduction test (the fake model writes none): only the related tests can prove a patch."""
    project = make_project(tmp_path / name)
    (project / "tests" / "test_slug.py").write_text(tests, encoding="utf-8")
    fake = SlugModel(samples)
    services.ollama.chat = fake.chat
    services.settings.agent.agentless_mode = "on"
    services.settings.agent.agentless_samples = 2
    for key, value in settings.items():
        setattr(services.settings.agent, key, value)
    loop, _ = make_loop(services, project)
    loop.localization = SimpleNamespace(ranges=[], files=[SimpleNamespace(path="slugkit/slug.py")],
                                        tests=["tests/test_slug.py"], failing_tests=[], symbols=[])
    return project, loop, fake, asyncio.run(A.run_safe_mode(loop, UNNAMED))


def test_without_proof_a_patch_that_breaks_nothing_is_called_unproven(services, tmp_path):
    # setting off: the patch is applied, but its related tests passed before it too
    project, loop, fake, result = run_unnamed(services, tmp_path, [FULL, FULL], "unproven-off",
                                              agentless_require_proof=False)
    assert result.applied and not result.repro and not result.named
    assert loop._pending_notes[-1].startswith("[Safe mode: an UNPROVEN change was applied]")


def test_required_proof_stops_before_sampling_when_no_test_fails(services, tmp_path):
    project, loop, fake, result = run_unnamed(services, tmp_path, [FULL, FULL], "unproven-on",
                                              agentless_require_proof=True)
    assert result is not None and not result.applied and not result.candidates
    assert not any(prompt.startswith("You fix a bug") for prompt in fake.prompts)      # no patch sampled
    assert (project / "slugkit" / "slug.py").read_text() == SLUG and not loop.modified_files
    note = loop._pending_notes[-1]
    assert note.startswith("[Safe mode: stopped before sampling] No test fails now") and "validated" not in note


def test_required_proof_applies_a_patch_that_makes_a_failing_related_test_pass(services, tmp_path):
    project, loop, fake, result = run_unnamed(services, tmp_path, [FULL, FULL], "proven", tests=TESTS,
                                              agentless_require_proof=True)
    assert result.applied and "unicodedata" in (project / "slugkit" / "slug.py").read_text()
    project, loop, fake, result = run_unnamed(services, tmp_path, [PARTIAL, PARTIAL], "not-proven", tests=TESTS,
                                              agentless_require_proof=True)
    assert not result.applied and result.chosen is None and len(result.candidates) == 2
    assert "no sample makes a test that fails now pass" in result.reason
    assert (project / "slugkit" / "slug.py").read_text() == SLUG


def test_proof_helpers():
    from engine.coding.strategies.agentless_checks import proof_wanted, provable, proven
    assert not proof_wanted(SimpleNamespace()) and proof_wanted(SimpleNamespace(agentless_require_proof=True))
    assert proof_wanted(SimpleNamespace(agentless_require_proof="on"))
    assert not provable("", [], None) and not provable("", [], 0)
    assert provable("tests/test_repro.py", [], None) and provable("", [NAMED], None) and provable("", [], 2)
    unknown = A.Candidate(1, 0.0, "", repro_passed=None, tests_ran=True, failures=0)
    assert proven(unknown, "tests/test_repro.py", [], None) and not proven(unknown, "", [], None)
    assert proven(A.Candidate(2, 0.0, "", named_failures=0, named_proven=True), "", [NAMED], None)
    assert not proven(A.Candidate(3, 0.0, "", named_failures=0, named_proven=False), "", [NAMED], None)
    assert proven(A.Candidate(4, 0.0, "", tests_ran=True, failures=1), "", [], 2)
    assert not proven(A.Candidate(5, 0.0, "", tests_ran=True, failures=2), "", [], 2)
