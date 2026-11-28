"""
Detection rules of the destructive command guard (security/destructive_guard.py).

Structural only, no file system access: each real command of a shell line (shell_unwrap.split_command)
is matched against the destructive command families (rm / find -delete, git reset/clean/push/branch/
checkout/restore/stash, SQL clients and SQL text, disk and power tools, dd, recursive chmod/chown,
truncation and overwrite redirections, package uninstalls, kill, rsync --delete, mv/cp onto files,
sed -i / perl -pi, tar --remove-files) and becomes a Candidate. python_candidates() does the same on the
AST of a run_python script. What a candidate would really destroy is decided by destructive_eval.py.
"""

from __future__ import annotations

import os
import re

from engine.security.guards.destructive_commands import (  # noqa: F401  (re-exported: the guard's import path)
    _AWK_VALUE, _INSTALL_VALUE, _LN_VALUE, _RSYNC_VALUE, _TAR_VALUE_FLAGS, DISK_TOOLS, INLINE_LANGUAGES, INLINE_RISK,
    KILL_TOOLS, POWER_TOOLS, SQL_CLIENTS, SQL_DESTRUCTIVE, Candidate, _find_candidate, _git_candidates,
    _kill_candidate, _operands, _overwrite_candidate, _perl_inplace_files, _replace_candidate, _rsync_candidates,
    _sed_inplace_files, _short_flags, _sql_statements, _tar_members, _uninstall, inline_code)
from engine.security.guards.destructive_python import (  # noqa: F401  (re-exported: the guard's import path)
    _PATH_LIKE, _UNKNOWN, ARGV_POSITION, PATH_CONSTRUCTORS, PATH_METHODS, SHELL_STRING_FUNCTIONS, SQL_METHODS,
    SUBPROCESS_FUNCTIONS, TEMP_CREATED_NAME, TEMP_OBJECT_FACTORIES, TEMP_PATH_FACTORIES, VARIADIC_ARGV, PythonValues,
    _argv_candidates, _created_temp, _dotted, _literal_text, _python_unknown, _stored_names, python_candidates,
    shlex_split, variadic_argv)
from engine.security.shell.shell_parse import TOO_DEEP, SimpleCommand, parse_shell
from engine.security.shell.shell_unwrap import (ASSIGNMENT, DYNAMIC, KEYWORDS_SKIPPED, Invocation, _option_value,
                                          unwrap)


def python_c_argv(invocation: Invocation) -> list[str] | None:
    """sys.argv of `python -c CODE ARG...` when every ARG is a known word (no expansion), else None."""
    args = invocation.argv[1:]
    for index, arg in enumerate(args):
        if arg == "-c" and index + 1 < len(args):
            rest = args[index + 2:]
            if not invocation.literal and any(ch in word for word in rest for ch in "$`*?["):
                return None
            return ["-c", *rest]
        if arg.startswith("-c"):
            return None
    return None


def detect(invocation: Invocation) -> list[Candidate]:
    """Structural classification of one real command."""
    found: list[Candidate] = []
    for op, target in invocation.redirects:
        if op in (">", ">|", "&>") or (op == ">&" and not re.fullmatch(r"\d+|-", target)):
            if not target.startswith("/dev/") and not re.fullmatch(r"\d+", target):
                found.append(Candidate("truncate", invocation, targets=[target], data={"text": f"> {target}",
                                                                                       "redirect": ">"}))
        elif op in (">>", "&>>") and "$" in target:
            # Appending through a variable: `echo x >> $HOME/.bashrc`, `>> $X` (literal targets: no rule)
            found.append(Candidate("append", invocation, targets=[target], data={"text": f">> {target}",
                                                                                "redirect": ">>"}))
    if invocation.python_code is not None:
        found.extend(python_candidates(invocation.python_code, python_c_argv(invocation)))
        return found
    if not invocation.argv:
        return found
    name, args = invocation.name, invocation.argv[1:]
    if name == TOO_DEEP:                                         # commands nested beyond what the parser follows
        found.append(Candidate("unknown", invocation, data={"text": (args[0] if args else "")[:200]}))
        return found
    if name == DYNAMIC:                                          # curl | sh, source <(...), eval "$(...)" (D67)
        found.append(Candidate("unknown", invocation, data={"text": args[0] if args else "", "dynamic": True}))
        return found
    if not invocation.literal and any(ch in invocation.argv[0] for ch in "$`"):
        # The command word is a variable or a substitution (`x=rm; $x -rf`, `${RM:-rm}`, `$(...)`): the evaluation
        # resolves it when it can (known assignment or environment value), otherwise asks (D67)
        found.append(Candidate("dynamic_command", invocation, data={"text": invocation.text()}))
        return found
    inline = inline_code(name, args)
    if inline is not None:
        language, codes = inline
        if any(INLINE_RISK[language].search(code) for code in codes):
            found.append(Candidate("unknown", invocation, data={"text": invocation.text(), "inline": language}))
    if name in ("rm", "srm", "gio") and not (name == "gio" and args[:1] != ["remove"]):
        if name == "gio":
            args = args[1:]
        recursive, targets, options_done = False, [], False
        for arg in args:
            if arg == "--" and not options_done:
                options_done = True
                continue
            if arg.startswith("-") and not options_done and arg != "-":
                if arg in ("--recursive",) or "r" in _short_flags(arg).lower():
                    recursive = True
                continue
            targets.append(arg)
        if targets or invocation.via_xargs:
            found.append(Candidate("delete", invocation, targets=targets, recursive=recursive,
                                   data={"unknown_targets": invocation.via_xargs}))
    elif name == "shred":
        targets = [a for a in args if not a.startswith("-")]
        if targets:
            found.append(Candidate("delete", invocation, targets=targets, recursive=False, data={"shred": True}))
    elif name == "unlink" and args:
        found.append(Candidate("delete", invocation, targets=args[-1:], recursive=False))
    elif name == "rmdir":
        targets = [a for a in args if not a.startswith("-")]
        if targets:
            found.append(Candidate("delete", invocation, targets=targets, recursive=False, data={"rmdir": True}))
    elif name == "find":
        candidate = _find_candidate(invocation)
        if candidate:
            found.append(candidate)
    elif name == "git":
        found.extend(_git_candidates(invocation))
    elif name in SQL_CLIENTS:
        statements = _sql_statements(" ; ".join(args) + (" ; " + invocation.stdin if invocation.stdin else ""))
        if statements:
            database = next((a for a in args if not a.startswith("-") and not SQL_DESTRUCTIVE.search(a)), None)
            found.append(Candidate("sql", invocation, data={"statements": statements, "database": database,
                                                            "client": name}))
    elif name in DISK_TOOLS or name.startswith("mkfs.") or (name == "cryptsetup" and any(
            a in ("luksFormat", "erase", "luksErase") for a in args)):
        if not (name in ("fdisk", "sfdisk", "parted") and any(a in ("-l", "--list", "print") for a in args)):
            found.append(Candidate("disk", invocation))
    elif name == "dd":
        output = next((a.split("=", 1)[1] for a in args if a.startswith("of=")), None)
        if output:
            found.append(Candidate("dd", invocation, targets=[output]))
    elif name in ("chmod", "chown", "chgrp", "setfacl"):
        if any(a in ("-R", "--recursive") or (a.startswith("-") and not a.startswith("--") and "R" in a) for a in args):
            operands = [a for a in args if not a.startswith("-")]
            targets = operands[1:] if name != "setfacl" else operands
            found.append(Candidate("chmod_recursive", invocation, targets=targets, recursive=True))
    elif name == "truncate":
        targets, skip = [], False
        for arg in args:
            if skip:
                skip = False
                continue
            if arg in ("-s", "--size", "-r", "--reference"):
                skip = True
                continue
            if not arg.startswith("-"):
                targets.append(arg)
        size = _option_value(args, ("-s", "--size")) or ""
        found.extend(Candidate("truncate", invocation, targets=[t], data={"empties": not size.startswith("+")})
                     for t in targets)
    elif name == "tee" and not any(a in ("-a", "--append") for a in args):
        found.extend(Candidate("truncate", invocation, targets=[t]) for t in args if not t.startswith("-")
                     and not t.startswith("/dev/"))
    elif name in KILL_TOOLS:
        candidate = _kill_candidate(invocation)
        if candidate:
            found.append(candidate)
    elif name in POWER_TOOLS or (name == "systemctl" and args[:1] and args[0] in ("poweroff", "reboot", "halt",
                                                                                   "kexec", "suspend", "hibernate")) \
            or (name in ("init", "telinit") and args[:1] and args[0] in ("0", "6")):
        found.append(Candidate("power", invocation))
    elif name == "crontab" and "-r" in args:
        found.append(Candidate("power", invocation))
    elif name == "rsync":
        found.extend(_rsync_candidates(invocation))
    elif name in ("mv", "cp"):
        candidate = _overwrite_candidate(invocation)
        if candidate:
            found.append(candidate)
    elif name in ("ln", "install"):
        candidate = _replace_candidate(invocation)
        if candidate:
            found.append(candidate)
    elif name in ("sed", "gsed", "perl"):
        files = _perl_inplace_files(args) if name == "perl" else _sed_inplace_files(args)
        if files:
            found.append(Candidate("inplace", invocation, targets=files))
    elif name in ("tar", "gtar", "bsdtar") and "--remove-files" in args:
        members, directory = _tar_members(args)
        if directory and not invocation.chdir:
            invocation.chdir = directory
        if members:
            found.append(Candidate("delete", invocation, targets=members, recursive=True))
    else:
        packages = _uninstall(invocation.argv)
        if packages is not None:
            found.append(Candidate("uninstall", invocation, targets=packages))
    return found


DECLARATIONS = {"export", "declare", "local", "readonly", "typeset"}
READERS = {"read", "mapfile", "readarray", "getopts"}


def _record_assignments(simple: SimpleCommand, assigned: dict[str, str | None]) -> None:
    """
    The variables a simple command binds for the rest of the line. `NAME=value` alone (or after
    export/declare/local/readonly) with a literal value is known; a name bound twice, by `for NAME` / `select NAME`,
    by read/mapfile/getopts, or to a value that itself expands something becomes unknown (None). `NAME=value cmd`
    only sets the variable for cmd: nothing is recorded.
    """
    argv = list(simple.argv)
    while argv and argv[0] in KEYWORDS_SKIPPED:
        argv = argv[1:]
    if not argv:
        return

    def bind(name: str, value: str | None) -> None:
        assigned[name] = None if name in assigned else value

    if argv[0] in ("for", "select") and len(argv) > 1:
        assigned[argv[1]] = None
        return
    if os.path.basename(argv[0]) in READERS:
        for word in argv[1:]:
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", word):
                assigned[word] = None
        return
    words = argv[1:] if argv[0] in DECLARATIONS else argv
    if not all(ASSIGNMENT.match(word) or (argv[0] in DECLARATIONS and word.startswith("-")) for word in words):
        return                                                   # a real command: prefix assignments are its own
    for word in words:
        if word.startswith("-"):
            continue
        name, value = word.split("=", 1)
        known = not any(ch in value for ch in "$`") and "(...)" not in value
        bind(name, os.path.expanduser(value) if known else None)


def shell_candidates(command: str) -> list[Candidate]:
    """Candidates of a whole command line; a `cd` earlier in the line moves the folder of what follows."""
    result: list[Candidate] = []
    cwd_shift: str | None = None
    assigned: dict[str, str | None] = {}
    for simple in parse_shell(command):
        _record_assignments(simple, assigned)
        for invocation in unwrap(simple):
            if invocation.name in ("cd", "pushd") and not invocation.sudo:
                target = next((a for a in invocation.argv[1:] if not a.startswith("-")), "~")
                cwd_shift = target if not cwd_shift or target.startswith(("/", "~")) else os.path.join(cwd_shift, target)
                continue
            for candidate in detect(invocation):
                if candidate.data.get("redirect") == ">":
                    # `> f`, `: > f`, `true > f`: the redirection only empties the file (deletion guard)
                    words = [w for w in simple.argv if not ASSIGNMENT.match(w)]
                    candidate.data["empties"] = not words or os.path.basename(words[0]) in (":", "true")
                shift = invocation.chdir or cwd_shift
                if shift and invocation.chdir and cwd_shift and not invocation.chdir.startswith(("/", "~")):
                    shift = os.path.join(cwd_shift, invocation.chdir)
                candidate.cwd_shift = shift
                candidate.variables = dict(assigned)
                result.append(candidate)
    return result


# ---------------------------------------------------------------------------
