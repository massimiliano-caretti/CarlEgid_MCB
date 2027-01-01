"""
Independent reviewer: a fresh-context sub-agent that did NOT write the code.

Input: the user's request, the plan (if any), the intended-behaviour spec of a bug fix (if inferred), the diff of
the turn (restore points) and the test evidence, plus the project facts a fresh context lacks (brief_context): the
project root, the exact test command the turn used, the file holding the whole diff, and the Conventions section of
the project's knowledge file (capped) as the yardstick for "not in the project's style".
Tools: read-only code tools + run_tests (once per review with agent.review_single_test_run: the brief says the test
evidence is current, a second call is answered without running). A run_tests on a target that does not exist is
answered with the project's test files instead of running, and that step is given back to the reviewer
(AgentLoop.refund_step; at most agent.review_target_corrections times): the logged reviews spent most of their steps
on failing targets. Instructions modelled on a strict code review: does the diff do what was asked and only that,
regressions, edge cases, error handling, leftover debug code, unrelated changes, security; with
agent.review_maintainability also maintainability (duplicated logic, dead code, naming inconsistent with the file,
comment noise) as low, never-blocking findings. Every finding cites evidence (file:line or a test id) and a severity;
no formatting nitpicks.
Output: JSON findings, validated (findings.py) and repaired on bad JSON; one follow-up asks for valid JSON
when nothing could be read.

Model: the resident model of the turn by default (no swap), with its own sampling and seed. A model configured
for the reviewer (agent.specialists.reviewer.model) is used only when it fits next to the loaded one
(engine/llm/residency/residency.py). The sub-agent loop is the one of the specialists (specialist_runner.py).
"""

from __future__ import annotations

import fnmatch
import logging
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from engine.agents.review.evidence_port import TurnEvidence
from engine.agents.review.findings import Finding, ParsedReview, parse_review
from engine.core.i18n import msg
from engine.core.service_views import ModelAccess
from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

REVIEWER_LABEL = "reviewer"
REVIEW_TOOLS = ("read_file", "search_code", "find_files", "file_outline", "code_navigation", "list_directory",
                "git_diff", "run_tests")
REVIEW_OPTIONS = {"temperature": 0.2, "top_p": 0.9}
MAX_DIFF_CHARS = 9000
MAX_REQUEST_CHARS = 3000
MAX_PLAN_CHARS = 2000
MAX_SPEC_CHARS = 1500
MAX_CONVENTIONS_CHARS = 400         # the Conventions section of the knowledge file in the brief
DIFF_FILE = "review_diff.patch"     # the whole diff of the turn, in the chat workspace's scripts/ (brief_context)
# run_tests of the reviewer on a target that does not exist (target_checked): answered, not run, the step given back
DEFAULT_TARGET_CORRECTIONS = 2
TEST_FILE_PATTERNS = ("test_*.py", "*_test.py", "*.test.js", "*.test.mjs", "*.test.cjs", "*.test.ts", "*.test.tsx",
                      "*.spec.js", "*.spec.ts", "*_test.go", "*Test.java", "*_spec.rb")
PATH_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".rb", ".php", ".cs"}
MAX_TARGETS_LISTED = 12
MAX_TARGET_SCAN = 5000              # files looked at for the listing, at most (large projects)

# Placeholders of reviewer_role(): the maintainability category only with agent.review_maintainability
MAINTAINABILITY_ITEM = ("   - maintainability (low severity only): duplicated logic, dead code, a name inconsistent with the "
                        "surrounding file, comment noise\n")
MAINTAINABILITY_EXCEPTION = (" (maintainability findings are the exception: low severity, with evidence, never "
                             "formatting)")
REVIEWER_ROLE = """You are a strict, independent code reviewer. You did NOT write this code: another agent did.
You review its changes for the user's request before they are delivered. You may read the code and run the tests;
you must NOT change any file.

Review method:
1. Read the request and the diff. Open the changed files (read_file) when the diff is not enough to judge.
2. Check, with evidence:
   - does the diff do what was asked, completely, and ONLY that? (missing parts, unrequested changes)
   - regressions: callers of changed functions, changed signatures or behaviour (search_code / code_navigation)
   - edge cases named or implied by the request (empty input, None, zero, boundaries, errors)
   - error handling: swallowed exceptions, missing checks, resources not closed
   - leftover debug code (print, breakpoints, commented-out code, TODO/placeholder, NotImplementedError)
   - unrelated changes to other files or code
   - security: injection, unsafe eval/exec/shell, secrets in code, path traversal
{maintainability_item}3. Run run_tests when the evidence below does not already show the final state of the tests.
Rules: report only real problems you can point to. Every finding MUST cite evidence: a location "path:line"
(of the CURRENT file) or a test id ("tests/test_x.py::test_y"). No style, naming or formatting remarks{maintainability_exception}.
Severity: high = wrong result, crash, data loss, security hole, request not satisfied; medium = a real bug in a
plausible case or a missing part of the request; low = minor robustness issue worth mentioning.

Your FINAL answer is ONLY this JSON (no other text):
{"summary": "one sentence", "findings": [{"severity": "high|medium|low", "category": "correctness|regression|edge_case|error_handling|debug_code|unrelated_change|security|incomplete{maintainability_category}", "message": "what is wrong and why", "evidence": "path/file.py:42"}]}
No problems: {"summary": "...", "findings": []}"""


def reviewer_role(maintainability: bool = True) -> str:
    """The reviewer's system prompt; maintainability=False leaves the category out (correctness-only review)."""
    return (REVIEWER_ROLE.replace("{maintainability_item}", MAINTAINABILITY_ITEM if maintainability else "")
            .replace("{maintainability_exception}", MAINTAINABILITY_EXCEPTION if maintainability else "")
            .replace("{maintainability_category}", "|maintainability" if maintainability else ""))


def maintainability_enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "review_maintainability", True))

# agent.review_single_test_run: the logged reviews called run_tests 5-7 times (varying or empty arguments) until the
# step limit, without a verdict. The brief says the evidence is current, and run_tests runs once per review
SINGLE_TEST_RUN_NOTE = ("The test evidence above is the CURRENT state of the tests: rely on it. Call run_tests at most "
                        "ONCE, only when no test run came after the last change; then give your JSON verdict.")
REPEATED_TEST_RUN = ("run_tests already ran in this review (its result is above): it is not run again. Do not call it "
                     "again: give your JSON verdict now.")


def single_test_run(tool):
    """A copy of the run_tests tool that runs once per review; later calls get REPEATED_TEST_RUN (never re-run)."""
    import copy

    from engine.tools.framework.base import ToolResult

    clone = copy.copy(tool)
    original = tool.run
    ran: list[bool] = []

    async def run_once(arguments: dict, context):
        if ran:
            return ToolResult(REPEATED_TEST_RUN)
        ran.append(True)
        return await original(arguments, context)

    clone.run = run_once
    return clone


JSON_FOLLOW_UP = ("[Your last answer was not valid JSON] Answer again with ONLY the JSON object "
                  '{"summary": "...", "findings": [...]} as described, nothing else. Do not call tools.')


@dataclass
class ReviewInputs:
    request: str
    diff: str
    plan: str = ""
    evidence: TurnEvidence | None = None
    answer: str = ""                     # final answer of the main agent (its claims are checked elsewhere)
    spec: str = ""                       # intended behaviour inferred before a bug fix (engine/coding/analysis/spec_inference.py)
    checks: list = field(default_factory=list)   # project review checks (checks.py); [] = the task as before
    focus: str = ""                      # one reviewer of a review on demand (correctness, security...); "" = as before
    guidelines: list = field(default_factory=list)   # "Review guidelines" of CarlEgid.md / AGENTS.md (checks.py)
    # Project facts of the turn (brief_context); each "" = the line is left out and the task reads as before
    project_root: str = ""               # root of the relative paths
    test_command: str = ""               # the exact command the turn's test runs used (evidence.test_command)
    diff_path: str = ""                  # file with the whole diff of the turn (the one above may be cut)
    conventions: str = ""                # project conventions, capped (reviewer_conventions)
    conventions_source: str = "knowledge"    # knowledge (the confirmed file) | detected (conventions_digest.py)


@dataclass
class ReviewResult:
    findings: list[Finding] = field(default_factory=list)
    summary: str = ""
    ran: bool = False
    readable: bool = True
    error: str = ""
    seconds: float = 0.0
    model: str = ""
    steps: int = 0

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.blocking]

    @property
    def reported(self) -> list[Finding]:
        return [f for f in self.findings if not f.blocking]


class ReviewSession(Protocol):
    """A reviewer conversation: start with the task, optionally follow up (same context)."""
    model_name: str

    async def start(self, task: str) -> str: ...

    async def follow_up(self, note: str) -> str: ...


SessionFactory = Callable[[int], Awaitable[ReviewSession]]


def evidence_text(evidence: TurnEvidence | None) -> str:
    """Compact description of the test evidence for the reviewer."""
    if evidence is None:
        return "(no evidence recorded)"
    lines = [f"- files edited in the turn: {evidence.edits} edit(s)"]
    if not evidence.test_runs:
        lines.append("- tests: NOT run in this turn" + (" (the project has no recognized tests)"
                                                         if evidence.tests_available is False else ""))
    for index, run in enumerate(evidence.test_runs[-4:], 1):
        state = "passed" if run.ok else f"FAILED ({run.failures})"
        when = "after the last change" if run.after_last_edit else "BEFORE later changes"
        lines.append(f"- test run {index} ({run.source}, {when}): {run.passed} passed, {state}"
                     + (f"; failing: {', '.join(run.failing[:5])}" if run.failing else ""))
    if evidence.baseline_failures:
        lines.append(f"- failing before the turn (pre-existing): {', '.join(evidence.baseline_failures[:6])}")
    if evidence.regressions:
        lines.append(f"- REGRESSIONS (passed before, fail now): {', '.join(evidence.regressions[:6])}")
    if evidence.uncovered:
        lines.append(f"- changed lines no test executed: {', '.join(evidence.uncovered[:6])}")
    if evidence.flaky:
        lines.append(f"- flaky tests: {', '.join(evidence.flaky[:6])}")
    for item in evidence.red_green[:6]:
        lines.append(f"- new test {item.get('test')}: {item.get('status')}")
    if evidence.executions_after_edit:
        lines.append(f"- code executed after the last change: {', '.join(sorted(set(evidence.executions_after_edit)))}")
    return "\n".join(lines)


def project_section(inputs: ReviewInputs) -> str:
    """The project facts of the brief ("" when none is known: the task as before)."""
    lines = []
    if inputs.project_root.strip():
        lines.append(f"- Project root: {inputs.project_root.strip()} (the paths below are relative to it)")
    if inputs.test_command.strip():
        lines.append(f"- Test command of this turn: `{inputs.test_command.strip()}` (what run_tests runs; a target must "
                     "be an existing test file, folder or test id of the project)")
    if inputs.diff_path.strip():
        lines.append(f"- The whole diff of the turn is in {inputs.diff_path.strip()} (read_file it when the diff below is cut)")
    return "## Project\n" + "\n".join(lines) if lines else ""


CONVENTION_LABELS = {"knowledge": "[from the knowledge file, confirmed by the user]",
                     "detected": "[detected on sample files of the project]"}


def conventions_section(conventions: str, source: str = "knowledge") -> str:
    """The project's conventions as the yardstick for 'not in the project's style' ("" without any)."""
    text = conventions.strip()[:MAX_CONVENTIONS_CHARS].rstrip()
    if not text:
        return ""
    return (f"## Project conventions {CONVENTION_LABELS.get(source, CONVENTION_LABELS['knowledge'])}\n" + text +
            "\nJudge the changes against them: a change that ignores one is a finding (low severity unless it causes a bug).")


def review_task(inputs: ReviewInputs) -> str:
    """The task message of the reviewer (its whole context: it never saw the conversation)."""
    parts = [f"## User's request\n{inputs.request.strip()[:MAX_REQUEST_CHARS]}"]
    project = project_section(inputs)
    if project:
        parts.append(project)
    if inputs.plan.strip():
        parts.append(f"## Plan the agent followed\n{inputs.plan.strip()[:MAX_PLAN_CHARS]}")
    if inputs.spec.strip():
        parts.append("## Intended behaviour (inferred before the fix from docstrings, tests, the issue and callers)\n"
                     f"{inputs.spec.strip()[:MAX_SPEC_CHARS]}\nUse it as the yardstick: a change that does not satisfy "
                     "a point is a finding (unless the code or the tests prove the point wrong).")
    diff = inputs.diff.strip()
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS] + "\n... (diff cut: read the files for the rest)"
    parts.append(f"## Changes of this turn (unified diff)\n```diff\n{diff}\n```")
    parts.append(f"## Test evidence\n{evidence_text(inputs.evidence)}")
    if inputs.checks:
        from engine.agents.review.checks import checks_section
        parts.append(checks_section(inputs.checks))
    if inputs.guidelines:
        from engine.agents.review.checks import guidelines_section
        parts.append(guidelines_section(inputs.guidelines))
    conventions = conventions_section(inputs.conventions, inputs.conventions_source)
    if conventions:
        parts.append(conventions)
    if inputs.focus.strip():
        parts.append(f"## Focus of this review\n{inputs.focus.strip()}")
    parts.append("Review these changes now. Final answer: ONLY the JSON object.")
    return "\n\n".join(parts)


# --------------------------------------------------------------------------- #
# Project facts of the brief (coordinator.py fills ReviewInputs with them)
# --------------------------------------------------------------------------- #

def _whole_lines(body: str, max_chars: int, skip: tuple[str, ...] = ()) -> str:
    """The non-empty lines of body, whole, within max_chars (titles and placeholders named in `skip` left out)."""
    kept, used = [], 0
    for line in body.splitlines():
        if not line.strip() or line.strip() in skip:
            continue
        if used + len(line) + 1 > max_chars:
            break
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept)


def reviewer_conventions(root, settings: Any = None, max_chars: int = MAX_CONVENTIONS_CHARS) -> tuple[str, str]:
    """
    (conventions, source) for the brief: the Conventions section of the project's knowledge file
    (.carlegid/knowledge.md or the CarlEgid.md section; source "knowledge"), else, with agent.conventions_digest on,
    the conventions detected on the project's sample files (engine/coding/knowledge/conventions_digest.py, cached;
    source "detected"). Whole lines within max_chars; ("", "") without a project or anything to say. Never raises.
    """
    if root is None or max_chars <= 0:
        return "", ""
    agent = getattr(settings, "agent", None)
    try:
        from engine.coding.knowledge.base import EMPTY_ENTRY, knowledge_location, parse_sections, read_knowledge

        location = knowledge_location(Path(root), str(getattr(agent, "knowledge_location", "file") or "file"))
        body = _whole_lines(parse_sections(read_knowledge(Path(root), location)).get("Conventions", ""), max_chars,
                            (EMPTY_ENTRY,))
        if body:
            return body, "knowledge"
        if not bool(getattr(agent, "conventions_digest", True)):
            return "", ""                                     # the setting off: today's brief, byte for byte
        from engine.coding.knowledge.conventions_digest import DIGEST_TITLE, conventions_digest

        detected = _whole_lines(conventions_digest(Path(root)), max_chars, (DIGEST_TITLE,))
        return (detected, "detected") if detected else ("", "")
    except Exception as exc:                                  # a help: the brief does without
        logger.debug("Conventions of %s not read for the reviewer: %s", root, exc)
        return "", ""


def write_diff_file(context, diff: str) -> str:
    """The turn's diff written where the reviewer can read_file it (the chat workspace's scripts/); "" when it cannot."""
    if not diff:
        return ""
    try:
        path = Path(context.workspace) / "scripts" / DIFF_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(diff, encoding="utf-8")
        return str(path)
    except Exception as exc:                                  # no workspace (tests, API callers): the brief does without
        logger.debug("Review diff not written: %s", exc)
        return ""


def brief_context(context, evidence: TurnEvidence | None, diff: str, settings: Any = None) -> dict:
    """The project_root / test_command / diff_path / conventions of ReviewInputs for this turn. Never raises."""
    root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    conventions, source = reviewer_conventions(root, settings)
    return {"project_root": str(root) if root else "",
            "test_command": str(getattr(evidence, "test_command", "") or ""),
            "diff_path": write_diff_file(context, diff),
            "conventions": conventions, "conventions_source": source or "knowledge"}


# --------------------------------------------------------------------------- #
# run_tests on a target that does not exist: answered, not run, the step given back
# --------------------------------------------------------------------------- #

def project_test_files(root: Path, limit: int = MAX_TARGETS_LISTED) -> list[str]:
    """Test files of the project (relative, sorted; dependency, build and hidden folders are never entered)."""
    from engine.coding.workspace.paths import IGNORED_DIRS

    found: list[str] = []
    scanned = 0
    for folder, subdirs, names in foreign_dirs.walk(root):
        subdirs[:] = sorted(d for d in subdirs if d not in IGNORED_DIRS and not d.startswith("."))
        for name in names:
            scanned += 1
            if any(fnmatch.fnmatch(name, pattern) for pattern in TEST_FILE_PATTERNS):
                found.append((Path(folder) / name).relative_to(root).as_posix())
        if scanned >= MAX_TARGET_SCAN:
            break
    return sorted(found, key=lambda path: (path.count("/"), path))[:limit]


def missing_target(target: str, root: Path) -> bool:
    """
    True when the path part of a run_tests target (before "::") looks like a file or folder and does not exist under
    the root (or at its absolute location). Names that are not paths (a cargo filter, a Go pattern, a glob) are never
    judged: the test runner decides.
    """
    path_part = (target or "").split("::", 1)[0].strip()
    if not path_part or path_part == "." or "..." in path_part or any(char in path_part for char in "*?["):
        return False
    if "/" not in path_part and "\\" not in path_part and Path(path_part).suffix.lower() not in PATH_SUFFIXES:
        return False
    candidate = Path(path_part)
    try:
        return not (candidate if candidate.is_absolute() else Path(root) / candidate).exists()
    except OSError:
        return False


def target_checked(tool, session: "AgentReviewSession"):
    """
    A copy of run_tests that answers a target that does not exist with the project's test files, without running
    anything; the review session gives the step back (session.correct_target, bounded). Composed over single_test_run:
    a wrong target never uses up the single run either.
    """
    import copy

    from engine.tools.framework.base import ToolResult

    clone = copy.copy(tool)
    original = tool.run

    async def run(arguments: dict, context):
        target = str((arguments or {}).get("target") or "").strip()
        root = Path(getattr(context, "code_root", None) or ".")
        if target and missing_target(target, root) and session.correct_target():
            listed = ", ".join(project_test_files(root)) or "none found"
            return ToolResult.failure(
                f"the target {target!r} does not exist in the project ({root}): nothing was run and this call did not "
                f"use a review step. Test files of the project: {listed}. Call run_tests again with one of them "
                "(a file, or file::test_name), or without a target for the whole suite.")
        return await original(arguments, context)

    clone.run = run
    return clone


class IndependentReviewer:
    def __init__(self, session_factory: SessionFactory, maintainability: bool = True):
        self._factory = session_factory
        self._maintainability = maintainability       # agent.review_maintainability: keep such findings (low)

    async def review(self, inputs: ReviewInputs, steps: int) -> ReviewResult:
        started = time.monotonic()
        result = ReviewResult(ran=True, steps=steps)
        try:
            session = await self._factory(steps)
            result.model = getattr(session, "model_name", "")
            text = await session.start(review_task(inputs))
            defaults = None
            if inputs.checks:
                from engine.agents.review.checks import severity_defaults
                defaults = severity_defaults(inputs.checks)
            parsed: ParsedReview = parse_review(text, severity_defaults=defaults, maintainability=self._maintainability)
            if not parsed.readable:
                logger.info("Reviewer answer is not JSON: asking once more")
                parsed = parse_review(await session.follow_up(JSON_FOLLOW_UP), severity_defaults=defaults,
                                      maintainability=self._maintainability)
        except Exception as exc:                     # the review is an extra: never breaks the turn
            logger.warning("Independent review failed: %s", exc)
            result.error = f"{type(exc).__name__}: {exc}"
            result.readable = False
            result.seconds = time.monotonic() - started
            return result
        result.findings, result.summary, result.readable = parsed.findings, parsed.summary, parsed.readable
        if parsed.dropped:                           # never silent: how many the parser discarded, and why it may
            logger.info("Independent review: %d finding(s) dropped (no file:line or test id, style, or no severity)",
                        parsed.dropped)
        if not parsed.readable:
            result.error = msg("The reviewer did not answer with readable findings")
        result.seconds = time.monotonic() - started
        return result


# --------------------------------------------------------------------------- #
# Default session: a specialist-style agent loop on the resident model
# --------------------------------------------------------------------------- #

async def choose_review_model(context):
    """
    The resident model of the turn (no swap), unless a reviewer model is configured AND fits next to it.
    Returns a ModelInfo with tool support, or None.
    """
    services: ModelAccess = context.services
    configured = (getattr(services.settings.agent, "specialists", {}) or {}).get(REVIEWER_LABEL, {}) or {}
    name = str(configured.get("model") or "")
    residency = getattr(services, "residency", None)
    if name and name != context.model_name:
        try:
            fits = residency is None or await residency.fits_alongside(name)
        except Exception:
            fits = False
        model = await services.models.get(name) if fits else None
        if model is not None and model.has_tools:
            return model
    return await services.models.get(context.model_name)


class AgentReviewSession:
    """Fresh-context agent loop (EphemeralTranscript) with only the review tools, labelled 'reviewer'."""

    def __init__(self, context, model, steps: int, seed: int | None = None, tools: tuple[str, ...] = REVIEW_TOOLS,
                 role: str = ""):
        self._tools = tools                 # REVIEW_TOOLS, or fewer under the project checks' allowlists
        self._role = role                   # "" = the reviewer's; adversarial.py's verifiers give their own
        self._context = context
        self._model = model
        self._steps = steps
        self._seed = seed if seed is not None else random.randint(1, 2**31 - 1)
        self._loop = None
        self._task = ""                     # shown in the list of the running sub-agents
        self._corrections = 0               # run_tests targets that did not exist, answered without a step (bounded)
        self.model_name = model.name

    def _agent_setting(self, name: str, default):
        return getattr(getattr(getattr(self._context.services, "settings", None), "agent", None), name, default)

    def _target_corrections(self) -> int:
        """agent.review_target_corrections: wrong run_tests targets answered without a step, per review (0 = never)."""
        try:
            return max(0, int(self._agent_setting("review_target_corrections", DEFAULT_TARGET_CORRECTIONS)))
        except (TypeError, ValueError):
            return DEFAULT_TARGET_CORRECTIONS

    def correct_target(self) -> bool:
        """One more run_tests target correction: the step is given back to the review (agent.review_target_corrections)."""
        if self._corrections >= self._target_corrections():
            return False
        self._corrections += 1
        if self._loop is not None:
            self._loop.refund_step()
        return True

    def _build_loop(self, task: str):
        from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
        from engine.agents.prompts.prompts import PromptParts, specialist_dynamic_note
        from engine.agents.runs.transcripts import EphemeralTranscript
        from engine.tools.framework.base import ToolContext

        context, services = self._context, self._context.services
        tools = services.tools.select(list(self._tools), computer_access=context.computer_access)
        if self._single_test_run():
            tools = [single_test_run(tool) if tool.name == "run_tests" else tool for tool in tools]
        if self._target_corrections() > 0:                  # 0 = the tool as it is, as before
            tools = [target_checked(tool, self) if tool.name == "run_tests" else tool for tool in tools]
        role = self._role or reviewer_role(maintainability_enabled(getattr(services, "settings", None)))
        sub_context = ToolContext(
            conversation_id=context.conversation_id, model_name=self._model.name, services=services,
            emit=context.emit, computer_access=context.computer_access, agent_label=REVIEWER_LABEL,
            user_id=context.user_id, restricted=context.restricted, project_root=context.project_root,
            plan_mode=context.plan_mode,
        )
        sub_context.effort = getattr(context, "effort", "normal")
        from engine.agents.delegation.authority import inherit
        inherit(context, sub_context)                      # never broader than the turn it reviews

        async def build_prompt():
            return PromptParts(role, specialist_dynamic_note(""))

        options = {**dict(getattr(services.settings.agent, "coding_options", {}) or {}), **REVIEW_OPTIONS,
                   "seed": self._seed}
        transcript = EphemeralTranscript(task, services.context_builder.context_window(self._model))
        return AgentLoop(services, AgentConfig(model=self._model, tools=tools, think=False, max_steps=self._steps,
                                               options=options, stream_to_user=False, agent_label=REVIEWER_LABEL),
                         transcript, sub_context, build_prompt)

    def _single_test_run(self) -> bool:
        agent = getattr(getattr(self._context.services, "settings", None), "agent", None)
        return "run_tests" in self._tools and bool(getattr(agent, "review_single_test_run", True))

    async def start(self, task: str) -> str:
        from engine.agents.runs import agent_runs

        if self._single_test_run():
            task = f"{task}\n\n{SINGLE_TEST_RUN_NOTE}"
        self._loop = self._build_loop(task)
        self._task = task
        with agent_runs.run(REVIEWER_LABEL, "reviewer", task, loop=self._loop):   # listed among the running sub-agents
            return await self._loop.run()

    async def follow_up(self, note: str) -> str:
        from engine.agents.runs import agent_runs

        if self._loop is None:
            return ""
        self._loop.add_note(note)
        with agent_runs.run(REVIEWER_LABEL, "reviewer", self._task or note, loop=self._loop):
            return await self._loop.run()

    async def ask(self, request: str, max_answer_tokens: int = 600) -> str:
        """One short question after the review, on the reviewer's own conversation (its prompt cache is reused)."""
        if self._loop is None:
            return ""
        return await self._loop.side_query(request, max_answer_tokens=max_answer_tokens)


def default_session_factory(context, tools: tuple[str, ...] = REVIEW_TOOLS) -> SessionFactory:
    async def factory(steps: int) -> ReviewSession:
        model = await choose_review_model(context)
        if model is None or not model.has_tools:
            raise RuntimeError("no model with tool support for the reviewer")
        await context.status(msg("Independent review of the changes with {model}", model=model.name))
        return AgentReviewSession(context, model, steps, tools=tools)
    return factory


def default_reviewer(context, tools: tuple[str, ...] = REVIEW_TOOLS) -> IndependentReviewer:
    """The reviewer of a turn with the engine's settings (the maintainability category on or off)."""
    return IndependentReviewer(default_session_factory(context, tools),
                               maintainability=maintainability_enabled(getattr(context.services, "settings", None)))
