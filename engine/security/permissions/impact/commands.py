"""The impact of a shell command line and of a Python script (each can run the other)."""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from engine.security.guards.destructive_guard import (PYTHONS, Invocation, SimpleCommand, _dotted, _literal_text,
                                               shlex_split, split_command, unwrap)
from engine.security.guards.destructive_rules import (ARGV_POSITION, SHELL_STRING_FUNCTIONS, SUBPROCESS_FUNCTIONS, VARIADIC_ARGV,
                                               variadic_argv)
from engine.security.shell.shell_parse import TOO_DEEP
from engine.security.shell.shell_unwrap import DYNAMIC

if TYPE_CHECKING:
    pass

from engine.security.permissions.impact.model import (
    COPIERS,
    DELETERS,
    INTERPRETERS,
    Impact,
    NETWORK_CLIENTS,
    NETWORK_MODULES,
    NO_TOUCH,
    OWNERS,
    PATTERN_FIRST,
    READERS,
    URL_PATTERN,
    WRITERS,
)
from engine.security.permissions.impact.downloads import run_as_downloaded, substituted_installers
from engine.security.permissions.impact.words import (
    _archive,
    _copy_like,
    _find,
    _git,
    _hosts_in,
    _network_client,
    _operands,
    _package_install,
    _pathlike,
    _pattern_first,
    _process_control,
    _resolve,
    _resolve_entry,
)


def invocation_impact(invocation: Invocation, base: Path, impact: Impact) -> None:
    """Adds what one real command touches."""
    if invocation.remote:
        return                                                  # runs on another machine / root (ssh, chroot)
    if invocation.sudo:
        impact.sudo = True
    for op, target in invocation.redirects:
        if op in (">", ">>", ">|", "&>", "&>>", "<>") or (op == ">&" and not re.fullmatch(r"\d+|-", target)):
            if not re.fullmatch(r"\d+", target):
                impact.add("writes", _resolve(target, base))
        elif op in ("<",):
            impact.add("reads", _resolve(target, base))
    if invocation.python_code is not None:
        impact.merge(python_impact(invocation.python_code, base))
        return
    if not invocation.argv:
        return
    name, args = invocation.name, invocation.argv[1:]
    _hosts_in(args, impact)                                     # URLs in any argument are network destinations
    if name in NO_TOUCH:
        return
    if name == "git":
        _git(invocation, base, impact)
        return
    if _package_install(invocation, base, impact):
        return
    if _process_control(invocation, impact):
        return
    if name in NETWORK_CLIENTS:
        _network_client(invocation, base, impact)
        return
    if name in DELETERS:
        resolve = _resolve if name in ("shred", "srm") else _resolve_entry       # shred overwrites a link's target
        for operand in _operands(args):
            impact.add("deletes", resolve(operand, base))
        return
    if name in WRITERS:
        for operand in _operands(args, {"-m", "--mode", "-d", "--date", "-r", "--reference", "-t"}):
            impact.add("writes", _resolve(operand, base))
        return
    if name in ("truncate", "tee"):
        for operand in _operands(args, {"-s", "--size", "-r", "--reference"}):
            impact.add("writes", _resolve(operand, base))
        return
    if name in OWNERS:
        operands = _operands(args, {"--reference", "-m", "-x", "-M", "-X"})
        for operand in (operands if name in ("setfacl", "chattr") else operands[1:]):
            impact.add("writes", _resolve(operand, base))
        return
    if name in COPIERS:
        _copy_like(invocation, base, impact)
        return
    if name in ("tar", "unzip", "7z", "unrar", "zip", "gzip", "gunzip", "bzip2", "xz", "zstd"):
        _archive(invocation, base, impact)
        return
    if name == "dd":
        for arg in args:
            if arg.startswith("if="):
                impact.add("reads", _resolve(arg[3:], base))
            elif arg.startswith("of="):
                impact.add("writes", _resolve(arg[3:], base))
        return
    if name == "find":
        _find(invocation, base, impact)
        return
    if name in PATTERN_FIRST:
        _pattern_first(invocation, base, impact)
        return
    if name in READERS:
        for operand in _operands(args, {"-n", "-c", "--lines", "--bytes", "-k", "-t", "-d", "-f", "-o", "--output"}):
            impact.add("reads", _resolve(operand, base))
        if name == "sort":
            for index, arg in enumerate(args):
                if arg in ("-o", "--output") and index + 1 < len(args):
                    impact.add("writes", _resolve(args[index + 1], base))
        return
    if name == DYNAMIC:                                         # curl | sh, bash <(curl ...): a downloaded program
        run_as_downloaded(" ".join(args), impact)
    # Programs whose effects are not known (interpreters, build tools, scripts): their path-like operands are read
    # (and programs known only at run time: curl | sh, source <(...), a command word that is a variable; D67)
    if (PYTHONS.match(name) or name in INTERPRETERS or name in (TOO_DEEP, DYNAMIC)
            or invocation.argv[0].startswith(("./", "/", "~")) or (not invocation.literal and "$" in invocation.argv[0])):
        impact.opaque.append(name)
    for operand in args:
        if _pathlike(operand, base):
            impact.add("reads", _resolve(operand, base))


def shell_impact(command: str, cwd: Path) -> Impact:
    """Everything a bash command line touches; `cd` / `pushd` earlier in the line move the folder of what follows."""
    cwd = Path(os.path.realpath(cwd))
    impact = Impact(cwd=cwd)
    current = cwd
    stack: list[Path] = []
    for invocation in split_command(command or ""):
        if invocation.name in ("cd", "pushd") and not invocation.sudo:
            target = next((a for a in invocation.argv[1:] if not a.startswith("-")), "~")
            resolved = _resolve(target, current)
            if resolved is not None:
                if invocation.name == "pushd":
                    stack.append(current)
                current = resolved
                if not impact.reads or current not in impact.reads:
                    impact.add("reads", current)
            continue
        if invocation.name == "popd":
            current = stack.pop() if stack else current
            continue
        base = _resolve(invocation.chdir, current) if invocation.chdir else current
        invocation_impact(invocation, base or current, impact)
    substituted_installers(command, impact)                     # sh -c "$(curl ...)": downloads run as programs
    impact.reads = [p for p in impact.reads if p != cwd]
    return impact


# ---------------------------------------------------------------------------
# Python
# ---------------------------------------------------------------------------

WRITE_METHODS = {"write_text", "write_bytes", "mkdir", "touch", "symlink_to", "hardlink_to", "rename", "replace", "chmod"}
READ_METHODS = {"read_text", "read_bytes", "open", "iterdir", "glob", "rglob", "exists", "stat"}
# Everything that runs a program (subprocess, os.system/popen, asyncio subprocesses, os.exec*, os.spawn*, pty.spawn):
# the same set the destructive rules classify
PY_SHELL = SUBPROCESS_FUNCTIONS
PY_DELETE = {"os.remove", "os.unlink", "os.rmdir", "shutil.rmtree", "os.removedirs"}
PY_WRITE = {"os.makedirs", "os.mkdir", "os.rename", "os.replace", "shutil.move", "shutil.copy", "shutil.copy2",
            "shutil.copyfile", "shutil.copytree", "os.chmod", "os.chown", "shutil.make_archive"}


def python_impact(code: str, cwd: Path) -> Impact:
    """What a Python script touches, from its AST (literals only: dynamic paths are the sandbox's job)."""
    cwd = Path(os.path.realpath(cwd))
    impact = Impact(cwd=cwd)
    try:
        tree = ast.parse(code or "")
    except (SyntaxError, ValueError):
        impact.opaque.append("python")
        return impact
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
                if alias.name.split(".")[0] in NETWORK_MODULES:
                    impact.network = True
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in NETWORK_MODULES:
                impact.network = True
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    handled: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func, aliases)
        first = node.args[0] if node.args else None
        if name in PY_SHELL:
            if name in ARGV_POSITION:
                position = ARGV_POSITION[name]
                first = node.args[position] if len(node.args) > position else None
            text = _literal_text(first) if name not in VARIADIC_ARGV else None
            shell = name in SHELL_STRING_FUNCTIONS or any(
                k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value for k in node.keywords)
            if name in VARIADIC_ARGV:
                words = variadic_argv(name, node)
                inner = Impact(cwd=cwd) if words else Impact(cwd=cwd, opaque=["subprocess"])
                for invocation in unwrap(SimpleCommand(words, literal=True)) if words else []:
                    invocation_impact(invocation, cwd, inner)
                impact.merge(inner)
                handled.update(id(a) for a in node.args)
                continue
            if text is not None:
                inner = shell_impact(text if shell else " ".join(shlex_split(text)), cwd)
            elif isinstance(first, (ast.List, ast.Tuple)):
                words = [_literal_text(e) or "$X" for e in first.elts]
                inner = Impact(cwd=cwd)
                for invocation in unwrap(SimpleCommand(words, literal=True)) if words else []:   # ["bash", "-c", ...], ["sudo", ...]
                    invocation_impact(invocation, cwd, inner)
            else:
                inner = Impact(cwd=cwd, opaque=["subprocess"])
            impact.merge(inner)
            if first is not None:
                handled.add(id(first))
            continue
        target = _literal_text(first)
        if name in ("open", "io.open", "builtins.open", "codecs.open") and target is not None:
            mode = _literal_text(node.args[1]) if len(node.args) > 1 else next(
                (_literal_text(k.value) for k in node.keywords if k.arg == "mode"), "r")
            kind = "writes" if any(c in (mode or "r") for c in "wax+") else "reads"
            impact.add(kind, _resolve(target, cwd))
            handled.add(id(first))
        elif name in PY_DELETE and target is not None:
            impact.add("deletes", (_resolve_entry if name in ("os.remove", "os.unlink") else _resolve)(target, cwd))
            handled.add(id(first))
        elif name in PY_WRITE and target is not None:
            if name.startswith(("shutil.copy", "shutil.move", "os.rename", "os.replace")) and len(node.args) > 1:
                impact.add("deletes" if name in ("shutil.move", "os.rename", "os.replace") else "reads", _resolve(target, cwd))
                second = _literal_text(node.args[1])
                if second is not None:
                    impact.add("writes", _resolve(second, cwd))
                    handled.add(id(node.args[1]))
            else:
                impact.add("writes", _resolve(target, cwd))
            handled.add(id(first))
        elif isinstance(node.func, ast.Attribute) and node.func.attr in WRITE_METHODS | READ_METHODS | {"unlink", "rmdir"}:
            owner = _literal_text(node.func.value)
            if owner is not None:
                kind = "deletes" if node.func.attr in ("unlink", "rmdir") else \
                    "writes" if node.func.attr in WRITE_METHODS else "reads"
                if node.func.attr == "open" and node.args:
                    mode = _literal_text(node.args[0]) or "r"
                    kind = "writes" if any(c in mode for c in "wax+") else "reads"
                impact.add(kind, (_resolve_entry if node.func.attr == "unlink" else _resolve)(owner, cwd))
                handled.add(id(node.func.value))
                if isinstance(node.func.value, ast.Call) and node.func.value.args:
                    handled.add(id(node.func.value.args[0]))
    home = Path(os.path.realpath(Path.home()))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
            for url in URL_PATTERN.findall(text):
                host = urlparse(url).hostname
                if host:
                    impact.add_host(host)
            if id(node) in handled or len(text) < 3 or "\n" in text:
                continue
            if text.startswith("~/") or (text.startswith("/") and Path(text).is_relative_to(home)):
                impact.add("reads", _resolve(text, cwd))           # e.g. expanduser("~/.ssh/id_rsa")
    return impact
