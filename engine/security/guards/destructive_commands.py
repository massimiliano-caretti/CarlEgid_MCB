"""
Command families of the destructive command guard (destructive_rules.py).

The structural Candidate, the command-family tables (SQL clients, disk / power / kill tools, destructive SQL) and
the per-family helpers detect() calls: package uninstalls, git, kill, find -delete, rsync --delete, mv/cp/ln/install
onto files, sed -i / perl -pi, tar --remove-files, inline code of other interpreters and destructive SQL text.
Structural only, no file system access.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

from engine.security.shell.shell_unwrap import PYTHONS, SHELLS, Invocation, _option_value


# ---------------------------------------------------------------------------
# Detection: structural candidates (no file system access)
# ---------------------------------------------------------------------------

@dataclass
class Candidate:
    kind: str
    invocation: Invocation
    targets: list[str] = field(default_factory=list)
    recursive: bool = False
    data: dict[str, Any] = field(default_factory=dict)
    cwd_shift: str | None = None            # cd seen earlier in the same command line
    # Variables of a shell line: None = not from a shell line (run_python code, argv lists: the rules
    # for unknown targets stay the previous ones); otherwise the plain assignments seen earlier in the same line
    # (a name bound by for/read/getopts or assigned twice maps to None: its value cannot be known)
    variables: dict[str, str | None] | None = None

    @property
    def text(self) -> str:
        return self.invocation.text() if self.invocation.argv else self.data.get("text", "")


SQL_CLIENTS = {"sqlite3", "psql", "mysql", "mariadb", "duckdb", "sqlcmd", "clickhouse-client", "cqlsh", "mongosh", "mongo"}
DISK_TOOLS = {"mkfs", "mke2fs", "mkswap", "wipefs", "fdisk", "sfdisk", "cfdisk", "parted", "sgdisk", "gdisk",
              "blkdiscard", "mkdosfs", "mkntfs", "zpool", "lvremove", "vgremove", "pvremove"}
POWER_TOOLS = {"shutdown", "reboot", "poweroff", "halt"}
KILL_TOOLS = {"kill", "pkill", "killall", "skill", "fuser"}
SQL_DESTRUCTIVE = re.compile(
    r"\b(drop\s+(table|database|schema|view|index|collection)\b|truncate\b|delete\s+from\s+[\w.\"`\[\]]+\s*(;|$)|"
    r"alter\s+table\s+[\w.\"`\[\]]+\s+drop\b|\.drop\(\)|\bdropdatabase\(\)|\bdrop\s+keyspace\b)",
    re.IGNORECASE)


def _short_flags(arg: str) -> str:
    return arg[1:] if arg.startswith("-") and not arg.startswith("--") else ""


def _uninstall(argv: list[str]) -> list[str] | None:
    """Packages removed by a package-manager command (None when the command is not an uninstall)."""
    name = os.path.basename(argv[0])
    args = argv[1:]
    if PYTHONS.match(name) and args[:2] == ["-m", "pip"]:
        name, args = "pip", args[2:]
    if name in ("uv", "poetry", "pdm", "pipenv") and args[:1] and args[0] in ("pip",):
        name, args = "pip", args[1:]
    if name in ("poetry", "pdm", "pipenv", "uv") and args[:1] and args[0] in ("remove", "uninstall"):
        return [a for a in args[1:] if not a.startswith("-")]
    verbs = {
        "pip": {"uninstall"}, "pip3": {"uninstall"}, "pipx": {"uninstall", "uninstall-all"},
        "conda": {"remove", "uninstall"}, "mamba": {"remove", "uninstall"}, "micromamba": {"remove", "uninstall"},
        "apt": {"remove", "purge", "autoremove"}, "apt-get": {"remove", "purge", "autoremove"},
        "aptitude": {"remove", "purge"}, "dnf": {"remove", "erase", "autoremove"}, "yum": {"remove", "erase"},
        "zypper": {"remove", "rm"}, "npm": {"uninstall", "remove", "rm", "un", "r", "unlink"},
        "yarn": {"remove"}, "pnpm": {"remove", "rm", "uninstall", "un"}, "brew": {"uninstall", "remove", "rm"},
        "snap": {"remove"}, "flatpak": {"uninstall", "remove"}, "cargo": {"uninstall"}, "gem": {"uninstall"},
        "port": {"uninstall"}, "apk": {"del"}, "dpkg": set(), "rpm": set(), "pacman": set(), "yay": set(),
    }
    if name in ("pacman", "yay", "paru"):
        if any(a.startswith("-R") for a in args):
            return [a for a in args if not a.startswith("-")] or ["?"]
        return None
    if name == "dpkg" and any(a in ("-r", "-P", "--remove", "--purge") for a in args):
        return [a for a in args if not a.startswith("-")] or ["?"]
    if name == "rpm" and any(a in ("-e", "--erase") for a in args):
        return [a for a in args if not a.startswith("-")] or ["?"]
    if name not in verbs:
        return None
    operands = [a for a in args if not a.startswith("-")]
    if not operands or operands[0] not in verbs[name]:
        return None
    return operands[1:] or ["(all)"] if operands[0] in ("autoremove", "uninstall-all") else operands[1:] or ["?"]


def _git_candidates(invocation: Invocation) -> list[Candidate]:
    argv = invocation.argv[1:]
    repo: str | None = None
    while argv and argv[0].startswith("-"):
        option = argv.pop(0)
        if option == "-C" and argv:
            repo = argv.pop(0) if repo is None else os.path.join(repo, argv.pop(0))
        elif option in ("-c", "--git-dir", "--work-tree", "--namespace", "--exec-path") and argv and "=" not in option:
            value = argv.pop(0)
            if option == "--work-tree":
                repo = value
        elif option.startswith("--work-tree="):
            repo = option.split("=", 1)[1]
    if not argv:
        return []
    sub, args = argv[0], argv[1:]
    data = {"repo": repo}
    flags = "".join(_short_flags(a) for a in args if not a.startswith("--"))
    if sub == "reset" and "--hard" in args:
        target = next((a for a in args if not a.startswith("-")), "HEAD")
        return [Candidate("git_reset_hard", invocation, data={**data, "target": target})]
    if sub == "clean" and ("f" in flags or "--force" in args) and not ("n" in flags or "--dry-run" in args):
        return [Candidate("git_clean", invocation, data={**data, "args": args})]
    if sub == "push":
        operands = [a for a in args if not a.startswith("-")]
        force = ("--force" in args or "f" in flags or any(a.startswith("--force-with-lease") or a == "--force-if-includes"
                                                          for a in args)
                 or "--mirror" in args or "--delete" in args or "d" in flags
                 or any(a.startswith("+") or a.startswith(":") for a in operands[1:]))
        if force:
            return [Candidate("git_push_force", invocation, data={**data, "operands": operands, "args": args})]
        return []
    if sub == "branch":
        delete_forced = ("D" in flags or ("--delete" in args or "d" in flags) and ("--force" in args or "f" in flags))
        if delete_forced:
            branches = [a for a in args if not a.startswith("-")]
            return [Candidate("git_branch_delete", invocation, data={**data, "branches": branches})]
        return []
    if sub == "rm" and "--cached" not in args:
        paths = _operands(args, {"--pathspec-from-file"})
        recursive = "r" in flags
        if paths:
            return [Candidate("delete", invocation, targets=paths, recursive=recursive, data={**data, "git": True})]
        return []
    if sub == "worktree" and args[:1] == ["remove"]:
        paths = [a for a in args[1:] if not a.startswith("-")]
        if paths:
            return [Candidate("delete", invocation, targets=paths[:1], recursive=True, data={**data, "git": True})]
        return []
    if sub == "stash" and args[:1] and args[0] in ("drop", "clear"):
        return [Candidate("git_stash_drop", invocation, data={**data, "action": args[0], "args": args[1:]})]
    if sub in ("checkout", "restore", "switch"):
        if sub == "restore":
            if ("--staged" in args or "S" in flags) and not ("--worktree" in args or "W" in flags):
                return []                                        # only unstages: nothing lost
            paths = [a for a in args if not a.startswith("-")]
            if "--" in args:
                paths = args[args.index("--") + 1:]
            return [Candidate("git_discard", invocation, data={**data, "paths": paths or ["."], "explicit": True})]
        if sub == "switch":
            if "--discard-changes" in args or "f" in flags or "--force" in args:
                return [Candidate("git_discard", invocation, data={**data, "paths": ["."], "explicit": True})]
            return []
        if "f" in flags or "--force" in args:
            return [Candidate("git_discard", invocation, data={**data, "paths": ["."], "explicit": True})]
        if "--" in args:
            paths = args[args.index("--") + 1:]
            return [Candidate("git_discard", invocation, data={**data, "paths": paths or ["."], "explicit": True})]
        operands = [a for a in args if not a.startswith("-")]
        if operands:                                              # `git checkout .` / `git checkout file.py`
            return [Candidate("git_discard", invocation, data={**data, "paths": operands, "explicit": False})]
    return []


def _kill_candidate(invocation: Invocation) -> Candidate | None:
    name, args = invocation.name, invocation.argv[1:]
    if name == "kill":
        if any(a in ("-l", "-L", "--list", "--table") for a in args):
            return None
        targets, skip_next = [], False
        for arg in args:
            if skip_next:
                skip_next = False
                continue
            if arg in ("-s", "-n", "--signal"):
                skip_next = True
                continue
            if arg == "--":
                continue
            if arg.startswith("-") and not re.fullmatch(r"-\d+", arg):
                continue                                        # -9, -TERM, -SIGKILL
            if re.fullmatch(r"-\d+", arg) and not targets and arg in args[:1] and len(args) > 1:
                continue                                        # kill -9 PID: the signal
            targets.append(arg)
        return Candidate("kill", invocation, targets=targets) if targets else None
    if name == "fuser":
        return Candidate("kill", invocation, data={"pattern": True}) if any("k" in _short_flags(a) for a in args) else None
    return Candidate("kill", invocation, data={"pattern": True})


def _find_candidate(invocation: Invocation) -> Candidate | None:
    args = invocation.argv[1:]
    starts = []
    for arg in args:
        if arg.startswith("-") or arg in ("(", "!", ")"):
            break
        starts.append(arg)
    deleting = "-delete" in args
    for index, arg in enumerate(args):
        if arg in ("-exec", "-execdir", "-ok", "-okdir") and index + 1 < len(args):
            program = os.path.basename(args[index + 1])
            if program in ("rm", "shred", "unlink", "srm") or (program in SHELLS and "rm " in " ".join(args[index + 1:])):
                deleting = True
    if not deleting:
        return None
    return Candidate("find_delete", invocation, targets=starts or ["."], recursive=True)


_RSYNC_VALUE = {"-e", "--rsh", "-f", "--filter", "--exclude", "--include", "--exclude-from", "--include-from",
                "--files-from", "-T", "--temp-dir", "--compare-dest", "--copy-dest", "--link-dest", "-B",
                "--block-size", "--backup-dir", "--suffix", "--chmod", "--chown", "--rsync-path", "--log-file",
                "--partial-dir", "--max-size", "--min-size", "--timeout", "--port", "--bwlimit", "-M", "--remote-option"}


def _operands(args: list[str], with_value: set[str]) -> list[str]:
    """Non-option arguments (options taking a separate value skipped; everything after -- is an operand)."""
    operands, skip, done = [], False, False
    for arg in args:
        if skip:
            skip = False
        elif done or not arg.startswith("-") or arg == "-":
            operands.append(arg)
        elif arg == "--":
            done = True
        elif arg in with_value:
            skip = True
    return operands


def _rsync_candidates(invocation: Invocation) -> list[Candidate]:
    """rsync --delete* removes destination files missing from the source; --remove-source-files the sources."""
    args = invocation.argv[1:]
    operands = _operands(args, _RSYNC_VALUE)
    if len(operands) < 2:
        return []
    found = []
    if any(a in ("--del", "--delete") or a.startswith("--delete-") for a in args):
        found.append(Candidate("rsync_delete", invocation, targets=operands[-1:]))
    if "--remove-source-files" in args:
        local = [s for s in operands[:-1] if not re.match(r"^[^/]*:", s)]
        if local:
            found.append(Candidate("delete", invocation, targets=local, recursive=True))
    return found


def _overwrite_candidate(invocation: Invocation) -> Candidate | None:
    """
    mv/cp onto existing files (without -n / -i / --backup they are replaced). mv also moves its sources away: data
    "move" lets the evaluation confirm a move of the user's files into a temporary or CarlEgid folder (deletion guard).
    """
    args = invocation.argv[1:]
    short = "".join(_short_flags(a) for a in args if a != "--")
    move = invocation.name == "mv"
    no_clobber = ("n" in short or "i" in short or "b" in short
                  or any(a in ("--no-clobber", "--interactive", "--update=none") or a.startswith("--backup") for a in args))
    if no_clobber and not move:
        return None
    target_dir = _option_value(args, ("-t", "--target-directory"))
    operands = _operands(args, {"-t", "--target-directory", "-S", "--suffix"})
    operands = [a for a in operands if a != target_dir]
    if no_clobber:
        # mv -n / -i / -b replaces nothing: it matters only as a move AWAY (absolute, ~, $VAR or scratch destinations)
        destination = target_dir if target_dir is not None else (operands[-1] if len(operands) >= 2 else "")
        if not destination.startswith(("/", "~", "$")) and "scratch" not in destination and ".." not in destination:
            return None
    extra = {"move": move, "no_clobber": no_clobber}
    if target_dir is not None:
        return Candidate("overwrite", invocation, targets=[target_dir], data={"sources": operands, "into": True, **extra})
    if len(operands) < 2:
        return None
    return Candidate("overwrite", invocation, targets=operands[-1:],
                     data={"sources": operands[:-1], "into": "T" not in short and "--no-target-directory" not in args,
                           **extra})


_LN_VALUE = {"-t", "--target-directory", "-S", "--suffix"}
_INSTALL_VALUE = _LN_VALUE | {"-m", "--mode", "-o", "--owner", "-g", "--group", "--strip-program"}


def _replace_candidate(invocation: Invocation) -> Candidate | None:
    """
    `ln -f` / `ln -sf` and `install` onto existing files: the destination is replaced like `cp` onto it (the old
    content is gone). ln without -f refuses an existing destination; -b / --backup keeps it; install -d only makes
    folders. data "link": the evaluation skips a destination that is itself a symbolic link (only the link changes).
    """
    args = invocation.argv[1:]
    short = "".join(_short_flags(a) for a in args if a != "--")
    if invocation.name == "ln":
        if "f" not in short and "--force" not in args:
            return None
        with_value = _LN_VALUE
    else:
        if "d" in short or "--directory" in args:
            return None
        with_value = _INSTALL_VALUE
    if "b" in short or any(a.startswith("--backup") for a in args):
        return None
    target_dir = _option_value(args, ("--target-directory",)) or next(
        (args[i + 1] for i, a in enumerate(args[:-1]) if a == "-t"), None)
    operands = [a for a in _operands(args, with_value) if a != target_dir]
    extra = {"move": False, "no_clobber": False, "link": invocation.name == "ln"}
    if target_dir is not None:
        return Candidate("overwrite", invocation, targets=[target_dir], data={"sources": operands, "into": True, **extra})
    if len(operands) < 2:
        return None
    no_target_directory = "T" in short or "--no-target-directory" in args or (
        invocation.name == "ln" and ("n" in short or "--no-dereference" in args))
    return Candidate("overwrite", invocation, targets=operands[-1:],
                     data={"sources": operands[:-1], "into": not no_target_directory, **extra})


def _sed_inplace_files(args: list[str]) -> list[str]:
    """Files edited in place by sed -i without a backup suffix (empty list otherwise)."""
    inplace = backup = script_given = done = False
    files: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if done or not arg.startswith("-") or arg == "-":
            files.append(arg)
        elif arg == "--":
            done = True
        elif arg.startswith("--"):
            if arg.startswith("--in-place"):
                inplace, backup = True, bool(arg.partition("=")[2])
            elif arg in ("--expression", "--file", "--line-length"):
                script_given = script_given or arg != "--line-length"
                index += 1
            elif arg.startswith(("--expression=", "--file=")):
                script_given = True
        else:
            flags = arg[1:]
            for position, flag in enumerate(flags):
                if flag == "i":
                    inplace, backup = True, bool(flags[position + 1:])
                    break
                if flag in "efl":
                    script_given = script_given or flag != "l"
                    if position + 1 == len(flags):
                        index += 1                           # the value is the next argument
                    break
    if not script_given:
        files = files[1:]                                    # the first operand is the script
    return files if inplace and not backup else []


def _perl_inplace_files(args: list[str]) -> list[str]:
    """Files edited in place by perl -i (-pi -e ...) without a backup extension."""
    inplace = backup = code_given = False
    files: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if files or not arg.startswith("-") or arg == "-":
            files.append(arg)
            continue
        if arg == "--":
            files.extend(args[index:])
            break
        flags = arg[1:]
        for position, flag in enumerate(flags):
            if flag == "i":
                inplace, backup = True, bool(flags[position + 1:])
                break
            if flag in "eE":
                code_given = True
                if position + 1 == len(flags):
                    index += 1
                break
            if flag in "IMmdDxlo0C":                            # the rest of the cluster is the value
                break
    if not code_given:
        files = files[1:]                                    # the first operand is the script file
    return files if inplace and not backup else []


_TAR_VALUE_FLAGS = set("fCbTXgKNVLHF")


def _tar_members(args: list[str]) -> tuple[list[str], str | None]:
    """Files given to tar (the archive excluded) and the -C folder: --remove-files deletes the members."""
    members: list[str] = []
    directory: str | None = None
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg.startswith("--"):
            option, has_value, value = arg.partition("=")
            if option in ("--directory", "--file", "--exclude", "--files-from", "--exclude-from", "--transform",
                          "--owner", "--group", "--mode", "--format", "--newer", "--after-date", "--label",
                          "--use-compress-program", "--to-command", "--checkpoint-action", "--blocking-factor"):
                if not has_value:
                    value = args[index] if index < len(args) else ""
                    index += 1
                if option == "--directory":
                    directory = value
            continue
        old_style = index == 1 and re.fullmatch(r"[A-Za-z]+", arg) is not None
        if arg.startswith("-") and arg != "-" or old_style:
            flags = arg.lstrip("-")
            for position, flag in enumerate(flags):
                if flag not in _TAR_VALUE_FLAGS:
                    continue
                if arg.startswith("-") and position + 1 < len(flags) and not old_style:
                    value = flags[position + 1:]                     # -fa.tar / -C/dir
                    if flag == "C":
                        directory = value
                    break
                value = args[index] if index < len(args) else ""
                index += 1
                if flag == "C":
                    directory = value
            continue
        members.append(arg)
    return members, directory


# Inline code of other interpreters (D67): perl -e, ruby -e, node -e / -p, php -r, awk programs. Python -c is read as
# Python (python_candidates); these are scanned for what can run programs, delete / move / write files, kill
# processes or build code at run time: such code is asked like a command known only when it runs.
INLINE_RISK = {
    "perl": re.compile(r"\b(unlink|rmtree|remove_tree|rmdir|rename|truncate|system|exec|qx|kill|eval|syscall|fork|"
                       r"move|copy)\b|File::|`|\bopen\b[^;]*?,\s*['\"]\s*(\+?[<>]|\||-\|)|\bopen\b[^;]*\|\s*['\"]"),
    "ruby": re.compile(r"\b(system|exec|spawn|fork|eval|instance_eval|class_eval|send|public_send|const_get|syscall|"
                       r"FileUtils|Open3|File\.(delete|unlink|rename|write|truncate|open)|Dir\.(rmdir|delete|unlink)|"
                       r"IO\.(popen|write)|Process\.kill)\b|`|%x"),
    "node": re.compile(r"child_process|\b(exec|execSync|execFile|execFileSync|spawn|spawnSync|fork)\s*\(|"
                       r"\b(rm|rmdir|unlink|rename|truncate|writeFile|appendFile|copyFile|cp)(Sync)?\s*\(|"
                       # import() like require(): a literal module is read for what it calls (the other
                       # alternatives); a computed one is asked
                       r"createWriteStream|process\.kill|\beval\s*\(|\bFunction\s*\(|\bimport\s*\(\s*[^'\"`\s)]|"
                       r"\brequire\s*\(\s*[^'\"`\s)]|\b(Deno|Bun)\.(run|remove|writeTextFile|writeFile|Command|spawn|write)"),
    "php": re.compile(r"\b(unlink|rmdir|rename|system|exec|shell_exec|passthru|popen|proc_open|pcntl_exec|eval|assert|"
                      r"file_put_contents|fopen|fwrite|copy|ftruncate|posix_kill|create_function|call_user_func|"
                      r"base64_decode)\b|`|\$\w+\s*\("),
    # awk: system(), a pipe from / to a command (cmd | getline, print | cmd), print / printf into a file
    "awk": re.compile(r"\bsystem\s*\(|\|\s*&?\s*getline\b|\bprintf?\b[^;}]*?(?<!\|)\|(?!\|)|\bprintf?\b[^;}]*?>"),
}
INLINE_LANGUAGES = {"perl": "perl", "ruby": "ruby", "node": "node", "nodejs": "node", "deno": "node", "bun": "node",
                    "php": "php", "awk": "awk", "gawk": "awk", "mawk": "awk", "nawk": "awk", "busybox-awk": "awk"}
_AWK_VALUE = {"-F", "-v", "-f", "--file", "--assign", "--field-separator", "-i", "--include", "-l", "--load",
              "-E", "--exec"}


def inline_code(name: str, args: list[str]) -> tuple[str, list[str]] | None:
    """(language, code texts) of an interpreter given its program on the command line; None = no inline code."""
    language = INLINE_LANGUAGES.get(name)
    if language is None:
        return None
    codes: list[str] = []
    if language == "awk":
        index = 0
        while index < len(args):
            arg = args[index]
            if arg in ("-e", "--source") and index + 1 < len(args):
                codes.append(args[index + 1])
                index += 2
                continue
            if arg in ("-f", "--file") or arg.startswith(("--file=", "-f")):
                return None if not codes else (language, codes)  # the program is a file: not analysed (as bash x.sh)
            if arg == "--":
                index += 1
                break
            if arg in _AWK_VALUE:
                index += 2
                continue
            if arg.startswith("-") and arg != "-":
                index += 1
                continue
            break
        if not codes and index < len(args):
            codes.append(args[index])                            # the first operand is the program
        return (language, codes) if codes else None
    flags = {"perl": ("e", "E"), "ruby": ("e",), "node": ("e", "p"), "php": ("r",)}[language]
    long_options = {"node": ("--eval", "--print"), "deno": ("eval",)}.get(language, ())
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--" or (not arg.startswith("-") and not (language == "node" and arg == "eval")):
            break
        option, _, attached = arg.partition("=")
        if option in long_options:
            value = attached if attached else (args[index + 1] if index + 1 < len(args) else "")
            codes.append(value)
            index += 1 if attached else 2
            continue
        short = arg[1:] if arg.startswith("-") and not arg.startswith("--") else ""
        position = next((short.index(flag) for flag in flags if flag in short), -1)
        if position >= 0:
            rest = short[position + 1:]
            if rest and language in ("perl", "ruby", "php"):
                codes.append(rest)                               # -e'code' attached
                index += 1
            else:
                codes.append(args[index + 1] if index + 1 < len(args) else "")
                index += 2
            continue
        index += 1
    return (language, codes) if codes else None


def _sql_statements(text: str) -> list[str]:
    """Destructive SQL statements in a text (comments removed; DELETE with WHERE is not destructive here)."""
    text = re.sub(r"--[^\n]*|/\*.*?\*/", " ", text, flags=re.DOTALL)
    statements = []
    for statement in re.split(r";", text):
        statement = " ".join(statement.split())
        if not statement:
            continue
        lowered = statement.lower()
        if re.search(r"\bdelete\s+from\b", lowered) and re.search(r"\bwhere\b", lowered):
            continue
        if SQL_DESTRUCTIVE.search(statement + ";"):
            statements.append(statement[:200])
    return statements
