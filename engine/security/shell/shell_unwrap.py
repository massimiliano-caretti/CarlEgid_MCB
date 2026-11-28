"""
Unwrapping of shell commands for the destructive command guard (security/destructive_guard.py).

unwrap() removes what only wraps the real command: VAR=x prefixes, sudo/doas, env, nohup, nice, timeout,
time, command, exec, stdbuf, ionice, busybox, xargs, watch, flock, su/runuser -c, script -c, parallel,
systemd-run, strace, taskset... ; it follows bash -c / sh -c / eval strings, python -c code, trap handlers,
brace expansion of the command word ({rm,-rf,x}) and the program a shell or python reads on stdin
(echo '...' | bash, bash <<EOF, bash <<< '...'). Commands run through ssh / chroot are marked remote.
split_command() is the entry point: every real command (an Invocation) a bash command line would run.

Programs known only at run time (D67) become an Invocation named DYNAMIC (the destructive guard asks for it): the
text of `eval "$(...)"` (except the shell init hooks in INIT_HOOKS), `curl ... | sh` (a shell or interpreter reading
its program from another program's output), `source <(...)` / `bash <(...)` (a process substitution run as a script).
A command word that is itself a variable or a substitution (`$x -rf`, `${RM:-rm}`, `$(...)`) is left to the rules
(destructive_rules.detect: Invocation.literal tells shell words from argv lists).
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field

from engine.security.shell.shell_parse import SimpleCommand, parse_shell


# ---------------------------------------------------------------------------
# Unwrapping: the real command behind sudo, env, timeout, xargs, bash -c ...
# ---------------------------------------------------------------------------

@dataclass
class Invocation:
    argv: list[str]
    redirects: list[tuple[str, str]] = field(default_factory=list)
    sudo: bool = False
    via_xargs: bool = False
    chdir: str | None = None
    python_code: str | None = None          # python -c "..."
    remote: bool = False                    # runs on another machine or root (ssh, chroot): paths are not local
    stdin: str | None = None                # what it reads on stdin when known (here-document, here-string, echo |)
    literal: bool = False                   # argv given as a list (no shell): a `$` in the words is not an expansion

    @property
    def name(self) -> str:
        return os.path.basename(self.argv[0]) if self.argv else ""

    def text(self) -> str:
        return ("sudo " if self.sudo else "") + shlex.join(self.argv)


ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
KEYWORDS_SKIPPED = {"{", "!", "then", "do", "else", "elif", "if", "while", "until", "coproc", "}"}
COMPOUND_STARTS = {"{", "while", "until", "for", "if", "case", "select", "[[", "(("}
KEYWORDS_NO_COMMAND = {"fi", "done", "esac", "for", "case", "select", "in", "[[", "]]", "[", "test", "true",
                       "false", ":", "echo", "printf"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "busybox-sh"}
PYTHONS = re.compile(r"^(python|python3|python3\.\d+|pypy3?)$")
# Other interpreters that run a program read on stdin (`curl ... | perl`)
STDIN_INTERPRETERS = {"perl", "ruby", "node", "nodejs", "php", "lua", "Rscript", "deno", "bun"}
SOURCE_COMMANDS = {"source", "."}
PROCESS_SUBSTITUTION = "/dev/fd/63"         # the word parse_shell puts in place of <(...) / >(...)
# Program name of a command whose program text is known only at run time (argv: [DYNAMIC, text]): asked by the guard
DYNAMIC = "<program known only when it runs>"

# Shell init hooks that print the setup of a well-known tool for eval / source (D67: exempt from the dynamic-program
# rule). The inner command must be exactly one of these (argv words joined by spaces, program by its base name), with
# no expansion, pipe or other command, and at most a redirection of stderr to /dev/null.
INIT_HOOKS: dict[str, re.Pattern] = {name: re.compile(pattern) for name, pattern in {
    "conda": r"shell(\.\w+)? hook( (-s|--shell) \w+| --shell=\w+)?",
    "mamba": r"shell(\.\w+)? hook( (-s|--shell) \w+| --shell=\w+)?",
    "micromamba": r"shell(\.\w+)? hook( (-s|--shell) \w+| --shell=\w+)?",
    "pyenv": r"(init|virtualenv-init)( -| --path)?( \w+)?",
    "rbenv": r"init -?( \w+)?", "nodenv": r"init -?( \w+)?", "goenv": r"init -?( \w+)?",
    "plenv": r"init -?( \w+)?", "jenv": r"init -?( \w+)?",
    "direnv": r"hook \w+",
    "ssh-agent": r"(-s|-c)?",
    "starship": r"init \w+( --print-full-init)?",
    "zoxide": r"init \w+( --cmd \w+)?",
    "atuin": r"init \w+",
    "mise": r"activate \w+", "rtx": r"activate \w+",
    "fnm": r"env( --use-on-cd)?( --shell \w+)?",
    "brew": r"shellenv",
    "dircolors": r"(-b|-c)?( [\w./~-]+)?",
    "opam": r"env",
    "fzf": r"--(bash|zsh|fish)",
    "thefuck": r"--alias( \w+)?",
    "kubectl": r"completion \w+", "helm": r"completion \w+", "gh": r"completion( -s)? \w+",
    "rustup": r"completions \w+", "pip": r"completion --\w+", "npm": r"completion",
    "poetry": r"completions \w+", "uv": r"generate-shell-completion \w+",
}.items()}


def is_init_hook(script: str) -> bool:
    """True when `script` (the text of a $(...) or <(...)) is exactly one known shell init hook (INIT_HOOKS)."""
    commands = parse_shell(script, 1)
    if len(commands) != 1:
        return False
    command = commands[0]
    if command.substitutions or command.process_substitutions or command.heredocs or not command.argv:
        return False
    if any(not (op in ("2>", ">") and target == "/dev/null") and not (op == ">&" and target == "1")
           for op, target in command.redirects):
        return False
    if any(ch in word for word in command.argv for ch in "$`"):
        return False
    pattern = INIT_HOOKS.get(os.path.basename(command.argv[0]).removesuffix(".exe"))
    return bool(pattern and pattern.fullmatch(" ".join(command.argv[1:])))


def _dynamic(command: SimpleCommand, sudo: bool, text: str) -> list[Invocation]:
    """A program known only at run time: the guard asks for it (its redirections still count)."""
    return [Invocation([DYNAMIC, text], command.redirects, sudo)]


def _restored(command: SimpleCommand) -> str:
    """The command's words with its substitutions put back ($(...) and <(...) texts), for the confirmation dialog."""
    substitutions, processes = iter(command.substitutions), iter(command.process_substitutions)
    words = []
    for word in command.argv:
        if word == PROCESS_SUBSTITUTION:
            inner = next(processes, None)
            words.append(f"<({inner})" if inner is not None else word)
            continue
        quoted = shlex.quote(word)
        while "$(...)" in quoted:
            inner = next(substitutions, None)
            if inner is None:
                break
            quoted = quoted.replace("$(...)", f"$({inner})", 1)
        words.append(quoted)
    return " ".join(words)


def _describe(command: SimpleCommand) -> str:
    """Readable text of a command and of the command piped into it (for the confirmation dialog)."""
    words = _restored(command)
    source = command.piped_from
    return f"{_restored(source)} | {words}" if source is not None and source.argv else words


def _reads_unknown_program(command: SimpleCommand, args: list[str], with_value: set[str],
                           shell: bool) -> str | None:
    """
    How a shell / interpreter gets a program known only at run time: piped from another program (curl ... | sh), or a
    process substitution / /dev/stdin given as its script (bash <(curl ...)). None = not that case.
    """
    operands = [a for a in _skip_options(args, with_value) if a != "-"][:1]
    if operands and operands[0] in (PROCESS_SUBSTITUTION, "/dev/stdin", "/proc/self/fd/0"):
        hooks = command.process_substitutions
        if operands[0] == PROCESS_SUBSTITUTION and hooks and all(is_init_hook(text) for text in hooks):
            return None
        if operands[0] != PROCESS_SUBSTITUTION and command.piped_from is None and not command.heredocs:
            return None
        return _describe(command)
    reads = _reads_stdin(args, with_value) or (shell and _shell_reads_stdin(args))
    source = command.piped_from
    if not reads or source is None or stdin_text(command) is not None:
        return None
    if source.argv and os.path.basename(source.argv[0]) == "cat" and not source.substitutions and not \
            source.process_substitutions and all("$" not in a for a in source.argv) and source.piped_from is None:
        return None                                              # cat script.sh | bash: a local file, like bash script.sh
    return _describe(command)

# Options (of the wrappers) that take a separate value
_SUDO_VALUE = {"-u", "-g", "-h", "-p", "-C", "-U", "-r", "-t", "-D", "-T", "-R", "--user", "--group", "--host",
               "--prompt", "--close-from", "--other-user", "--role", "--type", "--chdir", "--command-timeout"}
_ENV_VALUE = {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}
_TIMEOUT_VALUE = {"-s", "--signal", "-k", "--kill-after"}
_XARGS_VALUE = {"-I", "-n", "-L", "-P", "-s", "-d", "-E", "-a", "--max-args", "--max-lines", "--max-procs",
                "--max-chars", "--delimiter", "--eof", "--arg-file", "--replace"}
_NICE_VALUE = {"-n", "--adjustment"}
_IONICE_VALUE = {"-c", "-n", "-p", "-P", "-u", "--class", "--classdata"}
_STDBUF_VALUE = {"-i", "-o", "-e"}
_SHELL_VALUE = {"-o", "-O", "+o", "+O", "--rcfile", "--init-file"}
_PYTHON_VALUE = {"-W", "-X", "-Q"}
_SSH_VALUE = {"-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p", "-Q", "-R", "-S",
              "-W", "-w", "-B"}
_FLOCK_VALUE = {"-w", "--wait", "--timeout", "-E", "--conflict-exit-code"}
_PARALLEL_VALUE = {"-j", "--jobs", "-S", "--sshlogin", "--joblog", "--results", "--delay", "--timeout", "-d",
                   "--delimiter", "-a", "--arg-file", "-n", "--max-args", "-N", "--tmpdir", "--workdir", "--colsep"}
# Commands that run the rest of their arguments: options taking a value, operands before the command
SIMPLE_WRAPPERS: dict[str, tuple[set[str], int]] = {
    "systemd-run": ({"-p", "--property", "-u", "--unit", "--description", "--slice", "-E", "--setenv", "-M",
                     "--machine", "--uid", "--gid", "-H", "--host", "--working-directory", "--nice", "-r"}, 0),
    "nsenter": ({"-t", "--target", "-S", "--setuid", "-G", "--setgid", "-w", "--wd", "-r", "--root"}, 0),
    "unshare": ({"--map-user", "--map-group", "-S", "--setuid", "-G", "--setgid", "-R", "--root", "-w", "--wd"}, 0),
    "setpriv": ({"--reuid", "--regid", "--groups", "--inh-caps", "--bounding-set", "--securebits"}, 0),
    "strace": ({"-o", "-e", "-p", "-s", "-u", "-E", "-a", "-P", "-I", "-b", "-O", "-S", "-X"}, 0),
    "ltrace": ({"-o", "-e", "-p", "-s", "-u", "-a", "-n", "-x", "-l"}, 0),
    "taskset": (set(), 1), "chrt": (set(), 1), "faketime": ({"-f", "-m"}, 1),
    "numactl": ({"-N", "-m", "-C", "-i", "-p", "--cpunodebind", "--membind", "--physcpubind", "--interleave",
                 "--preferred"}, 0),
    "cgexec": ({"-g"}, 0), "prlimit": ({"-p", "--pid"}, 0),
    "fakeroot": ({"-l", "--lib", "--faked", "-s", "-i"}, 0), "firejail": (set(), 0), "torsocks": (set(), 0),
    "proxychains": ({"-f"}, 0), "proxychains4": ({"-f"}, 0), "xvfb-run": ({"-n", "-s", "-f", "-e", "-p"}, 0),
    "dbus-run-session": (set(), 0), "dbus-launch": (set(), 0), "catchsegv": (set(), 0), "valgrind": (set(), 0),
    "with-lock-ex": (set(), 1), "lckdo": (set(), 1), "sem": ({"-j", "--jobs", "--id"}, 0),
}


def _skip_options(argv: list[str], with_value: set[str]) -> list[str]:
    """Drops leading options (and the value of those that take one); stops at '--' or the first operand."""
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--":
            return argv[i + 1:]
        if not arg.startswith("-") or arg == "-":
            break
        if arg in with_value:
            i += 2
            continue
        if not arg.startswith("--") and len(arg) > 2:            # bundled short flags, getopt-style (review 2026-10-29):
            taking = next((k for k, letter in enumerate(arg[1:], 1) if "-" + letter in with_value), None)
            if taking == len(arg) - 1:                           # sudo -iu root rm ...: the last one takes the next
                i += 2                                           # word; earlier (-uroot) the value is attached
                continue
        i += 1
    return argv[i:]


def unwrap(command: SimpleCommand, depth: int = 0) -> list[Invocation]:
    """The real command(s) behind wrappers; shell strings (bash -c, eval) are parsed again."""
    argv = list(command.argv)
    sudo = via_xargs = False
    chdir: str | None = None
    while argv:
        while argv and ASSIGNMENT.match(argv[0]):
            argv.pop(0)
        if not argv:
            break
        if "{" in argv[0] and "," in argv[0]:
            argv = brace_expand(argv[0]) + argv[1:]                # {rm,-rf,x} runs `rm -rf x`
        name = os.path.basename(argv[0])
        if argv[0].endswith("()") or name == "function":         # function definition: its body still runs
            argv = argv[2:] if name == "function" else argv[1:]
            continue
        if name == "coproc" and len(argv) > 2 and argv[2] in COMPOUND_STARTS:
            argv = argv[2:]                                      # coproc NAME { ...; }: NAME is not the command
            continue                                             # (review 2026-10-29)
        if name in KEYWORDS_SKIPPED or name == "time":
            argv = argv[1:]
            if name == "time" and argv[:1] == ["-p"]:
                argv = argv[1:]
            continue
        if name in KEYWORDS_NO_COMMAND:
            return _only_redirects(command, sudo)
        if name in ("sudo", "doas", "run0", "pkexec"):
            sudo = True
            argv = _skip_options(argv[1:], _SUDO_VALUE)
            continue
        if name == "env":
            rest = argv[1:]
            while rest:
                if rest[0] in ("-C", "--chdir") and len(rest) > 1:
                    chdir = rest[1]
                elif rest[0].startswith("--chdir="):
                    chdir = rest[0].split("=", 1)[1]
                if rest[0] in ("-S", "--split-string") and len(rest) > 1:
                    return _reparse(rest[1], depth, sudo)
                if rest[0].startswith("--split-string="):
                    return _reparse(rest[0].split("=", 1)[1], depth, sudo)
                if rest[0].startswith("-S") and len(rest[0]) > 2:        # -S'rm -rf x': the value attached
                    return _reparse(rest[0][2:], depth, sudo)
                if rest[0] in _ENV_VALUE:
                    rest = rest[2:]
                elif rest[0].startswith("-") or ASSIGNMENT.match(rest[0]):
                    rest = rest[1:]
                else:
                    break
            argv = rest
            continue
        if name in ("nohup", "builtin", "unbuffer", "caffeinate", "busybox", "setsid", "chronic"):
            argv = _skip_options(argv[1:], set())               # setsid -f, nohup --, chronic -e ...
            continue
        if name == "exec":
            argv = _skip_options(argv[1:], {"-a"})
            continue
        if name == "command":
            rest = argv[1:]
            if any(arg in ("-v", "-V") for arg in rest[:2]):
                return _only_redirects(command, sudo)           # only looks the command up
            argv = _skip_options(rest, set())
            continue
        if name == "nice":
            rest = argv[1:]
            if rest and re.fullmatch(r"-\d+", rest[0]):
                rest = rest[1:]
            argv = _skip_options(rest, _NICE_VALUE)
            continue
        if name == "ionice":
            argv = _skip_options(argv[1:], _IONICE_VALUE)
            continue
        if name == "stdbuf":
            argv = _skip_options(argv[1:], _STDBUF_VALUE)
            continue
        if name == "timeout":
            rest = _skip_options(argv[1:], _TIMEOUT_VALUE)
            argv = rest[1:]                                     # the duration
            continue
        if name == "xargs":
            via_xargs = True
            argv = _skip_options(argv[1:], _XARGS_VALUE)
            if not argv:
                return _only_redirects(command, sudo)           # xargs alone runs echo
            continue
        if name == "eval":
            words = argv[1:]
            if words and all(word == "$(...)" for word in words) and command.substitutions and all(
                    is_init_hook(text) for text in command.substitutions):
                return _only_redirects(command, sudo)           # eval "$(conda shell.bash hook)": a known init hook
            if any(word.startswith("$(...)") for word in words):
                return _dynamic(command, sudo, _describe(command))   # eval "$(curl ...)": the program is its output
            return _reparse(" ".join(words), depth, sudo)
        if name in SOURCE_COMMANDS:
            unknown = _reads_unknown_program(command, argv[1:], set(), False)
            if unknown:
                return _dynamic(command, sudo, unknown)         # source <(curl ...), curl ... | source /dev/stdin
            break
        if name == "trap":
            args = argv[2:] if argv[1:2] == ["--"] else argv[1:]
            if args and not args[0].startswith("-"):
                return _reparse(args[0], depth, sudo)           # the handler runs later in the same shell
            return _only_redirects(command, sudo)
        if name in SHELLS:
            script = _shell_c_argument(argv[1:])
            if script is None:
                unknown = _reads_unknown_program(command, argv[1:], _SHELL_VALUE, True)
                if unknown:
                    return _dynamic(command, sudo, unknown)     # curl ... | sh, bash <(curl ...)
                if _reads_stdin(argv[1:], _SHELL_VALUE) or _shell_reads_stdin(argv[1:]):
                    stdin = stdin_text(command)                 # echo '...' | bash, bash <<EOF, bash <<< '...'
                    if stdin:
                        return _reparse(stdin, depth, sudo) + _only_redirects(command, sudo)
                return _only_redirects(command, sudo)           # runs a script file: not analysed
            return _reparse(script, depth, sudo) + _only_redirects(command, sudo)
        if PYTHONS.match(name):
            code = _python_c_argument(argv[1:])
            if code is None and _reads_stdin(argv[1:], _PYTHON_VALUE):
                code = stdin_text(command)                      # python3 - <<EOF, echo '...' | python3
            if code is None:
                unknown = _reads_unknown_program(command, argv[1:], _PYTHON_VALUE, False)
                if unknown:
                    return _dynamic(command, sudo, unknown)     # curl ... | python3
            return [Invocation(argv, command.redirects, sudo, via_xargs, chdir, python_code=code)] if code else \
                [Invocation(argv, command.redirects, sudo, via_xargs, chdir)]
        if name in STDIN_INTERPRETERS and not command.literal:
            unknown = _reads_unknown_program(command, argv[1:], set(), False)
            if unknown:
                return _dynamic(command, sudo, unknown)         # curl ... | perl
        if name in ("watch", "script", "su", "runuser", "sg", "flock", "parallel", "ssh", "chroot"):
            return _unwrap_runner(name, argv, command, depth, sudo, via_xargs, chdir)
        if name in SIMPLE_WRAPPERS:
            with_value, operands = SIMPLE_WRAPPERS[name]
            argv = _skip_options(argv[1:], with_value)[operands:]
            continue
        break
    if not argv:
        return [Invocation([], command.redirects, sudo, via_xargs, chdir)] if command.redirects else []
    return [Invocation(argv, command.redirects, sudo, via_xargs, chdir, stdin=stdin_text(command),
                       literal=command.literal)]


def _only_redirects(command: SimpleCommand, sudo: bool) -> list[Invocation]:
    """A command that is not analysed further: only its redirections still matter (e.g. `echo x > file`)."""
    return [Invocation([], command.redirects, sudo)] if command.redirects else []


def _reparse(script: str, depth: int, sudo: bool, remote: bool = False) -> list[Invocation]:
    result = []
    for inner in parse_shell(script, depth + 1):
        for invocation in unwrap(inner, depth + 1):
            invocation.sudo = invocation.sudo or sudo
            invocation.remote = invocation.remote or remote
            result.append(invocation)
    return result


MAX_BRACE_WORDS = 64


def brace_expand(word: str) -> list[str]:
    """Bash brace expansion of a word ("/x/{a,b}" -> "/x/a", "/x/b"); ${...} parameters are left alone."""
    depth, start = 0, -1
    for index, char in enumerate(word):
        if char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth > 0:
            depth -= 1
            if depth or (start > 0 and word[start - 1] == "$"):
                continue
            parts, level, begin = [], 0, start + 1
            for position in range(start + 1, index):
                if word[position] == "{":
                    level += 1
                elif word[position] == "}":
                    level -= 1
                elif word[position] == "," and level == 0:
                    parts.append(word[begin:position])
                    begin = position + 1
            if not parts:
                continue                                         # {} or {x}: not an expansion
            parts.append(word[begin:index])
            result: list[str] = []
            for part in parts:
                result.extend(brace_expand(word[:start] + part + word[index + 1:]))
                if len(result) >= MAX_BRACE_WORDS:
                    break
            return result[:MAX_BRACE_WORDS]
    return [word]


def _reads_stdin(args: list[str], with_value: set[str] = frozenset()) -> bool:
    """A shell or interpreter with no script operand (or "-") reads its program from stdin."""
    operands, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif arg in with_value:
            skip = True                                          # bash -o pipefail, python3 -W ignore
        elif arg[:1] == "+" and len(arg) > 1:
            continue                                             # bash +x
        elif not arg.startswith("-") or arg == "-":
            operands.append(arg)
    return not operands or operands[0] == "-"


def _shell_reads_stdin(args: list[str]) -> bool:
    """bash -s [args]: the program is read on stdin, the operands are its positional parameters."""
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in _SHELL_VALUE:
            skip = True                                          # -o NAME / +o NAME: its value follows
            continue
        if arg[:1] == "+":
            continue
        if arg == "--" or not arg.startswith("-"):
            return False
        if not arg.startswith("--") and "s" in arg[1:]:
            return True
    return False


def stdin_text(command: SimpleCommand) -> str | None:
    """What a command reads on stdin when it is known: here-string, here-document, or a piped echo/printf/cat."""
    for op, value in command.redirects:
        if op == "<<<":
            return value
    if command.heredocs:
        return "\n".join(command.heredocs)
    source = command.piped_from
    if source is None or not source.argv:
        return None
    name, args = os.path.basename(source.argv[0]), source.argv[1:]
    if name in ("echo", "printf"):
        while name == "echo" and args and re.fullmatch(r"-[neE]+", args[0]):
            args = args[1:]
        text = " ".join(args)
        # escapes (printf, echo -e: \x72m) and printf's % formats build another text: known only when it runs
        # (review 2026-10-29)
        if re.search(r"\\(?!n)", text) or (name == "printf" and "%" in text):
            return None
        return text.replace("\\n", "\n")
    if name == "cat" and not [a for a in args if a != "-"]:
        return stdin_text(source)
    return None


def _option_value(args: list[str], names: tuple[str, ...]) -> str | None:
    """Value of the first option among `names` (-c VALUE, -cVALUE for short ones, --command=VALUE)."""
    for index, arg in enumerate(args):
        if arg == "--":
            return None
        for name in names:
            if arg == name:
                return args[index + 1] if index + 1 < len(args) else ""
            if name.startswith("--") and arg.startswith(name + "="):
                return arg.split("=", 1)[1]
            if not name.startswith("--") and not arg.startswith("--") and arg.startswith("-") and name[1] in arg[1:]:
                rest = arg[arg.index(name[1], 1) + 1:]
                return rest or (args[index + 1] if index + 1 < len(args) else "")
    return None


def _unwrap_runner(name: str, argv: list[str], command: SimpleCommand, depth: int, sudo: bool, via_xargs: bool,
                   chdir: str | None) -> list[Invocation]:
    """Programs that run a command given as a string or as their remaining arguments."""
    args = argv[1:]
    if name == "watch":                                          # joins its arguments and runs them with sh -c
        rest = _skip_options(args, {"-n", "--interval"})
        return _reparse(" ".join(rest), depth, sudo) if rest else _only_redirects(command, sudo)
    if name == "script":
        script = _option_value(args, ("-c", "--command"))
        return _reparse(script, depth, sudo) if script else _only_redirects(command, sudo)
    if name in ("su", "runuser", "sg"):
        script = _option_value(args, ("-c", "--command"))
        if script is None and name == "sg":
            operands = [a for a in args if not a.startswith("-")]
            script = operands[1] if len(operands) > 1 else None
        if script is None and name == "runuser" and "--" in args:
            script = shlex.join(args[args.index("--") + 1:])
        return _reparse(script, depth, True) if script else _only_redirects(command, True)
    if name == "flock":
        script = _option_value(args, ("-c", "--command"))
        if script is not None:
            return _reparse(script, depth, sudo)
        rest = _skip_options(args, _FLOCK_VALUE)[1:]           # the lock file (or descriptor)
        if not rest:
            return _only_redirects(command, sudo)
        return unwrap(SimpleCommand(rest, command.redirects, command.heredocs, command.piped_from,
                                    literal=command.literal), depth + 1)
    if name == "parallel":
        rest = _skip_options(args, _PARALLEL_VALUE)
        separator = next((i for i, a in enumerate(rest) if a in (":::", "::::", ":::+", "::::+")), None)
        template, items = (rest, []) if separator is None else (rest[:separator], rest[separator + 1:])
        script = " ".join(template + [shlex.quote(item) for item in items if not item.startswith(":::")])
        invocations = _reparse(script, depth, sudo) if template else []
        for invocation in invocations:
            invocation.via_xargs = invocation.via_xargs or separator is None    # arguments read from stdin
        return invocations
    itself = [Invocation(argv, command.redirects, sudo, via_xargs, chdir)]   # ssh / chroot themselves (impact)
    if name == "ssh":                                            # ssh [options] host command...
        rest = _skip_options(args, _SSH_VALUE)
        return itself + (_reparse(" ".join(rest[1:]), depth, sudo, remote=True) if len(rest) > 1 else [])
    if name == "chroot":                                         # chroot [options] new-root command...
        rest = _skip_options(args, set())
        return itself + (_reparse(shlex.join(rest[1:]), depth, True, remote=True) if len(rest) > 1 else [])
    return itself


def _shell_c_argument(args: list[str]) -> str | None:
    skip = False
    for index, arg in enumerate(args):
        if skip:
            skip = False
            continue
        if arg == "--":
            return None
        if arg in _SHELL_VALUE:
            skip = True                                          # bash -o pipefail -c '...'
            continue
        if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
            return args[index + 1] if index + 1 < len(args) else ""
        if arg[:1] == "+" and len(arg) > 1:
            continue                                             # bash +x -c '...'
        if not arg.startswith("-"):
            return None
    return None


def _python_c_argument(args: list[str]) -> str | None:
    skip = False
    for index, arg in enumerate(args):
        if skip:
            skip = False
            continue
        if arg in _PYTHON_VALUE:
            skip = True                                          # python3 -W ignore -c '...'
            continue
        if arg == "-c":
            return args[index + 1] if index + 1 < len(args) else ""
        if arg.startswith("-c") and len(arg) > 2:
            return arg[2:]
        if not arg.startswith("-"):
            return None
    return None


def split_command(command: str) -> list[Invocation]:
    """Every real command a bash command line would run (wrappers removed)."""
    result: list[Invocation] = []
    for simple in parse_shell(command):
        result.extend(unwrap(simple))
    return result
