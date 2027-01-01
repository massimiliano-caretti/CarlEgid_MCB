"""
A build / test / lint command that failed after the last edit and has not passed since, hidden by a later command that
succeeded: `go build ./...` fails, `ls` works, and the last command alone says that all is well (failed_command.py).

Only a failure whose command line is known and whose exit code is a known runner's counts here: a trial snippet that
failed and was written again another way is not one. What takes a failure away is a later successful run that covers it:

  the same runner, or a project script of the same kind (`npm run lint` and `eslint`, `make` and `gcc`), whose exit code
  is its own (`cmd; ls`, `cmd | tail` without pipefail prove nothing), in the same folder when both name one, and not
  narrower: the whole project, or at least every target of the failure, with no filter (`-k`, `-run`) the failure did
  not have; tests that pass also show that the same tool builds (`go test ./...` after `go build ./...`)

A run_tests that passed after it takes away a failed test command too (failed_command._tests_passed_since).

`go build ./a` therefore does not clear `go build ./...`, and `go vet ./...` does not clear `go build ./...`. A file
changed by a command (`sed -i`, a formatter) clears nothing: the failure has still not passed. In doubt about a word of
the command line the later run is taken as wide enough: a wrong block costs a round of the model.
"""

from __future__ import annotations

from dataclasses import dataclass

# Options that run a part of the project only, and take that part as their value
FILTERS = {
    "pytest": {"-k", "-m", "--deselect", "--ignore", "--lf", "--last-failed", "--ff"}, "unittest": {"-k"},
    "go": {"-run", "-skip", "-tags"}, "cargo": {"-p", "--package", "--test", "--bin", "--lib", "--example", "--doc"},
    "jest": {"-t", "--testNamePattern", "--testPathPattern", "--testPathPatterns", "-o", "--onlyChanged"},
    "vitest": {"-t", "--testNamePattern", "--changed"}, "node": {"--test-name-pattern", "--test-only"},
    "mvn": {"-pl", "--projects", "-Dtest"}, "gradle": {"--tests"},
    "tsc": {"-p", "--project"}, "dotnet": {"--filter"}, "eslint": {"--rule"}, "ruff": {"--select", "--ignore"},
    "npm": {"-w", "--workspace"}, "pnpm": {"--filter", "-F"}, "yarn": {"workspace"}}
# Options with no value: the word after them is a target
BARE = frozenset("""-v -vv -vvv -q -qq -x -s -race --race --verbose --quiet --noEmit --bail --run --fix
    --check --all --release --lib --doc --lf --last-failed --ff --onlyChanged --test --build --no-cache
    --no-header --workspaces --coverage --test-only --offline --locked -Wall -Wextra -Werror -g -O0 -O1 -O2
    -O3""".split())
WHOLE = frozenset({"", ".", "./", "...", "./...", "all", "*"})
SAME_PROGRAM = {"py.test": "pytest", "gradlew": "gradle", "mvnw": "mvn", "gmake": "make",
                **dict.fromkeys(("gcc", "g++", "cc", "c++", "clang", "clang++"), "cc")}
TYPE_CHECKERS = frozenset({"tsc", "vue-tsc", "mypy", "pyright"})
SUBCOMMANDS = frozenset({"go", "cargo", "dotnet", "deno", "swift", "zig", "bazel", "meson", "biome", "ruff"})
# The names of a project's scripts and make targets: the kind they stand for
SCRIPT_KINDS = {"t": "test", "test": "test", "tests": "test", "lint": "lint", "build": "build", "compile": "build",
                "typecheck": "types", "type-check": "types", "check-types": "types", "tsc": "types"}


@dataclass(frozen=True)
class Run:
    """One runner of a command line."""
    kind: str                       # test | lint | types | build
    program: str
    script: bool                    # a script of the project (npm run, make): it may run any program
    folder: str                     # of a `cd` before it ("" = not named)
    targets: frozenset[str]         # empty = the whole project
    filters: frozenset[str]

    def covers(self, failed: "Run") -> bool:
        """This successful run says that the failed one would now pass."""
        if self.program != failed.program and not (self.script or failed.script):
            return False
        if self.kind != failed.kind and (self.kind, failed.kind) not in (("test", "build"), ("build", "types")):
            return False
        if self.folder and failed.folder and self.folder != failed.folder:
            return False
        if self.filters - failed.filters:
            return False
        return not self.targets or bool(failed.targets) and all(
            any(_inside(target, wide) for wide in self.targets) for target in failed.targets)


def _inside(target: str, wide: str) -> bool:
    if target == wide:
        return True
    base = wide.removesuffix("...").rstrip("/")
    return target.startswith((base + "/", base + "::"))


def _normal(word: str) -> str:
    word = word.removeprefix("./") if word not in WHOLE else ""
    return word.rstrip("/")


def _split(program: str, rest: list[str]) -> tuple[frozenset[str], frozenset[str]]:
    """(targets, filters) of a runner's arguments."""
    narrowing = FILTERS.get(program, set())
    targets, filters, index = set(), set(), 0
    while index < len(rest):
        word = rest[index]
        index += 1
        name, equals, value = word.partition("=")
        if word == "--" or (word[:1] in "<>&" or word[:2] in ("1>", "2>")):
            index += word in (">", "<", ">>", "2>", "&>")
            continue
        if not word.startswith("-"):
            if equals and program == "make":
                continue                                   # make CC=clang
            targets.add(_normal(word))
            continue
        takes_next = not equals and name not in BARE and index < len(rest) and not rest[index].startswith("-")
        if takes_next:
            value, index = rest[index], index + 1
        if name in narrowing and value not in (WHOLE - {""}):      # `tsc -p .` is the whole project
            filters.add(f"{name}={value}")
    return frozenset() if "" in targets else frozenset(targets), frozenset(filters)


def runs(command: str, tool: str = "run_shell") -> list[Run]:
    """The runners whose exit code the command line's exit code is ([] = it proves nothing about one)."""
    from engine.coding.verification.failed_command import _program, deciding_segments, is_runner
    found, folder = [], ""
    for words in deciding_segments(command, tool):
        if words[:1] == ["cd"]:
            folder = _normal(words[1]) if len(words) > 1 else ""
            continue
        program, rest = _program(words)
        if program and is_runner(program, rest):
            found.append(_run(program, rest, folder))
    return found


def _run(program: str, rest: list[str], folder: str) -> Run:
    from engine.coding.verification.failed_command import PACKAGE_MANAGERS
    from engine.coding.verification.loop_hooks import _kind_of
    kind = _kind_of([program, *rest]) or "build"           # gcc, javac, cargo check, go install
    if program.startswith(("python", "pypy")) and rest[:1] == ["-m"] and len(rest) > 1:
        program, rest = rest[1], rest[2:]
    program = SAME_PROGRAM.get(program, program)
    if program in TYPE_CHECKERS:
        kind = "types"
    names: list[str] = []
    if program in PACKAGE_MANAGERS:
        rest = rest[1:] if rest[:1] in (["run"], ["run-script"]) else rest
        names, rest = rest[:1], rest[1:]
    elif program == "make":
        names = [word for word in rest if not word.startswith("-") and "=" not in word][:1]
        rest = [word for word in rest if word not in names]
    elif program in ("gradle", "mvn"):                    # their words are goals, not targets
        rest = [word for word in rest if word.startswith("-")]
    elif program in SUBCOMMANDS:
        rest = rest[1:]
    targets, filters = _split(program, rest)
    for name in names:                                     # `test:unit` is a part of `test`
        base, _, part = name.partition(":")
        kind = SCRIPT_KINDS.get(base, kind if program == "make" else base)
        if part or (program == "make" and base not in SCRIPT_KINDS and base not in WHOLE):
            targets |= {part or base}
    return Run(kind, program, bool(names) or program == "make", folder, targets, filters)


def still_failing(failed_runs: list[Run], passed: list[Run]) -> bool:
    """A runner of the failed command that no later successful run covers."""
    return any(not any(later.covers(run) for later in passed) for run in failed_runs)


__all__ = ["Run", "runs", "still_failing"]
