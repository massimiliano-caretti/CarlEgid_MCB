"""
Agentless "safe mode" for small models on bug fixes (Agentless, FSE 2025; Kimi-Dev).

Small models lose their way in an open-ended agent loop (wrong tool calls, edits that drift, loops). For a bug fix
a fixed pipeline with many cheap samples and execution-based selection is more reliable:

  1. localize    engine/coding/analysis/localization/ (the turn's result is reused; deterministic when computed here).
                 Nothing localized -> the pipeline gives up and the normal agent loop runs (fallback)
  2. reproduce   one model call writes a minimal reproduction test (engine/coding/analysis/reproduction.py conventions); it is
                 run in an isolated copy on the current code and kept only when it FAILS for the reported reason
  3. sample      K patches (agent.agentless_samples) as SEARCH/REPLACE blocks over the localized code, each with a
                 different temperature and approach hint, one after another (one GPU). A sample the static checks
                 reject (edit guard syntax check, serious lint introduced: agentless_checks.static_problems, run in a
                 scratch folder before any copy) is resampled ONCE with the same approach and what was wrong
  4. validate    every distinct valid patch in an isolated copy (engine/coding/workspace/worktrees.py): the related
                 tests (compared with the same tests on the unchanged code), the reproduction test and the tests the
                 user NAMED in a failing-test request (agentless_checks.named_tests: the acceptance criterion)
  5. select      among the valid patches: reproduction test first, then the named tests passing, then fewer failing
                 tests, then the MAJORITY of samples that produced the same normalized diff, then the smaller diff
  6. apply       the winner is written into the project (restore point of the turn: undo_changes reverts it) and the
                 agent loop goes on with a note: check the change, run the tests, report. A winner that leaves a named
                 test failing is a PARTIAL fix: the note says what still fails and never "validated" (with
                 agent.agentless_require_named_test it is rejected instead). No valid patch -> a note and the normal
                 loop (fallback). agent.agentless_require_proof (off): no sampling without a test failing now, and no
                 patch applied unless such a test passes on it (agentless_checks.provable / proven)

Setting agent.agentless_mode: auto (bug-fix requests of a model measured weak at tool calls or edits, or of the
smallest size class when nothing is measured: model_card.loop_fit) | on (every bug-fix request) | off. Budget:
agent.agentless_max_s for the whole pipeline; the adaptive strategy budget (engine/agents/strategy/strategy_budget/)
skips it when its cost, estimated from the speed measured for the model, does not fit the time left in the turn.

The model calls are short standalone prompts (no tools, no system prompt) made before the first step of the turn;
the turn's own requests stay prefix extensions of each other (the notes are appended).
With one Ollama slot those prompts overwrite the chat's cached prompt and the first step re-reads the whole chat.
agent.agentless_extend_chat: auto makes each call a continuation of the prompt the previous turn of the same chat
left in the cache (engine/llm/residency/residency.py turn_entry_prefix: full-attention models, a single slot, the request fits
that prompt's context) and falls back to the standalone prompt when it cannot (an answer with tool calls or no text);
off (default) = standalone prompts as before.
Glue (agents/chat_runner.py): await run_safe_mode(loop, request_text) before loop.run().
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.coding.strategies.agentless_checks import (  # noqa: F401 (select, summed: also imported from here)
    NO_PROOF, assertion_line, introduced_note, must_pass, named_tests, no_patch_note, not_passing, proof_wanted, provable,
    proven, select, static_problems, summed)
from engine.coding.strategies.agentless_patches import (apply_blocks, code_context, current_text, first_code_block,
                                                       normalize_diff, parse_blocks, unified_diff)
from engine.coding.verification import same_test
from engine.core.ids import new_id

logger = logging.getLogger(__name__)

MODE_AUTO, MODE_ON, MODE_OFF = "auto", "on", "off"
DEFAULT_SAMPLES = 4
DEFAULT_MAX_S = 600.0
MAX_SAMPLES = 8
PATCH_TOKENS = 1400
REPRO_TOKENS = 900
MIN_CONTEXT = 4096
SAMPLE_TEMPERATURES = (0.0, 0.4, 0.7, 0.9, 0.55, 0.8, 0.3, 1.0)
SAMPLE_HINTS = (
    "make the smallest change that fixes the root cause.",
    "check the edge cases of the reported behaviour and fix them all.",
    "look one call deeper: the bug may be in a helper the named function uses.",
    "fix the cause, not the symptom: do not special-case the reported input.",
)
NOTE_DIFF_CHARS = 3000

PATCH_PROMPT = """You fix a bug in a software project. Write the fix as SEARCH/REPLACE blocks; do not explain.

BUG REPORT:
{request}

{repro}CODE (the most likely location of the bug, found by fault localization):
{code}

Approach: {hint}

Format, for every change (the SEARCH text must be copied EXACTLY from the code above, a few whole lines):
path/of/the/file.ext
<<<<<<< SEARCH
lines to replace
=======
new lines
>>>>>>> REPLACE"""
REPRO_PROMPT = """Write a minimal {framework} test file that REPRODUCES this bug: it calls the code and asserts the CORRECT
behaviour the user expects, so it FAILS on the current code. Answer only with the complete file, in one code block.
The file will be saved as {path} in the project root.

BUG REPORT:
{request}

CODE:
{code}"""

APPLIED_NOTE = (
    "[Safe mode: a validated fix was applied] Fault localization + {samples} sampled patches checked in isolated "
    "copies; the selected patch {why}. It is ALREADY written in the project:\n```diff\n{diff}\n```\n"
    "Read the changed code, run the related tests to confirm, fix only what is still wrong, then report.")
PARTIAL_NOTE = (
    "[Safe mode: a PARTIAL fix was applied] Fault localization + {samples} sampled patches checked in isolated "
    "copies; the selected patch {why}, but the test named in the request ({named}) STILL FAILS on: {assertion}. "
    "It is ALREADY written in the project:\n```diff\n{diff}\n```\n"
    "Read the changed code, then fix what is still wrong until {named} passes (run it with run_tests), then report. "
    "Do not call the bug fixed before that.")
RESAMPLE_HINT = " Your previous attempt was rejected ({problem}): write complete, syntactically valid code."
NO_PATCH_NOTE = (
    "[Safe mode: no validated patch] {samples} sampled patches were checked in isolated copies and none passed "
    "({why}). Nothing was changed: fix the bug yourself, starting from the localization above.")


@dataclass
class Candidate:
    number: int
    temperature: float
    hint: str
    files: dict[str, str] = field(default_factory=dict)     # path -> new content
    diff: str = ""
    normalized: str = ""
    problem: str = ""                                       # why the patch is unusable ("" = usable so far)
    lint_errors: int = 0
    tests_ran: bool = False
    failures: int = 0
    failing_names: list[str] | None = None                  # names of the related tests failing (None: unknown)
    passed: int = 0
    repro_passed: bool | None = None
    named_failures: int | None = None                       # tests named in the request still failing (None: not run)
    named_failure: str = ""                                 # their failing assertion
    named_proven: bool = False                              # each named test failing before ran and passed (by id)
    resample_of: int = 0                                    # number of the invalid sample this one replaces
    votes: int = 1

    @property
    def partial(self) -> bool:
        return bool(self.named_failures)

    @property
    def diff_lines(self) -> int:
        return sum(1 for line in self.diff.splitlines() if line[:1] in "+-" and not line.startswith(("+++", "---")))


@dataclass
class SafeModeResult:
    applied: bool
    candidates: list[Candidate] = field(default_factory=list)
    chosen: Candidate | None = None
    repro: str = ""
    named: list[str] = field(default_factory=list)          # the acceptance criterion (tests named in the request)
    reason: str = ""
    elapsed_s: float = 0.0

    @property
    def resampled(self) -> int:
        return sum(1 for c in self.candidates if c.resample_of)


# --------------------------------------------------------------------------- #
# When
# --------------------------------------------------------------------------- #

def mode_of(settings: Any) -> str:
    value = str(getattr(settings, "agentless_mode", MODE_AUTO) or MODE_AUTO).strip().lower()
    return value if value in (MODE_AUTO, MODE_ON, MODE_OFF) else MODE_AUTO


# agent.agentless_fix_only. Requests is_bug_task lets through on a word: "tutti i messaggi di errore" in a write-tests
# task, 189 s of samples on bench 14. Multilingual user-input data: keep English and Italian
TEST_WRITING = re.compile(r"\b(write|add|create|scrivi|aggiungi|crea)\b[^.\n]{0,40}\b(py)?(tests?|test suite|suite)\b",
                          re.IGNORECASE)
REFACTORING = re.compile(r"\b(refactor\w*|rifattorizz\w*|ristruttur\w*)\b", re.IGNORECASE)
ASKS_A_FIX = re.compile(r"\b(fix|fixes|correggi|sistema|bug|crash\w*|traceback)\b|\b\w+Error\b", re.IGNORECASE)


def not_a_fix(request_text: str) -> bool:
    """A request to write tests or refactor that asks for no fix: the patch pipeline has nothing to patch."""
    return bool(TEST_WRITING.search(request_text) or REFACTORING.search(request_text)) \
        and not ASKS_A_FIX.search(request_text)


def wanted(loop, request_text: str) -> bool:
    """Bug-fix request of the main agent on an open project; auto = a model measured weak, or small when unmeasured."""
    settings = loop._services.settings.agent
    mode = mode_of(settings)
    context, config = loop._ctx, loop._config
    if mode == MODE_OFF or not (config.coding and config.stream_to_user):
        return False
    if (context.project_root is None or context.restricted or not context.computer_access
            or getattr(context, "plan_mode", False) or getattr(context, "effort", "normal") == "fast"):
        return False
    from engine.agents.modes.debug_mode import is_bug_task
    if not is_bug_task(request_text or ""):
        return False
    if getattr(settings, "agentless_fix_only", True) and not_a_fix(request_text or ""):
        return False
    if mode == MODE_ON:
        return True
    from engine.llm.catalogue.model_card import loop_fit   # measured reliability / edits where they exist, size otherwise
    return loop_fit(loop._services, config.model, settings).safe_mode


# --------------------------------------------------------------------------- #
# Selection
# --------------------------------------------------------------------------- #

def vote(candidates: list[Candidate]) -> None:
    """votes = how many usable samples produced the same normalized diff (majority)."""
    usable = [c for c in candidates if not c.problem]
    for candidate in usable:
        candidate.votes = sum(1 for other in usable if other.normalized == candidate.normalized)


# --------------------------------------------------------------------------- #
# Model and isolated copies
# --------------------------------------------------------------------------- #

async def _ask_in_chat_prefix(loop, prompt: str, temperature: float, seed: int, tokens: int) -> str | None:
    """
    The request as a continuation of the chat's cached prompt (agent.agentless_extend_chat: auto), or None when it
    cannot be one: the caller then sends the standalone prompt.
    """
    services = loop._services
    if str(getattr(services.settings.agent, "agentless_extend_chat", "off") or "off").lower() != "auto":
        return None
    residency = getattr(services, "residency", None)
    if residency is None or not hasattr(residency, "turn_entry_prefix"):
        return None
    model = loop._config.model
    prefix = await residency.turn_entry_prefix(model.name)
    if not prefix or not prefix.get("messages"):
        return None
    from engine.llm.context import call_context
    from engine.llm.residency.residency import AuxChoice, PrefixNotUsable, side_chat

    window = int((prefix.get("options") or {}).get("num_ctx") or 0)
    needed = call_context.estimated_prompt_tokens([*prefix["messages"], {"role": "user", "content": prompt}],
                                                  prefix.get("tools")) + tokens
    if not window or needed > window:
        return None                                       # another num_ctx would reload the model: standalone
    try:
        reply = await side_chat(services.ollama, AuxChoice(model.name, {}, "chat prefix", prefix), prompt,
                                {"temperature": temperature, "seed": seed, "num_predict": tokens})
    except PrefixNotUsable as exc:
        logger.info("Safe mode: continuation of the chat's prompt not usable (%s), standalone prompt", exc)
        return None
    return reply.get("content", "") if isinstance(reply, dict) else str(reply)


async def _ask(loop, prompt: str, temperature: float, seed: int, tokens: int) -> str:
    from engine.llm.context.context_builder import estimate_text_tokens
    continued = await _ask_in_chat_prefix(loop, prompt, temperature, seed, tokens)
    if continued is not None:
        return continued
    model = loop._config.model
    window = int(getattr(model, "context_length", 0) or 8192)
    needed = estimate_text_tokens(prompt) + tokens + 256
    num_ctx = min(window, max(MIN_CONTEXT, ((needed + 1023) // 1024) * 1024))
    if needed > num_ctx:
        raise ValueError("prompt larger than the context window")
    reply = await loop._services.ollama.chat(model.name, [{"role": "user", "content": prompt}], think=False,
                                             options={"temperature": temperature, "seed": seed, "num_predict": tokens,
                                                      "num_ctx": num_ctx})
    return reply.get("content", "") if isinstance(reply, dict) else str(reply)


class _Copies:
    """Isolated copies of the project for the pipeline (worktrees of one group, removed at the end)."""

    def __init__(self, loop):
        from engine.agents.specialists.arena_runner import IsolatedServices, worktree_manager
        self.loop = loop
        self.manager = worktree_manager(loop._services)
        self.isolated = IsolatedServices(loop._services)
        self.group = new_id()
        self.number = 0
        self.manager.activate(self.group)

    async def run(self, files: dict[str, str], targets: list[str]) -> tuple[dict[str, dict | None], dict[str, int]]:
        """Writes `files` into a fresh copy and runs each target ("" = the detected suite): ({target: counts}, lint)."""
        from engine.agents.specialists.arena_runner import _work_context, run_worktree_tests
        from engine.coding.analysis.diagnostics import diagnose_file

        self.number += 1
        worktree = await self.manager.create(Path(self.loop._ctx.project_root), self.group, self.number,
                                             context=self.loop._ctx)
        try:
            lint: dict[str, int] = {}
            for path, text in files.items():
                target = worktree.path / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
                lint[path] = len(await diagnose_file(target))
            context = _work_context(self.loop._ctx, self.isolated, worktree.path)
            results = {target: await run_worktree_tests(context, worktree.path, "", target) for target in targets}
            return results, lint
        finally:
            await self.manager.remove(worktree)

    async def close(self) -> None:
        await self.manager.remove_group(self.group)


# --------------------------------------------------------------------------- #
# Pipeline
# --------------------------------------------------------------------------- #

async def _reproduce(loop, copies: _Copies, request: str, code: str) -> tuple[str, str, list[str]]:
    """(path, content, failing ids) of a reproduction test failing now for the reported reason, or ("", "", [])."""
    from engine.coding.analysis import reproduction

    root = Path(loop._ctx.project_root)
    framework = await asyncio.to_thread(reproduction.framework_name, root,
                                        str(loop._services.settings.agent.python_executable))
    path = reproduction.suggest_path(root, framework or "pytest")
    answer = await _ask(loop, REPRO_PROMPT.format(framework=framework or "pytest", path=path, request=request[:3000],
                                                  code=code), 0.2, 21, REPRO_TOKENS)
    content = first_code_block(answer)
    if len(content.strip()) < 20:
        return "", "", []
    results, _ = await copies.run({path: content}, [path])
    result = results.get(path)
    if result is None or not (result["failed"] or result["errors"]):
        return "", "", []                                 # passes (or did not run): it does not reproduce the bug
    relates, why = reproduction.failure_relates(result["output"], request, reproduction.test_names(content))
    if not relates:
        logger.info("Safe mode: reproduction test discarded (%s)", why)
        return "", "", []
    return path, content, list(result.get("failing_names") or [])


async def run_pipeline(loop, request_text: str) -> SafeModeResult | None:
    """The whole pipeline (see the module docstring). None = it could not localize (fallback, nothing noted)."""
    from engine.coding.analysis.diagnostics import diagnose_file
    from engine.coding.workspace.edit_guard import check_edit
    from engine.coding.analysis.localization import localize
    from engine.core.i18n import msg

    started = time.monotonic()
    settings = loop._services.settings.agent
    deadline = started + float(getattr(settings, "agentless_max_s", DEFAULT_MAX_S) or DEFAULT_MAX_S)
    samples = max(1, min(int(getattr(settings, "agentless_samples", DEFAULT_SAMPLES) or DEFAULT_SAMPLES), MAX_SAMPLES))
    context = loop._ctx
    root = Path(context.project_root)
    localization = getattr(loop, "localization", None)
    if localization is None:
        await context.status(msg("Locating the code involved"))
        localization = await localize(root, request_text, max_s=20.0)
    code, contents = code_context(root, localization)
    if not contents:                                      # no candidate file: fall back to the agent loop
        logger.info("Safe mode: nothing localized, normal agent loop")
        return None
    copies = _Copies(loop)
    result = SafeModeResult(applied=False)
    try:
        await context.status(msg("Safe mode: writing a reproduction test"))
        try:
            repro_path, repro_content, repro_ids = await _reproduce(loop, copies, request_text, code)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Safe mode: reproduction test not written: %s", exc)
            repro_path, repro_content, repro_ids = "", "", []
        result.repro = repro_path
        repro_note = (f"REPRODUCTION TEST ({repro_path}, fails now, must pass after the fix):\n```\n{repro_content}```\n\n"
                      if repro_path else "")
        related = [t for t in getattr(localization, "tests", []) or [] if (root / t).is_file()][:2]
        # Failing-test request: the tests the user named are the acceptance criterion (they must fail now)
        named = named_tests(localization, request_text, root)
        before = (await copies.run({}, related + named))[0] if related or named else {}
        baseline = summed(before, related) if related else None
        named_before = summed(before, named) if named else None
        named_failing = (named_before or {}).get("failing_names") or []
        if named_before is not None and not (named_before["failed"] or named_before["errors"]):
            named = []                                    # they pass already: nothing to accept against
        result.named = named
        original_lint = {path: await diagnose_file(root / path, limit=None) for path in contents}
        baseline_failures = baseline["failed"] + baseline["errors"] if baseline else None
        baseline_names = baseline.get("failing_names") if baseline else None
        require_named, require_proof = bool(getattr(settings, "agentless_require_named_test", False)), proof_wanted(settings)
        if require_proof and not provable(repro_path, named, baseline_failures):   # agent.agentless_require_proof
            result.reason, result.elapsed_s = NO_PROOF, time.monotonic() - started
            return result
        seen: dict[str, Candidate] = {}
        # (temperature, approach hint, number of the invalid sample it replaces): an invalid sample appends one resample
        plan = [(SAMPLE_TEMPERATURES[(n - 1) % len(SAMPLE_TEMPERATURES)], SAMPLE_HINTS[(n - 1) % len(SAMPLE_HINTS)], 0)
                for n in range(1, samples + 1)]
        number = 0
        while number < len(plan):
            temperature, hint, replaces = plan[number]
            number += 1
            if time.monotonic() > deadline:
                break
            await context.status(msg("Safe mode: patch {number} of {count}", number=number, count=len(plan)))
            candidate = Candidate(number, temperature, hint, resample_of=replaces)
            result.candidates.append(candidate)
            try:
                answer = await _ask(loop, PATCH_PROMPT.format(request=request_text[:3000], repro=repro_note, code=code,
                                                              hint=candidate.hint),
                                    candidate.temperature, 900 + number, PATCH_TOKENS)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                candidate.problem = f"no answer ({type(exc).__name__})"
                continue
            changed, problem = apply_blocks(contents, parse_blocks(answer))
            if problem or not changed:
                candidate.problem = problem or "the patch changes nothing"
                continue
            candidate.files = changed
            candidate.diff = unified_diff(contents, changed)
            candidate.normalized = normalize_diff(candidate.diff)
            # Static checks BEFORE any isolated copy: syntax (edit guard), then the critical diagnostics in a scratch
            # folder. An invalid sample is resampled once with the same approach, told what was wrong (v2/12: 4 of 4)
            refusals = [check_edit(root / path, contents[path], text) for path, text in changed.items()]
            refusal = next((text for text in refusals if text), None)
            if refusal:
                candidate.problem = "syntax error: " + refusal.splitlines()[0][:200]
            else:
                candidate.problem, candidate.lint_errors = await static_problems(changed, original_lint)
            if candidate.problem:
                if not replaces and len(plan) < 2 * samples:
                    plan.append((SAMPLE_TEMPERATURES[len(plan) % len(SAMPLE_TEMPERATURES)],
                                 hint + RESAMPLE_HINT.format(problem=candidate.problem[:160]), number))
                continue
            # twins on the exact diff: the normalized one ignores indentation, which changes Python (review 2026-10-29)
            twin = seen.get(candidate.diff)
            if twin is not None:                          # same patch as an earlier sample: same validation
                candidate.problem, candidate.lint_errors = twin.problem, twin.lint_errors
                candidate.tests_ran, candidate.failures, candidate.passed = twin.tests_ran, twin.failures, twin.passed
                candidate.failing_names = twin.failing_names
                candidate.repro_passed = twin.repro_passed
                candidate.named_failures, candidate.named_failure = twin.named_failures, twin.named_failure
                candidate.named_proven = twin.named_proven
                continue
            seen[candidate.diff] = candidate
            if time.monotonic() > deadline:
                candidate.problem = "not validated (time budget)"
                continue
            files = dict(changed)
            if repro_path:
                files[repro_path] = repro_content
            try:
                runs, _ = await copies.run(files, related + named + ([repro_path] if repro_path else []))
            except asyncio.CancelledError:
                raise
            except Exception as exc:                      # one copy that cannot be made or run: the others still count
                logger.warning("Safe mode: patch %d not validated: %s", number, exc)
                candidate.problem = f"not validated ({type(exc).__name__})"
                continue
            tests = summed(runs, related)
            if tests is not None:
                candidate.tests_ran, candidate.passed = True, tests["passed"]
                candidate.failures, candidate.failing_names = tests["failed"] + tests["errors"], tests.get("failing_names")
            acceptance = summed(runs, named) if named else None
            if acceptance is not None:                    # by identity: a named test skipped after is not passing
                fates = must_pass(runs, named, named_failing)
                failing = acceptance["failed"] + acceptance["errors"]
                candidate.named_failures = failing + not_passing(fates)
                candidate.named_proven = same_test.proven(fates)
                candidate.named_failure = assertion_line(acceptance["output"]) if failing else (
                    same_test.summary(fates) if candidate.named_failures else "")
            if repro_path:
                repro = runs.get(repro_path)
                fates = must_pass(runs, [repro_path], repro_ids)
                counted = bool(repro and repro["passed"] and not (repro["failed"] or repro["errors"]))
                known = any(names for fate, names in fates.items() if fate != same_test.UNKNOWN)   # else: None
                candidate.repro_passed = (same_test.proven(fates) if known else None) if counted else False
        vote(result.candidates)
        chosen = select(result.candidates, baseline_failures, require_named, baseline_names)
        if chosen is not None and require_proof and not proven(chosen, repro_path, named, baseline_failures):
            chosen = None                                 # no test that failed before passes on it: never "validated"
        result.elapsed_s = time.monotonic() - started
        if chosen is None:
            problems = sorted({c.problem for c in result.candidates if c.problem})
            partial = [c for c in result.candidates if not c.problem and c.partial]
            if partial:
                problems.append(f"the named test {', '.join(named)} still fails on: "
                                f"{partial[0].named_failure or 'see the test output'}")
            if baseline_failures is not None and any(not c.problem and not c.tests_ran for c in result.candidates):
                problems.append("the related tests did not run on the patch")
            if not problems:
                problems = ["the reproduction test still fails"] if repro_path else ["no sample makes a test that fails "
                    "now pass" if require_proof else introduced_note(result.candidates, baseline_failures, baseline_names)]
            result.reason = "; ".join(problems)[:400]
            return result
        result.chosen = chosen
        stale = [path for path in chosen.files if current_text(root / path) != contents.get(path)]
        if stale:                                     # edited meanwhile: never overwritten (review 2026-10-29)
            result.reason = f"{', '.join(stale[:3])} changed after the patches were made: not applied"
            return result
        _apply(loop, chosen)
        result.applied = True
        return result
    finally:
        await copies.close()


def _apply(loop, candidate: Candidate) -> None:
    """Writes the chosen patch into the project (the turn's restore point keeps the originals)."""
    from engine.core.atomic_write import TextFormat, atomic_write, decode_text, encode_text
    from engine.coding.workspace.checkpoints import record_before_change

    root = Path(loop._ctx.project_root)
    for path, text in candidate.files.items():
        target = (root / path).resolve()
        if not target.is_relative_to(root.resolve()):
            raise ValueError(f"path outside the project: {path}")
        original = target.read_bytes() if target.is_file() else None
        record_before_change(loop._ctx, target, original)
        # The patch text has "\n" endings (read_text): a CRLF file is written back as CRLF, not converted whole.
        # UTF-8 as read (a BOM, if any, is still the text's first character)
        newline = decode_text(original)[1].newline if original is not None else "\n"
        atomic_write(target, encode_text(text, TextFormat("utf-8", newline)))
        if target not in loop.modified_files:
            loop.modified_files.append(target)
    forget = getattr(getattr(loop._services, "file_reads", None), "forget_conversation", None)
    if forget is not None:
        forget(loop._ctx.conversation_id)
    loop.tests_after_last_edit = False


def _why(candidate: Candidate, repro: str, named: list[str] | None = None) -> str:
    parts = []
    if repro and candidate.repro_passed:
        parts.append(f"makes the reproduction test {repro} pass")
    if named and candidate.named_failures == 0 and candidate.named_proven:
        parts.append(f"makes the named test {', '.join(named)} pass")
    if candidate.tests_ran:
        parts.append(f"keeps the related tests at {candidate.failures} failing ({candidate.passed} passing)")
    parts.append(f"was produced by {candidate.votes} of the samples")
    return ", ".join(parts)


def applied_note(result: SafeModeResult) -> str:
    """The note of an applied patch: validated, or PARTIAL when a test named in the request still fails."""
    chosen = result.chosen
    diff = chosen.diff if len(chosen.diff) <= NOTE_DIFF_CHARS else chosen.diff[:NOTE_DIFF_CHARS] + "\n... (diff truncated)"
    why = _why(chosen, result.repro, result.named)
    if chosen.partial:
        return PARTIAL_NOTE.format(samples=len(result.candidates), why=why, named=", ".join(result.named),
                                   assertion=chosen.named_failure or "see the test output", diff=diff)
    return APPLIED_NOTE.format(samples=len(result.candidates), why=why, diff=diff)


async def run_safe_mode(loop, request_text: str) -> SafeModeResult | None:
    """Glue for the chat runner: runs the pipeline when wanted, adds the note; never raises (fallback = loop)."""
    try:
        if not wanted(loop, request_text):
            return None
        from engine.agents.strategy import pre_step_budget
        if not pre_step_budget.allows_model(loop, "safe mode"):
            return None
        from engine.agents.strategy.strategy_budget import gate
        estimator = gate(loop)                  # measured speed vs time left (inert without measurements)
        settings = loop._services.settings.agent
        if estimator is not None and not estimator.agentless(
                max(1, min(int(getattr(settings, "agentless_samples", DEFAULT_SAMPLES) or DEFAULT_SAMPLES), MAX_SAMPLES)),
                float(getattr(settings, "agentless_max_s", DEFAULT_MAX_S) or DEFAULT_MAX_S)):
            return None
        from engine.core.i18n import msg
        await loop._ctx.status(msg("Safe mode: fixed pipeline for a small model (localize, sample, validate)"))
        result = await run_pipeline(loop, request_text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                             # a help: the normal agent loop always remains
        logger.warning("Safe mode failed, normal agent loop: %s", exc, exc_info=True)
        return None
    if result is None:
        return None
    if estimator is not None:
        estimator.record_agentless(result.elapsed_s, len(result.candidates))
    trace = getattr(loop, "_trace", None)
    if result.applied and result.chosen is not None:
        loop.add_note(applied_note(result))
        if trace is not None:
            trace.event("safe_mode", f"patch {result.chosen.number} applied ({len(result.candidates)} samples"
                                     f"{', PARTIAL: the named test still fails' if result.chosen.partial else ''})",
                        problem=False)
    else:
        loop.add_note(no_patch_note(NO_PATCH_NOTE, result))
        if trace is not None:
            trace.event("safe_mode", f"no valid patch: {result.reason}", problem=False)
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.set_part("safe_mode", {"applied": result.applied, "samples": len(result.candidates),
                                        "chosen": result.chosen.number if result.chosen else None,
                                        "partial": bool(result.chosen and result.chosen.partial),
                                        "named_tests": list(result.named), "resampled": result.resampled,
                                        "repro": result.repro, "reason": result.reason,
                                        "elapsed_s": round(result.elapsed_s, 1)})
    return result
