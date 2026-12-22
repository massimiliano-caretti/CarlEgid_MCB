"""
Several candidate fixes chosen by tests, inside the agent loop (agent.candidate_fixes, TODO CODE-NBEST; the Agentless
idea, written here from the idea only).

When a bug turn has just seen its reproduction FAIL (the debugging protocol left REPRODUCE: the reproduction test the
turn wrote is confirmed, or the failing test the request names / the pre-fetch showed is the reproduction) and no fix
has been written yet, and the time left allows at least two candidates (candidate_fixes_plan.plan_budget: the
measured writing and reading speeds, the caller's deadline), CarlEgid asks the turn's own model for 2-4 DIVERSE
candidate fixes of the localized code, one after another (one GPU):

  1. each candidate is a continuation of the turn's own prompt (the backend's cached prefix: only the new tool results
     and the request are read; the next step keeps its cache), told a different kind of cause to look for, a
     different temperature, the hypotheses and results of the candidates before it; it answers with a HYPOTHESIS line
     and SEARCH/REPLACE blocks. A continuation that answers with a tool call or nothing switches the remaining
     candidates to a standalone prompt with the same context size (no model reload)
  2. a candidate whose blocks do not apply, whose syntax is broken or that introduces a serious lint finding is not
     run; one whose diff equals an earlier one is not run again
  3. every other candidate is written into its OWN isolated copy of the project (git worktree or folder copy, the
     uncommitted files included: engine/coding/workspace/worktrees.py) and the reproduction, the tests the request
     names and the related tests run there through run_tests, in the same sandbox, with no network, as the turn's own
     runs. The real working copy is not touched
  4. the candidate that passes everything (the reproduction passes, the named tests pass, no related test that passed
     before fails) with the smallest diff, then the fewest files, is applied through the loop's own tool path: one
     edit_file call per file as an assistant step of the turn (permissions, rules, protected paths, restore point,
     the debugging and verification bookkeeping all as for the model's own edit), and a note asks the model to run
     the reproduction once and report
  5. none passes: nothing is changed; a note lists each candidate's hypothesis and result and shows the closest one's
     diff as evidence, and the normal loop goes on

At most once per turn, at the first failing reproduction. No model call when fewer than two candidates fit the time
(the turn is then exactly as without the setting). agent.candidate_fixes: off (default until a GPU run) | auto (the
small size class) | on; agent.candidate_fixes_max (2-4), agent.candidate_fixes_time_share, agent.candidate_fixes_max_s.
Glue: engine/coding/assist/loop_hooks.after_step. The budget, framings and selection: candidate_fixes_plan.py; the
apply, the notes and the record (the trace event "candidate_fixes", every candidate call traced as a call of kind
"candidate_fix", the task part "candidate_fixes"): candidate_fixes_apply.py.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from engine.coding.strategies.candidate_fixes_plan import (
    DEFAULT_MAX, DEFAULT_MAX_S, DEFAULT_SHARE, MIN_CANDIDATES, MODE_OFF, Budget, Candidate, framing, hypothesis_of,
    num_predict, plan_budget, select,
)

logger = logging.getLogger(__name__)

DONE_ATTRIBUTE = "_candidate_fixes_done"
CHAT_EXTRA_TOKENS = 500            # new tool results since the last cached request, read with a continuation
FAILURE_CHARS = 1200
TEST_CHARS = 3000
REQUEST_CHARS = 3000
SEED_BASE = 1700
MAX_RELATED = 2

PROMPT = """[Candidate fix {number} of {count}] Write ONE candidate fix for the failure reproduced above. Answer in text \
only, without calling any tool: CarlEgid applies your blocks in an isolated copy and runs {target} there.
{request}
FAILING NOW ({target}):
{failure}
{test}
CODE (the localized files: copy the SEARCH text exactly from here, a few whole lines):
{code}

Answer format: a first line "HYPOTHESIS: <the cause, one sentence>", then the fix as SEARCH/REPLACE blocks:
path/of/the/file.ext
<<<<<<< SEARCH
lines to replace
=======
new lines
>>>>>>> REPLACE
{tried}Approach for this candidate: {approach}"""
TRIED = ("Candidates already checked (look for a DIFFERENT cause; if you are sure it is the same one, write a different "
         "fix):\n{lines}\n")
@dataclass
class Trigger:
    """The failing reproduction the candidates must make pass."""
    kind: str                                   # "reproduction" (the turn's own test) | "named" (an existing test)
    targets: list[str]                          # what runs in each copy (project-relative paths / test ids)
    failure: str
    files: dict[str, str] = field(default_factory=dict)   # written into each copy (a scratch reproduction test)
    test_names: list[str] = field(default_factory=list)   # the reproduction's own tests (must run and pass)
    test_text: str = ""

    @property
    def label(self) -> str:
        return ", ".join(self.targets[:3])


@dataclass
class Outcome:
    budget: Budget
    candidates: list[Candidate] = field(default_factory=list)
    chosen: Candidate | None = None
    applied: bool = False
    reason: str = ""
    elapsed_s: float = 0.0


# --------------------------------------------------------------------------- #
# When
# --------------------------------------------------------------------------- #

def _agent(loop) -> Any:
    return getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)


def enabled(loop) -> bool:
    """agent.candidate_fixes for the turn's model (auto = the small size class); never raises."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        return on_for_size(_agent(loop), "candidate_fixes", getattr(getattr(loop, "_config", None), "model", None),
                           MODE_OFF)
    except Exception:
        return False


def _relative(path: str, root: Path) -> str | None:
    """A project-relative POSIX path of an existing file, or None."""
    try:
        target = Path(path) if Path(path).is_absolute() else root / path
        resolved = target.resolve()
        return resolved.relative_to(root.resolve()).as_posix() if resolved.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def find_trigger(loop) -> Trigger | None:
    """The confirmed failing reproduction of a bug turn with no fix written yet (None = not now)."""
    from engine.agents.modes.debug_mode.detection import REPRODUCE
    from engine.coding.analysis.reproduction import CONFIRMED

    session = getattr(loop, "debug", None)
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if session is None or not session.active or config is None or not (config.coding and config.stream_to_user):
        return None
    if (getattr(context, "project_root", None) is None or getattr(context, "restricted", False)
            or not getattr(context, "computer_access", True) or getattr(context, "plan_mode", False)):
        return None
    protocol = session.protocol
    if protocol.stage == REPRODUCE or protocol.fixed_files:
        return None
    return reproduction_trigger(loop, (CONFIRMED,))


def reproduction_trigger(loop, statuses: tuple[str, ...]) -> Trigger | None:
    """The debugging protocol's reproduction as a Trigger: its own test when its status is one of `statuses`, else
    the failing test the request names / the pre-fetch showed (None = none). Also the second opinion's
    (second_opinion.py) target, after a fix too."""
    protocol, root = loop.debug.protocol, Path(loop._ctx.project_root)
    test = getattr(protocol, "repro", None)
    if test is not None and test.status in statuses and test.content and test.path:
        relative = _relative(test.absolute or test.path, root) if not test.scratch else None
        files: dict[str, str] = {}
        if relative is None:                              # the scratch folder: written into each copy
            relative = PurePosixPath(test.path or test.absolute).name
            files[relative] = test.content
        return Trigger("reproduction", [relative], test.failure or protocol.failure, files, list(test.tests),
                       test.content)
    if protocol.reproduction_tool == "run_tests" and protocol.reproduction.startswith("run_tests: "):
        targets = []
        for word in protocol.reproduction.split(": ", 1)[1].split():
            file, _, rest = word.partition("::")
            relative = _relative(file, root)
            if relative is not None and not relative.startswith("-"):
                targets.append(relative + (f"::{rest}" if rest else ""))
        if targets:
            return Trigger("named", targets[:3], protocol.failure)
    return None


async def after_step(loop, turn: Any = None, options: dict | None = None) -> None:
    """Step boundary of a coding turn: the candidates at the first failing reproduction (never raises)."""
    if getattr(loop, DONE_ATTRIBUTE, False) or not enabled(loop):
        return
    try:
        trigger = find_trigger(loop)
        if trigger is None:
            return
        setattr(loop, DONE_ATTRIBUTE, True)               # once per turn: the first failing reproduction only
        await run(loop, trigger, turn, options or {})
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # a help: the normal loop always remains
        logger.warning("Candidate fixes skipped: %s", exc, exc_info=True)


# --------------------------------------------------------------------------- #
# Budget
# --------------------------------------------------------------------------- #

def time_left(loop) -> float | None:
    """The caller's deadline (step_output_cap), else the turn's own budget; None = none."""
    from engine.agents.loop.step_output_cap import deadline_left
    left = deadline_left(loop)
    if left is not None:
        return left
    budget = getattr(loop, "strategy_budget", None)
    try:
        return float(budget.remaining()) if budget is not None and float(budget.budget_s or 0) > 0 else None
    except Exception:
        return None


def _speeds(loop) -> tuple[float | None, float | None]:
    from engine.agents.loop.step_output_cap import writing_speed
    reading = None
    budget = getattr(loop, "strategy_budget", None)
    try:
        speeds = budget.speeds() if budget is not None else None
        reading = float(speeds.prefill_tps) if speeds is not None and speeds.prefill_tps else None
    except Exception:
        reading = None
    return writing_speed(loop), reading


def _test_seconds(loop) -> float | None:
    session = getattr(loop, "verification", None)
    try:
        record = session.evidence.last_run("test") if session is not None else None
        return float(record.duration_s) if record is not None and record.duration_s > 0 else None
    except Exception:
        return None


def _settings(loop) -> tuple[int, float, float]:
    agent = _agent(loop)

    def number(name: str, default: float) -> float:
        try:
            return float(getattr(agent, name, default))
        except (TypeError, ValueError):
            return default
    return int(number("candidate_fixes_max", DEFAULT_MAX)), number("candidate_fixes_time_share", DEFAULT_SHARE), \
        number("candidate_fixes_max_s", DEFAULT_MAX_S)


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def _request_text(loop) -> str:
    assist = getattr(loop, "assist", None)
    text = str(getattr(assist, "request_text", "") or "")
    if text:
        return text
    from engine.agents.modes.debug_mode.sessions import _request_text as debug_request
    return debug_request(loop)


def _editable(loop, contents: dict[str, str]) -> dict[str, str]:
    """The localized files a candidate may change: no test file, nothing the request or CarlEgid protects."""
    from engine.coding.workspace.protected_paths import write_problem
    from engine.coding.workspace.request_protections import is_test_path

    root = Path(loop._ctx.project_root)
    return {path: text for path, text in contents.items()
            if not is_test_path(path) and write_problem(root / path, loop._ctx) is None}


def _prompt(trigger: Trigger, request: str, code: str, number: int, count: int, tried: list[Candidate],
            standalone: bool) -> str:
    _, approach = framing(number)
    lines = "\n".join(f"- {c.summary()}" for c in tried)
    test = "" if trigger.kind != "reproduction" or not standalone else \
        f"THE REPRODUCTION TEST:\n```\n{trigger.test_text[:TEST_CHARS]}\n```\n"
    return PROMPT.format(number=number, count=count, target=trigger.label, code=code,
                         request=f"\nBUG REPORT:\n{request[:REQUEST_CHARS]}\n" if standalone else "",
                         failure=(trigger.failure or "(see the test output above)").strip()[-FAILURE_CHARS:],
                         test=test, tried=TRIED.format(lines=lines) if tried else "", approach=approach)


async def _call(loop, messages: list[dict], tools: list[dict] | None, options: dict, kind: str) -> tuple[str, bool]:
    """One streamed call of the turn's model, recorded in the turn's trace as a call of `kind` (its real token counts
    and durations, like a step's). (text, answered with a tool call)."""
    from contextlib import aclosing

    model = loop._config.model
    began, parts, calls, final = time.monotonic(), [], [], {}
    stream = loop._services.ollama.chat_stream(model.name, messages, tools=tools, think=False, options=options)
    async with aclosing(stream):
        async for chunk in stream:
            message = chunk.get("message") or {}
            if message.get("content"):
                parts.append(message["content"])
            calls += message.get("tool_calls") or []
            if chunk.get("done"):
                final = chunk
    text = "".join(parts)
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        try:
            trace.record_call(model=model.name, options=options, messages=messages, tools=tools, think=False,
                              final=final, content=text, wall_s=time.monotonic() - began, kind=kind,
                              tool_calls=[{"name": (c.get("function") or {}).get("name", "")} for c in calls])
        except Exception as exc:
            logger.debug("Candidate call not traced: %s", exc)
    return text, bool(calls)


async def _ask(loop, prompt: str, temperature: float, seed: int, tokens: int, chat: bool) -> tuple[str, str]:
    """(answer text, "chat" | "standalone"). chat: a continuation of the turn's prompt, "" when it cannot be one."""
    from engine.llm.context.context_builder import estimate_text_tokens

    model = loop._config.model
    last = (getattr(loop, "_last_request", None) or ([], {}))[1] or {}
    sampling = {"temperature": temperature, "seed": seed, "num_predict": tokens}
    if chat:
        try:
            parts = await loop._prompt_parts()
            options, messages = await loop._step_messages(parts, loop._turn_note_for(parts),
                                                          extra_tokens=estimate_text_tokens(prompt) + tokens)
        except Exception as exc:                          # the turn's prompt not buildable here: standalone
            logger.info("Candidate fixes: no continuation of the turn's prompt (%s)", exc)
            return "", "chat"
        if not last.get("num_ctx") or options.get("num_ctx") == last.get("num_ctx"):   # never a context resize
            text, called = await _call(loop, [*messages, {"role": "user", "content": prompt}], loop._tool_schemas(),
                                       {**options, **sampling}, "candidate_fix")
            if text.strip() and not called:
                return text, "chat"
        return "", "chat"
    num_ctx = int(last.get("num_ctx") or getattr(model, "context_length", 0) or 8192)
    text, _ = await _call(loop, [{"role": "user", "content": prompt}], None, {"num_ctx": num_ctx, **sampling},
                          "candidate_fix")
    return text, "standalone"


async def run(loop, trigger: Trigger, turn: Any = None, options: dict | None = None,
              copies_factory=None) -> Outcome | None:
    """The whole run (module docstring). None = nothing localized to change (nothing recorded but the trace)."""
    from engine.coding.strategies.agentless_patches import code_context
    from engine.coding.strategies.candidate_fixes_apply import apply_chosen, notes, record
    from engine.llm.context.context_builder import estimate_text_tokens

    started = time.monotonic()
    root = Path(loop._ctx.project_root)
    localization = getattr(loop, "localization", None)
    code, contents = code_context(root, localization) if localization is not None else ("", {})
    editable = _editable(loop, contents)
    if not editable:
        from engine.coding.strategies.candidate_fixes_apply import trace
        trace(loop, "nothing localized that a candidate may change: the normal loop")
        return None
    if editable != contents:                              # the code shown is only what a candidate may change
        from types import SimpleNamespace
        keep = set(editable)
        code, editable = code_context(root, SimpleNamespace(
            ranges=[r for r in getattr(localization, "ranges", None) or [] if r.path in keep],
            files=[f for f in getattr(localization, "files", None) or [] if f.path in keep]))
    contents = editable
    request = _request_text(loop)
    related = related_tests(loop, trigger)
    most, share, max_s = _settings(loop)
    gen_tps, prefill_tps = _speeds(loop)
    test_s = _test_seconds(loop)
    sample = _prompt(trigger, request, code, 1, most, [], standalone=False)
    budget = plan_budget(left_s=time_left(loop), gen_tps=gen_tps, prefill_tps=prefill_tps,
                         prompt_tokens=estimate_text_tokens(sample) + CHAT_EXTRA_TOKENS, test_s=test_s,
                         baseline=bool(related), share=share, max_s=max_s, max_count=most)
    outcome = Outcome(budget)
    if budget.count < MIN_CANDIDATES:                     # no model call: the turn goes on exactly as before
        outcome.reason = budget.reason
        record(loop, outcome, trigger)
        return outcome
    from engine.coding.strategies.agentless import _Copies
    copies = (copies_factory or _Copies)(loop)
    deadline = started + budget.slice_s
    rewarm = getattr(turn, "prompt_eval_count", None) or getattr(turn, "estimated_tokens", 0) or 0
    try:
        await _sample_and_check(loop, outcome, trigger, request, code, contents, related, copies, deadline, test_s,
                                int(rewarm) / budget.prefill_tps)
    finally:
        await copies.close()
    outcome.chosen = select(outcome.candidates)
    if outcome.chosen is not None:
        outcome.applied, why = await apply_chosen(loop, outcome.chosen, contents)
        outcome.reason = "applied" if outcome.applied else why
    else:
        outcome.reason = "none passed"
    outcome.elapsed_s = time.monotonic() - started
    notes(loop, outcome, trigger)
    record(loop, outcome, trigger)
    return outcome


def related_tests(loop, trigger: Trigger) -> list[str]:
    """The localization's test files other than the trigger's (at most MAX_RELATED): a candidate must keep them."""
    root, localization = Path(loop._ctx.project_root), getattr(loop, "localization", None)
    own = {x.split("::")[0] for x in trigger.targets}
    return [t for t in (getattr(localization, "tests", None) or [])
            if (root / t).is_file() and t.split("::")[0] not in own][:MAX_RELATED]


async def check_one(loop, trigger: Trigger, candidate: Candidate, copies_factory=None) -> None:
    """One candidate written elsewhere (the second opinion, second_opinion.py) checked like these: its own isolated
    copy, the trigger's targets and the related tests against their baseline; the result is set on the candidate."""
    from engine.coding.strategies.agentless import _Copies

    related = related_tests(loop, trigger)
    copies = (copies_factory or _Copies)(loop)
    try:
        baseline = await _baseline(copies, trigger, related) if related else None
        await _validate(copies, candidate, trigger, related, baseline)
    finally:
        await copies.close()


async def _sample_and_check(loop, outcome: Outcome, trigger: Trigger, request: str, code: str,
                            contents: dict[str, str], related: list[str], copies, deadline: float,
                            test_s: float | None, rewarm_s: float = 0.0) -> None:
    """The candidates one after another, each checked as it comes (rewarm_s: the chat prompt re-read after a
    standalone prompt, taken from the slice when the candidates leave the continuation)."""
    from engine.coding.strategies.agentless_checks import static_problems
    from engine.coding.strategies.agentless_patches import apply_blocks, parse_blocks, unified_diff
    from engine.coding.workspace.edit_guard import check_edit
    from engine.llm.context.context_builder import estimate_text_tokens

    root = Path(loop._ctx.project_root)
    budget, count = outcome.budget, outcome.budget.count
    baseline = await _baseline(copies, trigger, related) if related else None
    original_lint: dict[str, list[str]] | None = None
    chat = True
    for number in range(1, count + 1):
        standalone = not chat
        prompt = _prompt(trigger, request, code, number, count, outcome.candidates, standalone)
        tokens = num_predict(deadline - time.monotonic(), budget, estimate_text_tokens(prompt), test_s)
        if not tokens:
            outcome.reason = f"the time slice ended after {number - 1} candidate(s)"
            break
        temperature, approach = framing(number)
        candidate = Candidate(number, temperature, approach, tokens=tokens)
        outcome.candidates.append(candidate)
        await _status(loop, number, count, contents)
        began = time.monotonic()
        try:
            answer, candidate.via = await _ask(loop, prompt, temperature, SEED_BASE + number, tokens, chat)
            if not answer and chat:                       # a tool call or nothing: standalone from now on
                chat, deadline = False, deadline - rewarm_s
                prompt = _prompt(trigger, request, code, number, count, outcome.candidates[:-1], True)
                tokens = num_predict(deadline - time.monotonic(), budget, estimate_text_tokens(prompt), test_s)
                if not tokens:
                    candidate.problem = "no room left for a standalone prompt"
                    break
                candidate.tokens = tokens
                answer, candidate.via = await _ask(loop, prompt, temperature, SEED_BASE + number, tokens, False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            candidate.problem = f"no answer ({type(exc).__name__})"
            continue
        finally:
            candidate.seconds = time.monotonic() - began
        candidate.hypothesis = hypothesis_of(answer)
        changed, problem = apply_blocks(contents, parse_blocks(answer))
        if problem or not changed:
            candidate.problem = problem or "the fix changes nothing"
            continue
        candidate.files, candidate.diff = changed, unified_diff(contents, changed)
        twin = next((c for c in outcome.candidates[:-1] if c.files == changed), None)
        if twin is not None:                              # an identical retry: never run again
            candidate.twin_of, candidate.problem = twin.number, f"the same fix as candidate {twin.number}"
            continue
        refusal = next((r for r in (check_edit(root / p, contents[p], t) for p, t in changed.items()) if r), None)
        if refusal:
            candidate.problem = "syntax error: " + refusal.splitlines()[0][:160]
            continue
        if original_lint is None:
            from engine.coding.analysis.diagnostics import diagnose_file
            original_lint = {path: await diagnose_file(root / path, limit=None) for path in contents}
        candidate.problem = (await static_problems(changed, original_lint))[0]
        if candidate.problem:
            continue
        await _validate(copies, candidate, trigger, related, baseline)


async def _status(loop, number: int, count: int, contents: dict[str, str]) -> None:
    try:
        from engine.core.i18n import msg
        name = ", ".join(PurePosixPath(p).name for p in sorted(contents)[:2])
        await loop._ctx.status(msg("Attempt {number} of {count}: generating a version of {name}", number=number,
                                   count=count, name=name))
    except Exception as exc:
        logger.debug("Candidate status not shown: %s", exc)


async def _baseline(copies, trigger: Trigger, related: list[str]) -> dict | None:
    """The related tests on the unchanged code: {failures, names} (None when they did not run)."""
    from engine.coding.strategies.agentless_checks import summed
    try:
        results, _ = await copies.run(dict(trigger.files), related)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.info("Candidate fixes: baseline of the related tests not run: %s", exc)
        return None
    total = summed(results, related)
    return None if total is None else {"failures": total["failed"] + total["errors"],
                                       "names": total.get("failing_names")}


async def _validate(copies, candidate: Candidate, trigger: Trigger, related: list[str], baseline: dict | None) -> None:
    """Runs the candidate in a fresh isolated copy: the reproduction / named tests and the related tests."""
    from engine.agents.specialists.arena_runner.scoring import reproduction_passed
    from engine.coding.strategies.agentless_checks import must_pass, not_passing, summed
    from engine.coding.strategies.arena import introduced_failures
    from engine.coding.verification import same_test

    files = {**trigger.files, **candidate.files}
    try:
        runs, _ = await copies.run(files, [*trigger.targets, *related])
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # one copy that cannot be made or run: the others still count
        candidate.problem = f"not validated ({type(exc).__name__})"
        return
    candidate.validated = True
    if trigger.kind == "reproduction":
        candidate.repro_ok = reproduction_passed(runs.get(trigger.targets[0]), trigger.test_names)
    else:
        total = summed(runs, trigger.targets)
        fates = must_pass(runs, trigger.targets, trigger.targets)
        candidate.named_ok = bool(total is not None and not (total["failed"] or total["errors"])
                                  and not not_passing(fates) and same_test.proven(fates))
    if related:
        total = summed(runs, related)
        if total is None:
            candidate.introduced = ["the related tests did not run"] if baseline is not None else []
        elif baseline is not None:
            broke, names = introduced_failures(total["failed"] + total["errors"], total.get("failing_names"),
                                               baseline["failures"], baseline["names"])
            candidate.introduced = (names or [f"{total['failed'] + total['errors']} failing tests"]) if broke else []
        elif total["failed"] or total["errors"]:
            candidate.introduced = list(total.get("failing_names") or ["the related tests fail"])


__all__ = ["Outcome", "Trigger", "after_step", "check_one", "enabled", "find_trigger", "related_tests",
           "reproduction_trigger", "run", "time_left"]
