"""
A requirement is marked met only with evidence from something run or checked (plan 2026-12-13 G2.2; bench
2026-12-12 task 10: "met" with invented evidence after a failing script): the request's deterministic checks decide
an unmet requirement on their own, never a met one; the judge's "MET" stands only when the final code was run or
tested after the last change with nothing failing, or the request's checks of that requirement passed
(agent.requirements_met_needs_evidence).
"""

from __future__ import annotations

import asyncio

from engine.agents.modes import requirements as R
from engine.agents.review.evidence_port import TestRun, TurnEvidence
from engine.coding.verification.request_checks import CheckResult, RequestCheck, RENAME, NAMED_TEST


def judge_says_met(prompts=None):
    async def ask(prompt, max_tokens):
        if prompts is not None:
            prompts.append(prompt)
        return "\n".join(f"{n}: MET - I tested it and it works" for n in range(1, 6))
    return ask


def check(text, facts, needs_evidence=True, prompts=None):
    requirements = R.deterministic_requirements(text)
    asyncio.run(R.check_requirements(requirements, facts, judge_says_met(prompts), needs_evidence=needs_evidence))
    return requirements.items


def failing_script():
    return TurnEvidence(edits=2, last_execution_failure={"tool": "run_python", "error": "exit 1"})


def passing_tests():
    return TurnEvidence(edits=2, test_runs=[TestRun(ok=True, passed=4, after_last_edit=True)])


def test_a_met_without_anything_run_stays_unchecked():
    text = "Every returned date must be timezone aware in UTC."
    item, = check(text, R.TurnFacts(changed_files=["tracker/core.py"], evidence=failing_script()))
    assert item.status == R.UNCHECKED and item.method == "model" and "nothing was run" in str(item.evidence)
    item, = check(text, R.TurnFacts(changed_files=["tracker/core.py"], evidence=TurnEvidence(edits=1)))
    assert item.status == R.UNCHECKED
    item, = check(text, R.TurnFacts(changed_files=["tracker/core.py"], evidence=passing_tests()))
    assert item.status == R.MET                                      # the final code was tested: the judge's word
    item, = check(text, R.TurnFacts(changed_files=["tracker/core.py"], evidence=failing_script()),
                  needs_evidence=False)
    assert item.status == R.MET                                      # the setting off: as before


def test_a_failed_request_check_is_unmet_without_the_judge():
    rename = RequestCheck(RENAME, "Customer", "Client")
    facts = R.TurnFacts(changed_files=["crm/client.py"], evidence=passing_tests(),
                        request_checks=[CheckResult(rename, False, "Customer still at README.md:1",
                                                    "the request renames Customer to Client, but Customer is still "
                                                    "used at README.md:1")])
    prompts = []
    item, = check("Rename the class Customer to Client everywhere.", facts, prompts=prompts)
    assert item.status == R.UNMET and item.method == "check" and "README.md:1" in str(item.evidence)
    assert prompts == []                                             # decided without a model question


def test_a_passed_request_check_is_evidence_for_the_judge_not_a_verdict():
    named = RequestCheck(NAMED_TEST, "tests/test_slug.py::test_accented_titles")
    facts = R.TurnFacts(changed_files=["slugkit/core.py"], evidence=failing_script(),
                        request_checks=[CheckResult(named, True, "tests/test_slug.py::test_accented_titles passed in "
                                                                 "a run after the last edit")])
    prompts = []
    item, = check("Make test_accented_titles pass with accented titles.", facts, prompts=prompts)
    assert "(checked: tests/test_slug.py::test_accented_titles passed" in prompts[0]
    assert item.status == R.MET and "checked:" in str(item.evidence)
    unchecked = RequestCheck(NAMED_TEST, "test_accented_titles")
    facts.request_checks = [CheckResult(unchecked, None, "test_accented_titles has not run since the last edit")]
    item, = check("Make test_accented_titles pass with accented titles.", facts)
    assert item.status == R.UNCHECKED                                # a check that could not run is no evidence
