"""
Glue between the agent loop and the verification session (kept here so agent_loop.py has one-line hooks).

  create_session(loop)            at the start of a main coding turn on an open project (None otherwise)
  before_tool_calls(loop, calls)  baseline before the first edit (with agent.impact_preview, the impact list of the
                                  files about to change first: impact_preview.py); debounced impact run when the model
                                  stopped editing (and is not running the tests itself); static checks of the
                                  files of the edit batch (new problems only, static_checks.py)
  observe(loop, call, result)     edits, run_tests results and test/build/lint shell commands -> evidence
  turn_end_gate(loop)             final verification; True = blocking findings given back to the model (then, when
                                  nothing blocks, the targeted checks of delivery_evidence.end_gate, once)
                                  (at most MAX_FIX_ROUNDS times per turn; weakened pre-existing tests, once:
                                  integrity_guard.py); at "thorough" the surviving mutants
                                  of the changed lines are given back ONCE to strengthen the tests
  mask_tool_output(result)        EVERY tool output (any chat, any level): secrets masked before the output is
                                  shown, stored or given to the model (security_gate.mask_secrets)
  acceptance_first(loop, text)    feature / bug turns with a requirements checklist at standard+: note asking for
                                  the acceptance tests BEFORE the implementation, in the PROJECT's tests folder
                                  (acceptance.py; the red/green proof and the impact runs check them), with the
                                  Intent Contract's input -> output examples as the first test cases; performance
                                  goals without a metric: the measure-first note (intent_checks.py)
"""

from __future__ import annotations

import asyncio
import logging
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from engine.agents.modes.edits import FILE_CHANGING_TOOLS, changed_paths, is_file_change, may_change_files
from engine.agents.runs import turn_cost
from engine.coding.verification import command_changes, repeated_answer
# Acceptance-tests-first note and its helpers live in acceptance.py; re-exported here for their callers
from engine.coding.verification.acceptance import ACCEPTANCE_NOTE, BUG_REQUEST, EXAMPLES_TITLE  # noqa: F401
from engine.coding.verification.acceptance import FEATURE_REQUEST, acceptance_first, example_lines  # noqa: F401
from engine.coding.verification.acceptance import REFACTOR_REQUEST  # noqa: F401 (localization of refactor turns)
from engine.coding.verification.acceptance import negative_example_inputs
from engine.coding.verification.app_check import sandboxed_launcher
from engine.coding.verification.evidence import RunRecord
from engine.coding.verification.run_counts import go_packages_ok, only_files_passed, run_counts, script_of_tests  # noqa: F401
from engine.coding.verification.frameworks import configured_command
from engine.coding.verification.session import LEVELS, MAX_FIX_ROUNDS, OFF, VerificationSession
from engine.coding.verification.session_report import NEW_TESTS_MUTANTS, NEW_TESTS_MUTATION_S
from engine.core.service_views import SettingsView

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

EDITING_TOOLS = FILE_CHANGING_TOOLS                      # one shared definition (engine/agents/modes/edits.py)
SHELL_TOOLS = {"run_shell", "shell_session"}
EXIT_CODE = re.compile(r"Exit code: (-?\d+)")
REGISTRY_ATTRIBUTE = "_verification_sessions"


# --------------------------------------------------------------------------- #
# Shell commands: which tool a command really runs, and whether its exit code is that tool's
# --------------------------------------------------------------------------- #

# Words that run the next word as the command (with their own options skipped)
COMMAND_WRAPPERS = {"env", "time", "nice", "ionice", "timeout", "command", "exec", "nohup", "stdbuf", "xvfb-run",
                    "builtin", "then", "do", "else", "!"}
# "<runner> run <command>" launchers of a project environment
RUN_LAUNCHERS = {"uv", "poetry", "pipenv", "pdm", "hatch", "rye", "conda", "mamba", "micromamba", "pixi"}
WRAPPER_ARGUMENTS = {"timeout": 1, "nice": 0, "ionice": 0}          # positional arguments before the command
OPTION_WITH_VALUE = {"-n", "-s", "-k", "-c", "-u", "-e", "-o", "--signal", "--kill-after", "--adjustment"}
TEST_RUNNERS = {"pytest", "py.test", "jest", "vitest", "tox", "nox", "mocha", "rspec", "phpunit", "ctest"}
LINT_RUNNERS = {"ruff", "flake8", "pylint", "mypy", "pyright", "eslint", "golangci-lint"}
BUILD_RUNNERS = {"webpack", "mvn", "gradle", "gradlew"}
NOT_A_RUN = {"--collect-only", "--co", "--version", "-V", "--help", "-h", "--list", "--listTests", "--list-tests",
             "--showConfig", "--fixtures", "--markers"}
CONTROL = {";", "&&", "||", "|", "&", "|&", "(", ")", ";;"}
PIPEFAIL = re.compile(r"\bset\s+(-\w*o\s+pipefail|-o\s+pipefail|-\w*e\w*o\s+pipefail)|\bpipefail\b")


@dataclass
class ShellRun:
    kind: str = ""                     # test | lint | build | "" (not a verification command)
    exit_code_reliable: bool = True    # the command's exit code is the exit code of that tool


def _segments(command: str) -> list[tuple[list[str], str]]:
    """Simple commands of a shell line with the operator that follows each one ("" at the end)."""
    text = (command or "").replace("\\\n", " ")
    try:
        lexer = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:                                    # unbalanced quotes: a rough split is enough
        tokens = re.findall(r"\|\||&&|\|&|[;|&()]|[^\s;|&()]+", text.replace("\n", " ; "))
    segments: list[tuple[list[str], str]] = []
    current: list[str] = []
    for token in tokens:
        if token in CONTROL:
            if current:
                segments.append((current, token))
                current = []
            elif segments and token not in ("(", ")"):
                segments[-1] = (segments[-1][0], token)
            continue
        current.append(token)
    if current:
        segments.append((current, ""))
    return segments


def _command_words(words: list[str]) -> list[str]:
    """The words of a simple command from the program actually run (env assignments and wrappers skipped)."""
    index = 0
    while index < len(words):
        word = words[index]
        base = word.rsplit("/", 1)[-1]
        if re.fullmatch(r"[A-Za-z_]\w*=.*", word) or word in ("{", "}"):
            index += 1
            continue
        if base in COMMAND_WRAPPERS:
            index += 1
            while index < len(words) and words[index].startswith("-"):
                index += 2 if words[index] in OPTION_WITH_VALUE else 1
            while index < len(words) and re.fullmatch(r"[A-Za-z_]\w*=.*", words[index]):
                index += 1                                # env NAME=value cmd
            index += WRAPPER_ARGUMENTS.get(base, 0)       # timeout 60 cmd
            continue
        if base in RUN_LAUNCHERS and "run" in words[index + 1:index + 6]:
            index = words.index("run", index + 1) + 1
            while index < len(words) and words[index].startswith("-"):
                index += 2 if words[index] in OPTION_WITH_VALUE else 1
            continue
        if base in ("npx", "bunx", "pnpx"):
            index += 1
            while index < len(words) and words[index].startswith("-"):
                index += 1
            continue
        return words[index:]
    return []


def _kind_of(words: list[str]) -> str:
    words = _command_words(words)
    if not words:
        return ""
    program = words[0].rsplit("/", 1)[-1]
    rest = words[1:]
    if re.fullmatch(r"python[\d.]*|pypy[\d.]*", program) and len(rest) >= 2 and rest[0] == "-m":
        program, rest = rest[1], rest[2:]
        if program in ("pytest", "unittest"):
            return "" if any(arg in NOT_A_RUN for arg in rest) else "test"
        if program == "build":
            return "build"
        return "lint" if program in LINT_RUNNERS else ""
    if any(arg in NOT_A_RUN for arg in rest):
        return ""
    first = rest[0] if rest else ""
    if program in TEST_RUNNERS or script_of_tests(program, rest):
        return "test"
    if program in ("npm", "yarn", "pnpm", "bun"):
        script = rest[1] if first == "run" and len(rest) > 1 else first
        if script == "test" or script.startswith("test:"):
            return "test"
        return "build" if script == "build" else ""
    if program in ("go", "cargo", "deno", "dotnet"):
        if first == "test":
            return "test"
        if (program, first) in (("go", "vet"), ("cargo", "clippy")):
            return "lint"
        return "build" if first == "build" else ""
    if program == "node":
        return "test" if first == "--test" else ""
    if program in ("make", "gmake"):
        targets = [arg for arg in rest if not arg.startswith("-") and "=" not in arg]
        return "test" if any(t in ("test", "tests", "check") for t in targets) else "build"
    if program in LINT_RUNNERS:
        return "lint"
    if program in ("black", "prettier"):
        return "lint" if "--check" in rest else ""
    if program == "tsc":
        return "lint" if "--noEmit" in rest else "build"
    if program == "vite":
        return "build" if first == "build" else ""
    if program == "cmake":
        return "build" if "--build" in rest else ""
    if program in BUILD_RUNNERS:
        return "test" if first == "test" else "build"
    return ""


def classify_shell_run(command: str) -> ShellRun:
    """
    Kind of the first test / lint / build tool the command runs (priority test > lint > build) and whether the
    exit code of the whole command is that tool's: a later `|` (without pipefail), `;` or `||` replaces it.
    """
    segments = _segments(command)
    found: tuple[int, str] | None = None
    for priority in ("test", "lint", "build"):
        for index, (words, _) in enumerate(segments):
            if _kind_of(words) == priority:
                found = (index, priority)
                break
        if found:
            break
    if found is None:
        return ShellRun()
    index, kind = found
    pipefail = bool(PIPEFAIL.search(command or ""))
    reliable = True
    for _, operator in segments[index:]:
        if operator in (";", "||", "&") or (operator in ("|", "|&") and not pipefail):
            reliable = False
            break
    return ShellRun(kind=kind, exit_code_reliable=reliable)


# --------------------------------------------------------------------------- #
# Registry: the session of the current turn of each chat (the run_tests tool reads it)
# --------------------------------------------------------------------------- #

def _registry(services: SettingsView) -> dict[str, VerificationSession]:
    registry = getattr(services, REGISTRY_ATTRIBUTE, None)
    if registry is None:
        registry = {}
        try:
            setattr(services, REGISTRY_ATTRIBUTE, registry)
        except AttributeError:
            pass
    return registry


def session_for(context: "ToolContext") -> VerificationSession | None:
    """Verification session of the chat's current turn (None when verification is not active)."""
    services = getattr(context, "services", None)
    if services is None:
        return None
    return _registry(services).get(getattr(context, "conversation_id", ""))


def register(services: SettingsView, conversation_id: str, session: VerificationSession | None) -> None:
    registry = _registry(services)
    previous = registry.pop(conversation_id, None)
    if previous is not None and previous is not session:
        previous.cleanup()
    if session is not None:
        registry[conversation_id] = session


# --------------------------------------------------------------------------- #
# Session creation
# --------------------------------------------------------------------------- #

def sandboxed_executor(context: "ToolContext", writable: list[Path]):
    """Runs the test commands in the same sandbox as run_tests (writes only in the project, the chat and the work dir)."""
    async def execute(command: list[str], cwd: Path, timeout_s: float, env: dict[str, str]) -> tuple[int, str]:
        from engine.sandbox.core import PURPOSE_TESTS, plan_for, run_sandboxed

        plan = plan_for(context, purpose=PURPOSE_TESTS, writable=[cwd, *writable], cwd=cwd, timeout_s=timeout_s,
                        include_project=False)
        from engine.sandbox.core import warm_tests
        agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
        run = await run_sandboxed(plan, command, cwd, timeout_s, extra_env=env, workspace=context.workspace,
                                  label=" ".join(command)[:200], warm=warm_tests.enabled(agent))
        return run.code, run.output + (f"\n{run.note()}" if run.exit_reason else "")
    return execute


def verification_level(settings, context=None) -> str:
    """Level of the turn: the one resolved by the chat runner (project > user > settings), else agent.verification."""
    for candidate in (getattr(context, "verification_level", None), getattr(settings, "verification", None)):
        if candidate is False:
            return OFF                                        # unquoted `off` in YAML is False: it means off
        level = str(candidate or "").strip().lower()
        if level in LEVELS:
            return level
    return "standard"


def security_options(settings) -> dict:
    """Options of the security gate and of the mutation testing (agent.security_* / agent.mutation_* settings)."""
    return {"license_allow": list(getattr(settings, "security_license_allow", None) or []),
            "license_blocking": bool(getattr(settings, "security_license_blocking", False)),
            "mutation_max_mutants": int(getattr(settings, "mutation_max_mutants", 20) or 20),
            "mutation_max_s": float(getattr(settings, "mutation_max_s", 240) or 240),
            "mutation_on_new_tests": bool(getattr(settings, "mutation_on_new_tests", True)),
            "mutation_standard_mutants": int(getattr(settings, "mutation_standard_mutants", NEW_TESTS_MUTANTS)
                                             or NEW_TESTS_MUTANTS),
            "mutation_standard_max_s": float(getattr(settings, "mutation_standard_max_s", NEW_TESTS_MUTATION_S)
                                             or NEW_TESTS_MUTATION_S)}


def _project_trusted(root: Path, settings) -> bool:
    from engine.coding.workspace.project_trust import local_tools_allowed
    return local_tools_allowed(root, settings)


def verification_work_dir(services: "SettingsView", context) -> Path:
    """
    The turn's verification work folder, created: data/verification/work/<chat>, or in a temporary chat
    (docs/TEMPORARY_CHAT.md) the chat's own tmp/verification (the write guard refuses the data folder: the failing-test
    pre-fetch and the spectrum localization hit PermissionError there, bench 2026-12-12 v2/12).
    """
    from engine.core.temporary_scope import current as temporary_chat
    temporary = temporary_chat()
    work_dir = (Path(temporary.tmp_dir) / "verification" if temporary is not None
                else Path(services.settings.paths.data_dir) / "verification" / "work" / context.conversation_id)
    work_dir.mkdir(parents=True, exist_ok=True)
    return work_dir


def create_session(loop) -> VerificationSession | None:
    """A session for the main coding turn on an open project with computer access; None otherwise."""
    config, context, services = loop._config, loop._ctx, loop._services
    try:
        if not (config.coding and config.stream_to_user):
            return None
        if (not context.project_root or not context.computer_access or context.restricted or context.plan_mode
                or getattr(context, "effort", "normal") == "fast"):
            return None
        settings = services.settings.agent
        level = verification_level(settings, context)
        if level == OFF:
            return None
        root = Path(context.project_root).resolve()
        if not root.is_dir():
            return None
        base = Path(services.settings.paths.data_dir) / "verification"
        from engine.core.temporary_scope import current as temporary_chat
        temporary = temporary_chat()
        work_dir = verification_work_dir(services, context)
        session = VerificationSession(
            root, level=level, max_seconds=float(getattr(settings, "verification_max_s", 0) or 0),
            python=str(settings.python_executable),
            configured_command=configured_command(root, str(getattr(settings, "verification_command", "") or "")),
            store_dir=base / "history", work_dir=work_dir,
            executor=sandboxed_executor(context, [root, work_dir]),
            checkpoints=getattr(services, "checkpoints", None), conversation_id=context.conversation_id,
            status=context.status, launcher=sandboxed_launcher(context, [root, work_dir]),
            screenshot_dir=context.workspace / "outputs",
            register_file=lambda path: services.files.register(context.conversation_id, path, origin="generated"),
            security=security_options(settings),
            light_baseline=bool(getattr(settings, "verification_light_baseline", False)),
            test_integrity=bool(getattr(settings, "test_integrity_guard", True)), keep_history=temporary is None,
            # the project's own linters (node_modules eslint / tsc) only in a project the user trusts
            local_tools=lambda: _project_trusted(root, services.settings))
        # a test failing on an import / syntax error is not re-run alone to check if it is flaky (session_runs.py)
        session.skip_deterministic_reruns = bool(getattr(settings, "flaky_rerun_skip_deterministic", True))
        from engine.coding.verification.small_turn import mutation_sample   # agent.mutation_small_models
        session.mutation_wanted = lambda text: mutation_sample(settings, config.model, text)
        session.parallel_final = bool(getattr(settings, "verification_parallel_final", True))
        if getattr(session, "static", None) is not None:
            session.static.type_checks = str(getattr(settings, "type_checks", "standard") or "standard")   # mypy / pyright level
        desktop = getattr(services.settings, "desktop_agent", None)    # DESK-16: the desktop agent checks the window
        if getattr(desktop, "enabled", False) is True and getattr(desktop, "visual_handoff", False) is True:
            from engine.coding.verification.visual_handoff import attach
            attach(session, services.settings, context)
    except Exception as exc:                                  # verification is a help: never break the turn
        logger.warning("Verification session not created: %s", exc)
        return None
    register(services, context.conversation_id, session)
    return session


# --------------------------------------------------------------------------- #
# Hooks
# --------------------------------------------------------------------------- #

def _call_path(loop, call: dict) -> Path | None:
    raw = str((call.get("arguments") or {}).get("path") or "").strip()
    if not raw:
        return None
    from engine.coding.workspace.paths import resolve_code_path
    return resolve_code_path(raw, loop._ctx)


def _runs_tests(call: dict) -> bool:
    if call["name"] == "run_tests":
        return True
    return call["name"] in SHELL_TOOLS and classify_command(str((call.get("arguments") or {}).get("command") or "")) == "test"


async def before_tool_calls(loop, calls: list[dict]) -> None:
    session: VerificationSession | None = getattr(loop, "verification", None)
    if session is None:
        return
    try:
        from engine.coding.verification.early_baseline import settle
        await settle(session, calls)                              # the baseline started at step 1 ends first
        await command_changes.start(session, calls)
        edits = [call for call in calls if may_change_files(call["name"])]
        if edits:
            paths = [p for p in (_call_path(loop, call) for call in edits) if p is not None]
            agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
            if not session.changed and getattr(agent, "impact_preview", False) is True:
                from engine.coding.verification.impact_preview import before_first_edit   # EV-6: impact before the edit
                await session.framework()                         # detected once, before both read it
                await asyncio.gather(before_first_edit(loop, session, edits, paths), session.before_edit(paths))
            else:
                await session.before_edit(paths)
            from engine.coding.analysis.failing_test_reproduced import from_baseline
            from_baseline(loop, session)                          # the named failing test red in the baseline
            return
        if session.impact_due and not any(_runs_tests(call) for call in calls):
            report = await session.run_impact()                 # the model stopped editing: test the batch
            note = report.note_for_model() if report else ""
            if note:
                loop.add_note(note)
        if session.static_due:                                  # ... and lint / type-check the files of the batch
            from engine.coding.verification.static_checks import note_for_model as static_note
            outcome = await session.run_static()
            agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
            quiet = getattr(agent, "coding_quiet_notes", False)
            note = static_note(outcome) if outcome.errors or not quiet else ""    # style waits for the final card
            if note:
                loop.add_note(note)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Verification before the tool calls failed: %s", exc)


def classify_command(command: str) -> str:
    """test | lint | build | "" for a shell command (anchored on the command words, not on any mention)."""
    return classify_shell_run(command).kind


def observe(loop, call: dict, result) -> None:
    session: VerificationSession | None = getattr(loop, "verification", None)
    if session is None:
        return
    try:
        name = call["name"]
        if is_file_change(name, result):                 # edit tools, replace_symbol, refactor (several files)
            from engine.coding.workspace.paths import resolve_code_path
            for raw in changed_paths(name, call.get("arguments"), result):
                path = resolve_code_path(str(raw), loop._ctx)
                session.note_edit(path)
                _version_check(loop, session, path)
                _secret_check(loop, session, path)
        elif name in EDITING_TOOLS:
            return                                        # failed edit or refactor preview: nothing changed
        elif name in ("read_file", "forge_issue"):          # a spec / an issue the turn reads (LAB-3 requirements)
            from engine.coding.verification.properties.sources import note_read
            note_read(session, call, result)
        elif name == "run_tests":
            record = getattr(result, "test_record", None)
            if isinstance(record, RunRecord) and Path(getattr(result, "test_root", session.root)).resolve() == session.root:
                session.note_run(record)
        elif name in SHELL_TOOLS:
            command = str((call.get("arguments") or {}).get("command") or "")
            match = EXIT_CODE.search(result.output or "")
            code = int(match.group(1)) if match else (0 if result.ok else 1)
            record = shell_record(command, code, result.output or "", name)
            if record is not None:
                _note_shell_run(session, record)
        if getattr(session, "measure_requested", False):
            from engine.coding.verification.intent_checks import observe_measurement
            observe_measurement(session, call, result)       # P10: measured before the first / after the last edit
    except Exception as exc:
        logger.warning("Verification bookkeeping failed for %s: %s", call.get("name"), exc)


def shell_record(command: str, exit_code: int, output: str, tool: str = "run_shell") -> RunRecord | None:
    """
    Evidence of a test / build / lint command the model ran in a shell, or None when it proves nothing:
      - the command must RUN a known tool (first command word after env/time/nice/uv run...), not just mention it
        (`grep -rn pytest .`, `pip install pytest` and `pytest --collect-only` are not test runs);
      - the exit code counts only when it is the tool's own (`pytest | tail`, `pytest; echo`, `pytest || true`
        report another command's code, unless `set -o pipefail` covers the pipe);
      - a test command counts as passing only with test counts in its output (pytest / jest / cargo / unittest / node
        summaries) or with go's "ok <package>" lines; without counts it is "unknown" and is not recorded, unless its own exit code is non-zero.
    """
    run = classify_shell_run(command)
    if not run.kind:
        return None
    reliable = run.exit_code_reliable
    note = "run by the model with " + tool
    if run.kind == "test":
        counts = run_counts(output)
        if "--test-name-pattern" in command and only_files_passed(output):
            return None                                   # the filter matched no test
        if not counts and reliable and exit_code == 0 and go_packages_ok(output):
            return RunRecord(kind="test", source="shell", command=command[:500], exit_code=0, note=note)
        if counts:
            failing = int(counts.get("failed") or 0) + int(counts.get("errors") or 0)
            code = exit_code if reliable and (exit_code != 0 or not failing) else (1 if failing else 0)
            return RunRecord(kind="test", source="shell", command=command[:500], exit_code=code, counts=counts,
                             timed_out=reliable and exit_code == -1, note=note)
        if not reliable or exit_code == 0:
            return None                                   # unknown: no test counts, no failing exit code of its own
        return RunRecord(kind="test", source="shell", command=command[:500], exit_code=exit_code,
                         timed_out=exit_code == -1, note=note)
    if not reliable:
        return None                                       # build / lint behind a pipe: the exit code is not theirs
    return RunRecord(kind=run.kind, source="shell", command=command[:500], exit_code=exit_code,
                     timed_out=exit_code == -1, note=note)


def _note_shell_run(session: VerificationSession, record: RunRecord) -> None:
    """Shell runs are evidence, but never satisfy the impact debounce: they may have run any subset of tests."""
    impact_generation = session._impact_generation
    pending = set(session._changed_since_impact)
    session.note_run(record)
    session._impact_generation = impact_generation
    session._changed_since_impact.update(pending)


def _version_check(loop, session: VerificationSession, path: Path) -> None:
    """Code newer than the installed versions (coding/environment.py; facts already cached: no subprocess here)."""
    from engine.coding.workspace.environment import version_note

    resolved = Path(path).resolve()
    original = session._snapshots.get(resolved)
    note = version_note(session.root, resolved, original)
    warned = session.__dict__.setdefault("_version_warned", set())
    if note and note not in warned:
        warned.add(note)
        loop.add_note(note)


def _secret_check(loop, session: VerificationSession, path: Path) -> None:
    """A secret written by this edit: told to the model right away (blocking again at the end of the turn)."""
    from engine.coding.verification.security_gate import secret_note

    note = secret_note(session.secrets_after_edit(path))
    if note:
        loop.add_note(note)


def mask_tool_output(result) -> int:
    """Masks the secrets of a tool output in place (every tool, every chat); returns how many were masked."""
    output = getattr(result, "output", None)
    if not isinstance(output, str) or not output:
        return 0
    try:
        from engine.coding.verification.security_gate import mask_secrets
        masked, hits = mask_secrets(output)
    except Exception as exc:                                  # a help: never breaks the tool result
        logger.warning("Secret masking failed: %s", exc)
        return 0
    if hits:
        result.output = (masked + f"\n[{len(hits)} secret value(s) masked in this output. Never write secrets into "
                         "files: read them from environment variables or a secret store.]")
    return len(hits)


async def turn_end_gate(loop) -> bool:
    """Final verification when the model wants to finish; True = it must keep working on the blocking findings."""
    session: VerificationSession | None = getattr(loop, "verification", None)
    await command_changes.sync(loop)                         # a background command may still have changed files
    if session is None or session.generation == 0:
        return False
    if session.final_generation == session.generation:
        return repeated_answer.gate(loop, session)
    try:
        if hasattr(session, "negative_examples"):            # red/green: the request's negative examples (acceptance.py)
            session.negative_examples = negative_example_inputs(loop) or session.negative_examples
        if hasattr(session, "request_text"):                 # test integrity: does the person ask to change tests?
            session.request_text = str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")
        report = await session.finalize()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Final verification failed: %s", exc, exc_info=True)
        from engine.agents.review.evidence_port import record_check_crash
        record_check_crash(loop, "final verification", exc)        # "not verified", never a silent clean finish
        return False
    if report is None:
        return await _blueprint_end(loop)
    summary = session.evidence.summary()
    if summary["tests_ran_after_last_edit"]:
        loop.tests_after_last_edit = True                    # the code verifier does not run them again
        loop.last_test_ok = summary["tests_status"] in ("passed", "only_pre_existing_failures")
    if report.blocking and session.fix_rounds < MAX_FIX_ROUNDS:
        session.fix_rounds += 1
        turn_cost.mark(loop, "verification_fix")       # the fix round's cost (measurement only)
        loop.add_note(report.note_for_model(fix=True))
        if hasattr(session, "spend_integrity_block"):
            session.spend_integrity_block(report)            # weakened tests block the end once only
        return True
    if not report.blocking:
        note = session.mutation_note()                       # thorough: surviving mutants, once per turn
        if note:
            turn_cost.mark(loop, "mutation_note")
            loop.add_note(note)
            return True
        from engine.coding.verification import delivery_evidence
        if await delivery_evidence.end_gate(loop, session):     # PC-8.7: targeted checks, edited tests' reason (once)
            return True
        return await _blueprint_end(loop)
    return False


async def _blueprint_end(loop) -> bool:
    """The blueprint's proofs when the model wants to finish (engine/coding/blueprint/work.at_end; none: False)."""
    if getattr(loop, "blueprint_turn", None) is None:
        return False
    from engine.coding.blueprint import work
    return await work.at_end(loop)
