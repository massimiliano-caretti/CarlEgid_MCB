"""
What really happened to a shell line: the failure inside a pipeline and the failure only the output tells.

Live 2026-10-23 (chat 00000000, #9760): `pip install git+... --quiet 2>&1 | tail -5` printed "ERROR: Could not install
packages due to an OSError", the exit code was tail's 0, and the tool result said ok.

  guarded(command)     the line with `set -o pipefail` in front. Plain pipefail is wrong for a third of the pipelines of
                       the real history: `grep x f | wc -l` fails when nothing matches and `find ... 2>/dev/null | head`
                       on SIGPIPE or a denied folder. So the line stays as it is (old exit code) when a stage before the
                       last is a command for which non-zero is an answer (QUIET_FAILURE), when a stage after the first
                       stops reading early (EARLY_READERS), when the line spans several lines (heredocs) or does not
                       tokenise, and on PowerShell
  settled(line, code)  141 (SIGPIPE) of a guarded line is 0: only a producer told to stop stands behind it
  reported(cmd, text)  a failure line in the output of a line that exited 0 (pip, apt, npm, a command not found, whose
                       `foo; bar` exit code is bar's). Never for a line that prints text it did not produce (a reader
                       first: grep, cat, tail...), and "not found" not when the line has its fallback (`a || b`)
  pip_requirements(cmd) the names of a line that only pip-installs requirement names (after `cd x &&`, before a reader
                       such as `| tail`): run_shell does not run it, install_package does (install_check.shell_preflight)
"""

from __future__ import annotations

import re
import shlex

from engine.core.platform.os_support import resolve_shell

PIPEFAIL = "set -o pipefail\n"
SIGPIPE_EXIT = 141
SEPARATORS = frozenset({";", "&", "&&", "||", "(", ")", ";;"})
PIPES = frozenset({"|", "|&"})
QUIET_FAILURE = frozenset("""grep egrep fgrep rg ag ack diff cmp find du which pgrep test [ false""".split())
EARLY_READERS = frozenset("head less more".split())
READERS = frozenset("""cat tac grep egrep fgrep rg ag ack tail head sed awk less more journalctl strings wc sort uniq
    cut""".split())
PRINTERS = frozenset({"echo", "printf"})
PREFIXES = frozenset("""sudo time nice nohup env command exec""".split())
FD_REDIRECT = re.compile(r"\d*>&\d+|&>>?")                 # "2>&1": its "&" is no separator
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
EARLY_GREP = re.compile(r"-\w*[qml]\b|--(?:quiet|silent|max-count|files-with-matches)")
# Multilingual tool output (the locale of the machine)
_NOT_FOUND = r"(?:command not found|comando non trovato|Befehl nicht gefunden|commande introuvable|orden no encontrada)"
NOT_FOUND = re.compile(rf"^.*\b(?:bash|sh|zsh)\b.*: {_NOT_FOUND}\s*$|^\S+: {_NOT_FOUND}\s*$", re.MULTILINE)
INSTALL_FAILED = re.compile(r"^\s*(?:ERROR: (?:Could not install packages|No matching distribution found|"
                            r"Could not find a version that satisfies)|E: (?:Unable to locate package|"
                            r"Impossibile trovare il pacchetto)|npm (?:ERR!|error) ).*$", re.MULTILINE)
REPORTED = "[CarlEgid: the exit code is 0 but the output reports a failure: {line}. This call failed.]"
# pip from the shell writes into a folder the sandbox keeps read-only (live 2026-11-06: "[Errno 30] Read-only file
# system: ~/.local/lib/python3.13/site-packages"); install_package is the route that installs
PIP_INSTALL = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?(?:pip3?(?:\.\d+)?|python3?(?:\.\d+)? -m pip|uv pip) install\b")
READ_ONLY = re.compile(r"Errno 30|Read-only file system|sola lettura|Schreibgesch|lecture seule|solo lectura", re.I)
TIMED_OUT = re.compile(r"Timed out after \d", re.I)
NETWORK_FAILURE = re.compile(r"NameResolutionError|Failed to resolve|Temporary failure in name resolution|"
                             r"Errore temporaneo nella risoluzione|Network is unreachable", re.I)
INSTALL_ROUTE = ("[CarlEgid: the shell cannot install packages (its environment is read-only in the sandbox): call "
                 "install_package with the package names instead, once; do not retry pip from the shell.]")
LINE_CHARS = 200
PIP_HEADS = (("pip", "install"), ("uv", "pip", "install"))
PIP_PROGRAM = re.compile(r"pip3?(?:\.\d+)?|python3?(?:\.\d+)?|uv")
PIP_FLAGS = frozenset("""-q -qq --quiet -U --upgrade --user --no-cache-dir --disable-pip-version-check --no-input
    --break-system-packages --progress-bar=off""".split())
REQUIREMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-\[\],<>=!~]*")
# A fallback that only prints or succeeds (`|| echo "Fallimento"`, `|| true`): the line still only installs (live
# 2026-11-17: `pip install flask 2>&1 | tail -5 || echo "Fallimento"` went to the dialog and waited 600 s)
FALLBACK = re.compile(r"\s*\|\|\s*(?:echo\b[^;&|]*|true|:)\s*$")
ARCHIVE = re.compile(r"\.(?:whl|zip|tar|tgz|gz|bz2|xz|egg)$", re.I)


def _stages(command: str) -> list[list[list[str]]] | None:
    """The pipelines of a one-line command, each a list of stages (words); None when it cannot be read."""
    if "\n" in command.strip():
        return None
    lexer = shlex.shlex(FD_REDIRECT.sub(" ", command), posix=True, punctuation_chars=";|&()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    pipelines: list[list[list[str]]] = [[[]]]
    for token in tokens:
        if token in PIPES:
            pipelines[-1].append([])
        elif token in SEPARATORS:
            pipelines.append([[]])
        else:
            pipelines[-1][-1].append(token)
    return pipelines


def _words(stage: list[str]) -> list[str]:
    """The stage without its assignments and prefix commands; the program as a bare name."""
    index = 0
    while index < len(stage) and (ASSIGNMENT.match(stage[index]) or stage[index] in PREFIXES):
        index += 1
    words = stage[index:]
    return [words[0].rsplit("/", 1)[-1], *words[1:]] if words else []


def _early_reader(words: list[str]) -> bool:
    return words[0] in EARLY_READERS or (words[0] in ("grep", "egrep", "fgrep", "rg")
                                         and any(EARLY_GREP.match(word) for word in words[1:]))


def guarded(command: str) -> str:
    """The line to run: with pipefail when its failure is a failure (module docstring)."""
    if "|" not in command or not resolve_shell().posix:
        return command
    pipelines = _stages(command)
    if pipelines is None:
        return command
    piped = [[_words(stage) for stage in pipeline] for pipeline in pipelines if len(pipeline) > 1]
    if not piped:
        return command
    for pipeline in piped:                               # an empty stage is a subshell, read on its own
        if any(words and words[0] in QUIET_FAILURE for words in pipeline[:-1]) \
                or any(words and _early_reader(words) for words in pipeline[1:]):
            return command
    return PIPEFAIL + command


def settled(line: str, code: int) -> int:
    return 0 if code == SIGPIPE_EXIT and line.startswith(PIPEFAIL) else code


def reported(command: str, output: str) -> str:
    """The note for a line that exited 0 with a failure in its output ("" = nothing to say)."""
    pipelines = _stages(command) or [[command.split()]]
    firsts = [words for pipeline in pipelines if (words := _words(pipeline[0]))]
    if not firsts or any(words[0] in READERS for words in firsts) or all(words[0] in PRINTERS for words in firsts):
        return ""
    found = INSTALL_FAILED.search(output or "")
    if found is None and "||" not in command:
        found = NOT_FOUND.search(output or "")
    return REPORTED.format(line=found.group(0).strip()[:LINE_CHARS]) if found else ""


def _pip_install_args(words: list[str]) -> list[str] | None:
    """The words after `install` of a pip / pip3 / python -m pip / uv pip stage; None for any other stage."""
    if not words or not PIP_PROGRAM.fullmatch(words[0]):
        return None
    program = "pip" if words[0].startswith("pip") else words[0]
    head = ("pip", "-m", "install") if program.startswith("python") and words[1:3] == ["-m", "pip"] else None
    if head is not None:
        return words[4:] if words[3:4] == ["install"] else None
    for known in PIP_HEADS:
        if known[0] == program and tuple(words[1:len(known)]) == known[1:]:
            return words[len(known):]
    return None


def pip_requirements(command: str) -> list[str] | None:
    """Requirement names of a line that only installs them with pip, with harmless flags; None for anything else."""
    pipelines = _stages(FALLBACK.sub("", command or ""))
    if not pipelines:
        return None
    *before, last = pipelines
    if any(len(pipeline) != 1 or (_words(pipeline[0]) or [""])[0] != "cd" for pipeline in before):
        return None                                      # only `cd folder &&` may come first
    first, *readers = last
    if any(not (words := _words(stage)) or words[0] not in READERS for stage in readers):
        return None
    args = _pip_install_args(_words(first))
    if not args or any(arg.startswith("-") and arg not in PIP_FLAGS for arg in args):
        return None                                      # -r file, -e ., --index-url...: the shell runs it as before
    names = [arg for arg in args if not arg.startswith("-")]
    if not names or any(not REQUIREMENT.fullmatch(name) or ARCHIVE.search(name) for name in names):
        return None
    return names


def install_route(command: str, output: str) -> str:
    """Explain a failed shell install by its observed cause, and name the package tool."""
    if not PIP_INSTALL.search(command or ""):
        return ""
    if READ_ONLY.search(output or ""):
        return INSTALL_ROUTE
    if TIMED_OUT.search(output or ""):
        return ("[CarlEgid: pip stopped at the time limit; this does not establish that Internet is blocked. "
                "Use install_package for these Python dependencies: it uses the chat's interpreter and the "
                "installation timeout, retaining completed downloads in the cache.]")
    if NETWORK_FAILURE.search(output or ""):
        return ("[CarlEgid: this run could not resolve or reach the package index. This is a network error in this "
                "run, not evidence of a broken detector. Use install_package with the package names and check "
                "the reported network policy before retrying.]")
    return ""


__all__ = ["PIPEFAIL", "guarded", "install_route", "pip_requirements", "reported", "settled"]
