"""
Did a command after the last edit fail, and has it not passed since? Read by the final gate (final_gate.py).
The last command first; then an earlier build / test / lint run hidden by a later success (unpassed_command.py).

An error text alone missed every failure of `go build`, `go test`, `tsc`, `node --test`, `gcc`, `javac`, `jest`,
`eslint`, `make` (audit 2026-12-25), and the exit code alone is wrong for `grep`, `diff` or `test`, where 1 is an answer. So:

  the command is a known build / test / lint runner       its non-zero exit code is a failure
  a runner together with another program                    a failure only with an error line of a compiler
    or test runner (`gcc a.c -o a && ./a`, `pytest | grep x`, `go run .`)
  anything else, or the exit code is not the command's     an error in the output (ERROR_SIGN), as before
    (`a; b`, `a || b`, a pipe without pipefail)

Not a failure of the code: a tool, script or target that does not exist, no test found, no network, a stopped command.
The command line comes from the chat's stored calls (the loop keeps only the names and the outputs).

A failure that was already there blocks the end in the first round only, then it is stated: the same command failed with
the same errors before the first edit of the turn, only tests of the baseline fail, or a style checker names no changed file.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.coding.verification.run_counts import declares_no_tests, failing_tests

logger = logging.getLogger(__name__)

COMMAND_TOOLS = frozenset({"run_python", "run_shell", "shell_session", "python_session"})
SHELL_TOOLS = frozenset({"run_shell", "shell_session"})
EXIT_CODE = re.compile(r"^Exit code: (-?\d+)", re.M)
ERROR_SIGN = re.compile(r"Traceback \(most recent call last\)|^[ \t]*(?:[\w.]*(?:Error|Exception)\b|FAILED\b|npm ERR!|"
                        r"error(?:\[E\d+\])?:|error TS\d+)|^thread '[^'\n]*' (?:\(\d+\) )?panicked at |^panic: ", re.M)
# Error lines only a compiler or a test runner prints (never a warning: `gcc -Wall a.c && ./a` may exit 1 by design)
RUNNER_ERROR = re.compile(
    r"^[^\s:(]+(?::\d+){1,2}:? (?:- )?(?:fatal )?error\b|^[^\s:(]+\(\d+,\d+\): error\b|^[^\s:]+\.go:\d+:\d+: |"
    r"undefined reference to |^[ \t]*--- FAIL: |^[ \t]*FAIL[ \t]+\S|^not ok \d|^[ \t]*● \S|"
    r"^g?make(?:\[\d+\])?: \*\*\* |^[ \t]+\d+:\d+[ \t]+error\s|^test \S+ \.\.\. FAILED", re.M)
# The command could not be made: nothing the code can answer for
NOT_THE_CODE = re.compile(
    r"Missing script|No rule to make target [^,\n]{1,200}\.(?:\s+Stop|$)|no such (?:sub)?command|"
    r"command not found|comando non trovato|\bcd: |could not find `Cargo\.toml`|cannot find main module|"
    r"ESLint couldn't find|No module named (?:pytest|ruff|mypy|flake8|pylint|build)\b|could not determine executable|"
    r"This is not the tsc command|ENOTFOUND|EAI_AGAIN|[Cc]ould not resolve host|no such host|\] Error 12[67]\b|"
    r"[Nn]etwork is unreachable|Temporary failure in name resolution", re.M)
STOPPED = frozenset({124, 126, 127, 130, 137, 141, 143})     # time limit, not runnable, not found, signals

# Programs loop_hooks._kind_of does not know: {program: subcommands that build or check (empty = always)}
MORE_RUNNERS = {
    **dict.fromkeys(("gcc", "g++", "cc", "c++", "clang", "clang++", "javac", "rustc", "kotlinc", "scalac", "ninja",
                     "mvnw", "vue-tsc", "shellcheck", "stylelint", "ava"), frozenset()),
    "go": frozenset({"install", "generate"}), "cargo": frozenset({"check", "nextest"}),
    "swift": frozenset({"build", "test"}), "zig": frozenset({"build", "test"}),
    "bazel": frozenset({"build", "test"}), "meson": frozenset({"compile", "test"}),
    "biome": frozenset({"check", "lint", "ci"}), "node": frozenset({"--check"}), "php": frozenset({"-l"})}
PACKAGE_MANAGERS = frozenset({"npm", "yarn", "pnpm", "bun"})
SCRIPTS = re.compile(r"(?:build|test|lint|type-?check|check|check-types|compile|tsc|format:check)(?::[\w:-]+)?")
OPTIONS_BEFORE = {"npm": {"--prefix", "-C", "-w", "--workspace"}, "pnpm": {"-C", "--dir", "--filter", "-F"},
                  "yarn": {"--cwd"}, "bun": {"--cwd"}, "go": {"-C"}, "cargo": {"--manifest-path", "--color"}}
RUNS_THE_PROGRAM = frozenset({"run", "start", "serve", "dev", "bootRun"})      # `make run`, `cargo run`, `gradle run`
STYLE_CHECKERS = frozenset({"ruff", "flake8", "pylint", "eslint", "black", "prettier", "stylelint", "biome",
                            "shellcheck"})                     # each file alone: an edit breaks no other file for them
NEUTRAL = frozenset("""cd pushd popd export set source . echo printf mkdir rm cp mv touch chmod tail tee cat sed sort
    uniq wc true : sleep pwd ls unset ulimit nl tr cut""".split())
CERTAIN, UNSURE, UNKNOWN = "certain", "unsure", ""


@dataclass(frozen=True)
class Failure:
    line: str                  # for the note and the report
    before: bool = False       # it was already there before the turn's edits


def last_failure(loop: Any) -> Failure | None:
    """The last project command after the last edit when it failed, else the last known runner that failed after it and
    has not passed since (the chat is read only for a failing exit code)."""
    log = list(getattr(loop, "tool_log", None) or [])
    outputs = [str(output) for output in getattr(loop, "tool_outputs", None) or []]
    edits = [i for i in getattr(loop, "edit_log_indexes", None) or () if i < len(log)]
    start = max(edits) + 1 if edits else 0
    ran = [i for i in range(len(log) - 1, start - 1, -1) if log[i][0] in COMMAND_TOOLS]
    if not ran or ran[0] >= len(outputs) or not any(exit_code(outputs[i]) for i in ran):
        return None
    shell = any(log[i][0] in SHELL_TOOLS and exit_code(outputs[i]) for i in ran)
    commands = _commands(loop, log, outputs) if shell else {}
    first_edit = min(edits) if edits else None
    older: Failure | None = None                       # it was there before the edits: only when nothing newer is open
    for index in _open_failures(log, outputs, ran, commands):
        if _tests_passed_since(loop, log, index, commands.get(index, "")):
            continue
        found = _failure(loop, log[index][0], commands, outputs, index, first_edit, hidden=index != ran[0])
        if not found.before:
            return found
        older = older or found
    return older


def _open_failures(log: list, outputs: list[str], ran: list[int], commands: dict[int, str]) -> Iterator[int]:
    """Positions of the failures no later command took away, the last one first."""
    from engine.coding.verification.unpassed_command import runs, still_failing
    passed: list = []
    for index in ran:
        tool, output = log[index][0], outputs[index]
        command = commands.get(index, "") if tool in SHELL_TOOLS else ""
        code = exit_code(output)
        if not code:
            if command and EXIT_CODE.search(output):
                passed += runs(command, tool)
        elif failed(command, output, code, tool) and (
                index == ran[0] or (command and still_failing(runs(command, tool), passed))):
            yield index


def _tests_passed_since(loop: Any, log: list, index: int, command: str) -> bool:
    """The failed command only ran tests, a run_tests after it passed, and no test is still known to fail: run_tests is
    no command here, so its success was not seen (`pytest` red, `sed -i`, run_tests green; or `pytest` started from the
    wrong folder, then run_tests)."""
    if not command or not any(name == "run_tests" and ok for name, ok in log[index + 1:]):
        return False
    from engine.coding.verification.unpassed_command import runs
    found = runs(command, log[index][0])
    if not found or any(run.kind != "test" for run in found):
        return False
    evidence = getattr(getattr(loop, "verification", None), "evidence", None)
    try:
        return evidence is None or not evidence.summary().get("new_failures")
    except Exception as exc:
        logger.debug("Evidence not read: %s", exc)
        return False


def _failure(loop: Any, tool: str, commands: dict[int, str], outputs: list[str], index: int, first_edit: int | None,
             hidden: bool) -> Failure:
    command, output = commands.get(index, "") if tool in SHELL_TOOLS else "", outputs[index]
    before = first_edit is not None and (_failed_before(commands, outputs, index, first_edit)
                                         or _only_baseline(loop, command) or _style_elsewhere(loop, command, output))
    error = _error_line(output)
    shown = f"{tool}: `{' '.join(command.split())[:80]}`" if command else tool
    what = f"a command after your last edit ({shown})" if hidden else f"the last command after your last edit ({shown})"
    return Failure(f"{what} failed with exit code {exit_code(output)}" + (f": {error[:160]}" if error else "")
                   + (", and no later command shows that it passes now" if hidden else "")
                   + (" (it failed before your edits too: leave it, and say so, unless the request is about it)"
                      if before else ""), before)


def exit_code(output: str) -> int:
    found = EXIT_CODE.search(output)
    return int(found.group(1)) if found else 0


def failed(command: str, output: str, code: int, tool: str = "run_shell") -> bool:
    """A non-zero exit code that means a failure of the code (module docstring); command "" = not known."""
    if code == 0:
        return False
    if ERROR_SIGN.search(output):
        return True
    if code < 0 or code in STOPPED or _could_not_run(output):
        return False
    trust = exit_code_trust(command, tool) if command else UNSURE
    return trust == CERTAIN or (trust == UNSURE and bool(RUNNER_ERROR.search(output)))


def _could_not_run(output: str) -> bool:
    """The output says the command was not made (no tool, script, target, test or network) and shows no failure of the
    code next to it ("[no test files]" of one package while another one fails)."""
    if not (NOT_THE_CODE.search(output) or declares_no_tests(output)) or failing_tests(output):
        return False
    return not any(RUNNER_ERROR.search(line) and not NOT_THE_CODE.search(line) for line in output.splitlines())


# --------------------------------------------------------------------------- #
# Whose exit code it is
# --------------------------------------------------------------------------- #

def exit_code_trust(command: str, tool: str = "run_shell") -> str:
    """CERTAIN: a known runner's exit code; UNSURE: a runner's or another program's; UNKNOWN: no runner behind it."""
    deciding = deciding_segments(command, tool)
    if any("!" in words for words in deciding):
        return UNKNOWN
    levels = [_level(words) for words in deciding]
    if not any(level in (CERTAIN, UNSURE) for level in levels):
        return UNKNOWN
    return CERTAIN if all(level in (CERTAIN, "neutral") for level in levels) else UNSURE


def deciding_segments(command: str, tool: str = "run_shell") -> list[list[str]]:
    """The simple commands of the line whose exit code can be the line's."""
    from engine.coding.verification.loop_hooks import PIPEFAIL, _segments
    from engine.tools.code.shell_outcome import guarded
    line = guarded(command) if tool == "run_shell" else command       # run_shell adds pipefail itself, when it is safe
    pipefail = bool(PIPEFAIL.search(line))
    deciding: list[list[str]] = []
    replaced = False                                      # the command after this one decides the exit code
    for words, operator in _segments(line):
        deciding = [words] if replaced else [*deciding, words]
        replaced = operator in (";", "||", "&", ";;") or (operator in ("|", "|&") and not pipefail)
    return deciding


def _level(words: list[str]) -> str:
    """CERTAIN for a runner, UNSURE for one that then runs the program, "neutral", or UNKNOWN."""
    program, rest = _program(words)
    if not program or program in NEUTRAL:
        return "neutral"
    if not is_runner(program, rest):
        return UNSURE if program in ("go", "cargo", "dotnet") and "run" in rest[:1] else UNKNOWN
    return UNSURE if any(word in RUNS_THE_PROGRAM for word in rest) and program not in PACKAGE_MANAGERS else CERTAIN


def _program(words: list[str]) -> tuple[str, list[str]]:
    """The program really run and its arguments, without wrappers and without the options before a subcommand."""
    from engine.coding.verification.loop_hooks import _command_words
    words = _command_words(words)
    if not words:
        return "", []
    program, rest = words[0].rsplit("/", 1)[-1], words[1:]
    with_value = OPTIONS_BEFORE.get(program)
    while with_value and rest and (rest[0].startswith(("-", "+"))) and rest[0] not in ("--test", "--check"):
        rest = rest[2 if rest[0] in with_value else 1:]
    return program, rest


def is_runner(program: str, rest: list[str]) -> bool:
    from engine.coding.verification.loop_hooks import NOT_A_RUN, _kind_of
    if any(word in NOT_A_RUN for word in rest):
        return False
    if program in PACKAGE_MANAGERS:
        script = rest[1] if rest[:1] in (["run"], ["run-script"]) and len(rest) > 1 else (rest[0] if rest else "")
        return bool(SCRIPTS.fullmatch(script)) or script == "t"
    if program == "node" and "--test" in rest:
        return True
    subcommands = MORE_RUNNERS.get(program)
    if subcommands is not None and (not subcommands or (rest and rest[0] in subcommands)):
        return True
    return bool(_kind_of([program, *rest]))


# --------------------------------------------------------------------------- #
# Was it there before
# --------------------------------------------------------------------------- #

def _failed_before(commands: dict[int, str], outputs: list[str], index: int, first_edit: int) -> bool:
    """The same command failed before the first edit, and today's errors are all among those of then."""
    command = commands.get(index, "").split()
    now = _errors(outputs[index])
    return bool(command) and any(
        i < first_edit and text.split() == command and exit_code(outputs[i]) and now <= _errors(outputs[i])
        for i, text in commands.items())


def _errors(output: str) -> set[str]:
    """The error lines without what changes at each run (numbers, times); every line when none is recognised."""
    lines = [re.sub(r"\d+", "#", line.strip()) for line in output.splitlines()[1:] if line.strip()]
    errors = {line for line in lines if re.search(r"error|fail|not ok|panic|undefined|●|✕|\*\*\*", line, re.I)}
    return errors or set(lines)


def _only_baseline(loop: Any, command: str) -> bool:
    """A test command, and every test that fails after the last edit already failed at the turn's start."""
    from engine.coding.verification.loop_hooks import classify_command
    evidence = getattr(getattr(loop, "verification", None), "evidence", None)
    if evidence is None or classify_command(command) != "test":
        return False
    try:
        return evidence.summary().get("tests_status") == "only_pre_existing_failures"
    except Exception as exc:
        logger.debug("Evidence not read: %s", exc)
        return False


def _style_elsewhere(loop: Any, command: str, output: str) -> bool:
    """Only style checkers ran, and their output names no file changed in the turn."""
    from engine.coding.verification.loop_hooks import _segments
    programs = {program for words, _ in _segments(command) for program, rest in [_program(words)]
                if program and program not in NEUTRAL}
    changed = [Path(str(path)).name for path in getattr(loop, "modified_files", None) or ()]
    return bool(programs) and programs <= STYLE_CHECKERS and bool(changed) \
        and not any(name in output for name in changed)


# --------------------------------------------------------------------------- #
# Reading the turn
# --------------------------------------------------------------------------- #

def _commands(loop: Any, log: list, outputs: list[str]) -> dict[int, str]:
    """{position in the tool log: command line} of the turn's shell calls, from the chat's stored messages, matched
    from the last one back (same tool, same exit code; the first difference stops: a wrong command is worse than
    none)."""
    try:
        from engine.storage.conversation_store.turn_snapshot import chat_messages
        messages = chat_messages(loop._services, loop._ctx.conversation_id) or []
    except Exception as exc:
        logger.debug("Chat not read: %s", exc)
        return {}
    lines = {str(call.get("id")): str((call.get("arguments") or {}).get("command") or "")
             for message in messages if message.get("role") == "assistant" for call in message.get("tool_calls") or ()
             if isinstance(call.get("arguments"), dict)}
    stored = [m for m in messages if m.get("role") == "tool" and m.get("tool_name") in COMMAND_TOOLS]
    found: dict[int, str] = {}
    positions = [i for i, entry in enumerate(log) if entry[0] in COMMAND_TOOLS and i < len(outputs)]
    for index, message in zip(reversed(positions), reversed(stored)):
        if message.get("tool_name") != log[index][0] \
                or exit_code(str(message.get("content") or "")) != exit_code(outputs[index]):
            break
        found[index] = lines.get(str(message.get("tool_call_id")), "")
    return found


def _error_line(output: str) -> str:
    """The line that says what failed: the last known error, else the first error of a runner, else the last line."""
    lines = [line.strip() for line in output.splitlines()[1:] if line.strip()]
    for sign, order in ((ERROR_SIGN, reversed(output.splitlines())), (RUNNER_ERROR, output.splitlines())):
        found = next((line.strip() for line in order if sign.search(line)), "")
        if found:
            return found
    return lines[-1] if lines else ""


__all__ = ["COMMAND_TOOLS", "ERROR_SIGN", "EXIT_CODE", "Failure", "exit_code", "exit_code_trust", "failed",
           "last_failure"]
