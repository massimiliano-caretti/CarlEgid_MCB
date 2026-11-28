"""
Termination rules of a coding turn: "done with a tool call" and test re-runs without a change.

In the recorded benchmark runs every failed v2 task was a timeout, and two of them never terminated although the
work was over: the model wrote "## Summary ... all requirements met" at every step and always attached a tool call
(run_tests, update_working_memory, a "final verification" shell script), so the answer was never final and the
end-of-turn gates (requirements check, final verification, claim check, review) never ran. Other turns re-ran the
same tests without a change in between (28 steps / 393 s), and every new run counted as progress.

  done with a tool call   (agent.finish_on_repeated_summary) a step whose text carries completion
                          markers (Summary / Complete / All requirements met / Final verification, English and Italian)
                          and whose ONLY tool calls are non-mutating (run_tests, update_working_memory, update_todos,
                          read-only tools, read-only shell commands), for FINISH_STREAK consecutive steps: the calls
                          are dropped and the text is the final answer, so the gates run. A step carrying an edit,
                          write, patch, script or any other mutating call is never cut (the streak restarts).
  test re-run             (agent.test_rerun_no_progress) a run_tests call, or the same test shell command, with no
                          file change since the previous test run is NOT progress (loop/progress.py); after
                          RERUN_NOTE_AT such re-runs in a turn one note says so; every re-run counts towards
                          agent.no_progress_limit like any other step without progress.

  done when green         (agent.finish_when_green; P2-10, 2026-10-25) the stall warning of a coding turn whose files
                          changed and whose last test run PASSED is not a strategy problem: measured, the strategy
                          reset ("the same problem keeps coming back") fired on re-runs of passing tests after a
                          successful fix and could restore an earlier state. Instead one GREEN_NOTE says the work is
                          done and asks for the final answer (once per turn).

All rules are deterministic (no model call) and only APPEND step notes / drop calls: the prompts of a turn that never
triggers them are byte-identical.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

GREEN_NOTE = ("[The tests pass after your change and the last steps added nothing new: the work is done. Write the "
              "final answer now (what you changed and the test result), without more checks or tool calls.]")
# The same stall with items still open on the todo list (update_todos): the tests of the done part pass, the task is
# not over (live 2026-11-20: GREEN_NOTE said "the work is done" with 6 of a spec's 11 steps pending, and the model
# answered "the project is ready")
GREEN_OPEN_NOTE = ("[The tests pass after your change, but your todo list still has open items:\n{items}\nThe task "
                   "is not finished. Mark what you completed with update_todos and start the next open item now; "
                   "write the final answer only when the list is done (or an item is cancelled with the reason).]")
MAX_OPEN_ITEMS_SHOWN = 6
FINISH_STREAK = 2
RERUN_NOTE_AT = 3

# Headings / bold lines that announce the end of the work ("## Summary", "## Final Summary", "**Refactoring Complete**")
COMPLETION_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*|\*\*)\s*(?:[^\w\s]\s*)?(?:final\s+)?(?:summary|conclusions?|final\s+verification|changes\s+made|"
    r"what\s+(?:was|i)\s+(?:did|done|changed)|[\w-]+\s+(?:is\s+)?complete[d]?|riepilogo|riassunto|sommario|"
    r"conclusion[ei]|verifica\s+finale|modifiche\s+(?:fatte|effettuate|apportate)|[\w-]+\s+completat[oaie])\b",
    re.IGNORECASE | re.MULTILINE)
# Sentences that say the task is done (anywhere in the text)
COMPLETION_PHRASE = re.compile(
    r"\b(?:all(?: the)? requirements (?:are |have been |were )?(?:now )?(?:met|satisfied|implemented|fulfilled|addressed)"
    r"|(?:the )?(?:task|implementation|refactoring|refactor|work|changes?|fix|migration|feature) (?:is|are|has been|have been|was|were)"
    r" (?:now )?(?:complete[d]?|done|finished|implemented)|successfully (?:completed|implemented)|final verification"
    r"|tutti i requisiti (?:sono |sono stati )?(?:soddisfatti|implementati|rispettati|completati)"
    r"|(?:il |la |l')?(?:task|implementazione|refactoring|lavoro|modifica|modifiche|fix|migrazione|funzionalit[àa])"
    r" (?:è|sono|è stat[oa]|sono stat[ei]) (?:ora )?(?:complet[oaie]|completat[oaie]|conclus[oaie]|terminat[oaie]|implementat[oaie])"
    r"|completat[oaie] con successo|verifica finale)\b", re.IGNORECASE)

# Tool calls that never change the project (the summary step may carry them and still be the final answer)
NON_MUTATING_TOOLS = frozenset({"run_tests", "update_working_memory", "update_todos", "recall_context", "git_diff",
                                "git_status", "git_log"})
SHELL_TOOLS = frozenset({"run_shell", "shell_session"})
# Shell commands that only read (first word of each segment): the readers of the impact analysis plus searches,
# navigation and the version-control commands that show state; `git` and `python` are checked by subcommand
READ_ONLY_COMMANDS = frozenset({
    "cat", "less", "more", "head", "tail", "wc", "file", "stat", "du", "ls", "tree", "bat", "nl", "od", "diff", "cmp",
    "sort", "uniq", "cut", "jq", "yq", "readlink", "realpath", "column", "grep", "egrep", "fgrep", "rg", "ag", "ack",
    "awk", "find", "fd", "echo", "printf", "pwd", "cd", "which", "type", "whereis", "env", "true", "test", "[", "date",
    "pytest", "py.test", "tox", "nox", "mypy", "pyright", "flake8", "pylint", "eslint", "tsc", "set", "export",
})
# Commands that read or write depending on their subcommand: the read-only forms (prefix match on the rest)
READ_ONLY_SUBCOMMANDS = {
    "git": ("status", "diff", "log", "show", "branch", "blame", "ls-files", "grep", "rev-parse", "describe", "stash list"),
    "python": ("-m pytest", "-m unittest", "-m py_compile", "-m mypy", "-m ruff check", "-m pyflakes"),
    "python3": ("-m pytest", "-m unittest", "-m py_compile", "-m mypy", "-m ruff check", "-m pyflakes"),
    "cargo": ("test", "check", "clippy", "fmt --check"),
    "go": ("test", "vet", "list"),
    "npm": ("test", "run test", "run lint", "ls"),
    "npx": ("jest", "vitest", "eslint", "tsc", "prettier --check"),
    "pnpm": ("test", "run test", "lint"),
    "yarn": ("test", "lint"),
    "ruff": ("check", "format --check", "format --diff"),
    "black": ("--check", "--diff"),
    "isort": ("--check", "--check-only", "--diff"),
    "prettier": ("--check", "-c", "--list-different"),
}
# Options that make a reading command write, delete or run another command (review 2026-10-29: `find -delete`,
# `find -exec rm`, `awk -i inplace`, `sort -o`, `git branch -D` were read-only)
WRITING_OPTIONS = {
    "find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fls"),
    "fd": ("-x", "-X", "--exec", "--exec-batch"),
    "awk": ("-i", "--include", "--in-place", "-f"),
    "sort": ("-o", "--output"),
    "git": ("--output",),
}
BRANCH_LISTING = frozenset({"-a", "--all", "-r", "--remotes", "-l", "--list", "-v", "-vv", "--verbose",
                            "--show-current", "--no-color", "--color", "-q", "--quiet"})
AWK_COMMANDS = re.compile(r"\bsystem\s*\(|\binplace\b")                # awk running a command or writing in place
SUBSTITUTION = re.compile(r"\$\(|`|<\(")                                  # `$(...)`, backticks: another command runs
SEGMENT_SPLIT = re.compile(r"\s*(?:\|\||&&|\||;|&)\s*")
SAFE_REDIRECTS = re.compile(r"\s*(?:\d*>&\d+|&>\s*/dev/null|\d*>\s*/dev/null)")   # `2>&1`, `> /dev/null`: no file written
REDIRECT = re.compile(r">")                                           # any other `>` / `>>` writes a file
WRAPPERS = frozenset({"time", "timeout", "env", "nice"})           # `timeout 60 pytest`: the command is what follows
RUNNERS = frozenset({"uv", "poetry", "pipenv"})                     # `uv run pytest`

RERUN_NOTE = (
    "[The tests were run {count} times with no change to the code since the previous run: the result does not change. "
    "Finish now with what you have, or change something before running them again.]"
)


def has_completion_markers(text: str) -> bool:
    """The text announces that the work is complete (a summary heading or a "done" sentence, English or Italian)."""
    text = text or ""
    return bool(COMPLETION_HEADING.search(text) or COMPLETION_PHRASE.search(text))


def _segments(command: str) -> list[list[str]]:
    return [part.split() for part in SEGMENT_SPLIT.split(command or "") if part.strip()]


def read_only_command(command: str) -> bool:
    """
    A shell command that only reads or runs tests / checks: every segment starts with a reading command (wrappers such
    as `time` / `timeout 60` skipped), `git` / `python` / `cargo`... only with their read-only subcommands, no
    redirection into a file. Unsure = False (never cuts a step that may have changed something).
    """
    command = SAFE_REDIRECTS.sub("", (command or "").strip())
    if not command or REDIRECT.search(command) or SUBSTITUTION.search(command):
        return False
    for words in _segments(command):
        words = _unwrap(words)
        if not words:
            return False
        head = words[0].rsplit("/", 1)[-1]
        if any(_is_option(word, option) for word in words[1:] for option in WRITING_OPTIONS.get(head, ())):
            return False
        if head == "awk" and AWK_COMMANDS.search(" ".join(words[1:])):
            return False
        if head in READ_ONLY_SUBCOMMANDS:
            rest = " ".join(words[1:])
            if not any(rest == sub or rest.startswith(sub + " ") for sub in READ_ONLY_SUBCOMMANDS[head]):
                return False
            if head == "git" and words[1:2] == ["branch"] and not _listing_branch(words[2:]):
                return False
        elif head not in READ_ONLY_COMMANDS:
            return False
    return True


def _is_option(word: str, option: str) -> bool:
    """`-delete`, `--output=x`, and a short option with its value attached (`-ofile`); `-executable` is not `-exec`."""
    return word == option or word.startswith(option + "=") or (len(option) == 2 and word.startswith(option))


def _listing_branch(words: list[str]) -> bool:
    """`git branch` only lists: options only, none that deletes / moves / copies / creates / sets (review 2026-10-29)."""
    return all(word.startswith("-") and word in BRANCH_LISTING for word in words)


def _unwrap(words: list[str]) -> list[str]:
    """The command a segment runs, without `VAR=value` prefixes, `time` / `timeout 60` / `env` and `uv run`."""
    while words:
        head = words[0]
        if "=" in head and not head.startswith("-"):
            words = words[1:]
        elif head in WRAPPERS:
            words = words[1:]
            while words and (words[0].startswith("-") or words[0].isdigit()):
                words = words[1:]                                 # options / seconds of the wrapper
        elif head in RUNNERS and len(words) > 1 and words[1] == "run":
            words = words[2:]
        else:
            break
    return words


def is_test_command(name: str, arguments: dict | None) -> bool:
    """run_tests, or a shell command that runs a test tool (engine/coding/verification/loop_hooks.py classification)."""
    if name == "run_tests":
        return True
    if name in SHELL_TOOLS:
        from engine.coding.verification.loop_hooks import classify_shell_run
        return classify_shell_run(str((arguments or {}).get("command") or "")).kind == "test"
    return False


def non_mutating_call(call: dict, tools: dict) -> bool:
    """A tool call that cannot change the project: a listed tool, a read-only tool, or a read-only shell command."""
    name = call.get("name") or ""
    arguments = call.get("arguments") or {}
    if name in NON_MUTATING_TOOLS:
        return True
    if name in SHELL_TOOLS:
        action = str(arguments.get("action") or "run") if name == "shell_session" else "run"
        return action in ("run", "logs", "list") and read_only_command(str(arguments.get("command") or ""))
    tool = tools.get(name)
    return bool(tool is not None and getattr(tool, "read_only", False))


class FinishRule:
    """Consecutive "summary + non-mutating calls" steps of one turn; says when the step is the final answer."""

    def __init__(self, streak: int = FINISH_STREAK):
        self.needed = streak
        self.streak = 0
        self.cuts = 0

    def observe(self, content: str, calls: Iterable[dict], tools: dict) -> bool:
        """
        The model's answer of a step (text + tool calls). True when the calls must be dropped and the text taken as the
        final answer: the streak reached its length. A step without completion markers, without calls, or with any
        mutating call restarts the streak.
        """
        calls = list(calls)
        if not calls or not has_completion_markers(content) or not all(non_mutating_call(c, tools) for c in calls):
            self.streak = 0
            return False
        self.streak += 1
        if self.streak < self.needed:
            return False
        self.streak = 0
        self.cuts += 1
        return True


class TestReruns:
    """Test runs with no file change since the previous one (the loop tells it about changes and commands)."""

    def __init__(self, note_at: int = RERUN_NOTE_AT):
        self.note_at = note_at
        self.unchanged_since_run = False      # a test run happened and nothing changed since
        self.last_command = ""                # signature of the last test run (shell commands must repeat exactly)
        self.reruns = 0
        self.noted = False

    def changed(self) -> None:
        """A file change, or a command / script that may have changed something."""
        self.unchanged_since_run = False
        self.last_command = ""

    def observe_test(self, signature: str, same_target_needed: bool) -> bool:
        """
        A finished test run (signature: tool + arguments). True when it re-ran what the previous run already ran with
        no change in between. same_target_needed: a shell command counts only when it repeats the previous one.
        """
        rerun = self.unchanged_since_run and (not same_target_needed or signature == self.last_command)
        self.unchanged_since_run = True
        self.last_command = signature
        if rerun:
            self.reruns += 1
        return rerun

    def note(self) -> str:
        """The one note of the turn, when the re-runs reached note_at ("" otherwise or once given)."""
        if self.noted or self.reruns < self.note_at:
            return ""
        self.noted = True
        return RERUN_NOTE.format(count=self.reruns + 1)


def done_when_green(loop: Any) -> bool:
    """agent.finish_when_green: a stalled coding turn with changed files and a passing last test run is done."""
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "finish_when_green", False) and getattr(getattr(loop, "_config", None), "coding", False)
                and getattr(loop, "modified_files", None) and getattr(loop, "last_test_ok", None) is True)


def open_todos(loop: Any) -> list:
    """The unfinished items of the chat's todo list (engine/agents/review/todos.py); [] without a chat or a list."""
    conversation_id = getattr(getattr(loop, "_ctx", None), "conversation_id", None)
    if not conversation_id:
        return []
    from engine.agents.review.todos import TODO_STORE
    board = TODO_STORE.board(conversation_id)
    return board.unfinished() if board.tracked() else []


def green_note(loop: Any) -> str:
    """GREEN_NOTE, or GREEN_OPEN_NOTE with the open items when the todo list is not done."""
    items = open_todos(loop)
    if not items:
        return GREEN_NOTE
    shown = [f"- [{item.status}] {item.id}: {item.text}" for item in items[:MAX_OPEN_ITEMS_SHOWN]]
    if len(items) > MAX_OPEN_ITEMS_SHOWN:
        shown.append(f"- ... {len(items) - MAX_OPEN_ITEMS_SHOWN} more")
    return GREEN_OPEN_NOTE.format(items="\n".join(shown))
