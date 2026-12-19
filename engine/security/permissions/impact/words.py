"""What each family of shell commands touches (git, packages, processes, network, copies...)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from engine.security.guards.destructive_guard import (PYTHONS, Invocation)
from engine.security.permissions.impact.downloads import downloaded_programs

if TYPE_CHECKING:
    pass

from engine.security.permissions.impact.model import (
    CONTAINER_VERBS,
    GIT_REMOTE_SUBCOMMANDS,
    GIT_WRITE_SUBCOMMANDS,
    PACKAGE_HOSTS,
    PROCESS_TOOLS,
    SCP_TARGET,
    SERVICE_VERBS,
    SYSTEM_MANAGERS,
    URL_PATTERN,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.security.permissions.impact.model import Impact


# ---------------------------------------------------------------------------
# Shell
# ---------------------------------------------------------------------------

def _resolve(raw: str, base: Path) -> Path | None:
    """Real path of a word (None for words that are not paths: options, URLs, variables, empty)."""
    text = (raw or "").strip()
    if not text or text in ("-", "--") or URL_PATTERN.match(text) or text.startswith("-"):
        return None
    text = text.replace("${HOME}", "~").replace("$HOME", "~")
    if "$" in text and not text.startswith("$(...)"):
        head = text.split("$", 1)[0]
        if not head or "/" not in head:
            return None
        text = head.rsplit("/", 1)[0] or "/"
    if text.startswith("$(...)"):
        return None
    if any(ch in text for ch in "*?["):                            # glob: the folder before the first pattern
        parts = Path(text).parts
        kept = []
        for part in parts:
            if any(ch in part for ch in "*?["):
                break
            kept.append(part)
        text = os.path.join(*kept) if kept else "."
    text = os.path.expanduser(text)
    path = Path(text) if os.path.isabs(text) else base / text
    return Path(os.path.realpath(path))


def _resolve_entry(raw: str, base: Path) -> Path | None:
    """The path an unlink removes: a symbolic link itself (its folder resolved, its name kept), never its target.
    `rm ~/link` / `unlink` / os.remove delete only the link (T14b, owner 2026-11-12); a trailing slash, a glob or a
    variable (`rm -r ~/link/`) reach through it, so those keep the target (_resolve)."""
    text = os.path.expanduser((raw or "").strip().replace("${HOME}", "~").replace("$HOME", "~"))
    if not text or text.endswith("/") or text.startswith("-") or any(ch in text for ch in "*?[$"):
        return _resolve(raw, base)
    path = Path(text) if os.path.isabs(text) else base / text
    if path.name in ("", ".", "..") or not os.path.islink(path):
        return _resolve(raw, base)
    return Path(os.path.realpath(path.parent)) / path.name


def _pathlike(word: str, base: Path) -> bool:
    if not word or word.startswith("-") or URL_PATTERN.match(word) or "=" in word.split("/")[0]:
        return False
    if word.startswith(("/", "~", "./", "../", "$HOME", "${HOME}")) or "/" in word:
        return True
    try:
        return (base / word).exists()
    except OSError:
        return False


def _operands(args: list[str], with_value: set[str] = frozenset()) -> list[str]:
    result, skip, done = [], False, False
    for arg in args:
        if skip:
            skip = False
            continue
        if done:
            result.append(arg)
            continue
        if arg == "--":
            done = True
            continue
        if arg.startswith("-") and arg != "-":
            if arg in with_value:
                skip = True
            continue
        result.append(arg)
    return result


def _hosts_in(words: list[str], impact: Impact) -> None:
    for word in words:
        for url in URL_PATTERN.findall(word):
            host = urlparse(url).hostname
            if host:
                impact.add_host(host)


def _git_remote_host(repo: Path, remote: str) -> str:
    """Host of a git remote name (local config read, fast); "" when unknown."""
    if not remote or URL_PATTERN.match(remote):
        host = urlparse(remote).hostname if remote else ""
        return host or ""
    match = SCP_TARGET.match(remote)
    if match:
        return match.group(1)
    from engine.sandbox.git_safety import git_argv     # no repository-set hook or fsmonitor runs (review 2026-10-29)

    try:
        url = subprocess.run(git_argv(repo, "config", "--get", f"remote.{remote}.url"), capture_output=True,
                             text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    if not url:
        return ""
    if URL_PATTERN.match(url):
        return urlparse(url).hostname or ""
    match = SCP_TARGET.match(url)
    return match.group(1) if match else ""


def _git(invocation: Invocation, base: Path, impact: Impact) -> None:
    argv = invocation.argv[1:]
    repo = base
    while argv and argv[0].startswith("-"):
        option = argv.pop(0)
        if option == "-C" and argv:
            repo = _resolve(argv.pop(0), repo) or repo
        elif option in ("-c", "--git-dir", "--work-tree", "--namespace", "--exec-path") and argv:
            value = argv.pop(0)
            if option == "--work-tree":
                repo = _resolve(value, base) or repo
        elif option.startswith("--work-tree="):
            repo = _resolve(option.split("=", 1)[1], base) or repo
    if not argv:
        return
    sub, args = argv[0], argv[1:]
    operands = _operands(args, {"-o", "--origin", "-b", "--branch", "--depth", "--upload-pack", "--receive-pack",
                                "--reference", "--separate-git-dir", "-j", "--jobs", "--filter", "--config", "-c"})
    remote_op = sub in GIT_REMOTE_SUBCOMMANDS or (sub == "remote" and args[:1] in (["update"], ["prune"], ["show"])) \
        or (sub == "submodule" and args[:1] in (["update"], ["sync"], ["foreach"])) \
        or (sub == "lfs" and args[:1] in (["fetch"], ["pull"], ["push"], ["clone"]))
    if sub == "clone":
        url = operands[0] if operands else ""
        host = _git_remote_host(repo, url)
        impact.git_remote.append(f"clone {url}" + (f" ({host})" if host else ""))
        if host:
            impact.add_host(host)
        else:
            impact.network = True
        destination = operands[1] if len(operands) > 1 else (Path(urlparse(url).path or url).name.removesuffix(".git") or None)
        impact.add("writes", _resolve(destination, repo) if destination else repo)
        return
    if remote_op:
        remote = operands[0] if operands and sub in ("push", "fetch", "pull", "ls-remote") else "origin"
        host = _git_remote_host(repo, remote)
        impact.git_remote.append(f"{sub} {remote}" + (f" ({host})" if host else ""))
        if host:
            impact.add_host(host)
        else:
            impact.network = True
        if sub == "push" or (sub == "lfs" and args[:1] == ["push"]):
            impact.add("rule_writes", repo)                     # a read-only project never pushes (model.py)
    if sub in GIT_WRITE_SUBCOMMANDS or sub == "pull":
        impact.add("writes", repo)
    else:
        impact.add("reads", repo)


def _package_install(invocation: Invocation, base: Path, impact: Impact) -> bool:
    """Package installs; True when the invocation was one."""
    argv = list(invocation.argv)
    name = os.path.basename(argv[0])
    args = argv[1:]
    if PYTHONS.match(name) and args[:2] == ["-m", "pip"]:
        name, args = "pip", args[2:]
    if name == "uv" and args[:1] == ["pip"]:
        name, args = "pip", args[1:]
    manager = name
    verbs: dict[str, set[str]] = {
        "pip": {"install", "download", "wheel"}, "pip3": {"install", "download", "wheel"}, "pipx": {"install", "run", "inject"},
        "uv": {"add", "sync", "tool", "run"}, "poetry": {"add", "install", "update", "lock"}, "pdm": {"add", "install", "sync", "update"},
        "pipenv": {"install", "sync", "update"}, "conda": {"install", "create", "update"}, "mamba": {"install", "create", "update"},
        "micromamba": {"install", "create", "update"}, "npm": {"install", "i", "ci", "add", "update", "upgrade", "exec"},
        "yarn": {"add", "install", "upgrade", "dlx"}, "pnpm": {"add", "install", "i", "update", "dlx"},
        "bun": {"add", "install", "i", "update", "x"}, "cargo": {"install", "add", "fetch", "update"},
        "go": {"get", "install", "mod"}, "gem": {"install", "update"}, "bundle": {"install", "update", "add"},
        "composer": {"install", "require", "update"}, "apt": {"install", "upgrade", "full-upgrade"},
        "apt-get": {"install", "upgrade", "dist-upgrade"}, "aptitude": {"install"}, "dnf": {"install", "upgrade"},
        "yum": {"install", "update"}, "zypper": {"install", "in", "update"}, "brew": {"install", "upgrade", "reinstall"},
        "snap": {"install"}, "flatpak": {"install"}, "apk": {"add"}, "dotnet": {"add", "restore", "tool"}, "port": {"install"},
    }
    operands = _operands(args, {"-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-i", "--index-url",
                                "--extra-index-url", "-f", "--find-links", "-t", "--target", "--prefix", "-n", "--name",
                                "-p", "--channel", "--registry", "--python"})
    packages: list[str] | None = None
    if name == "npx" or (name in ("bunx", "pnpx")):
        packages = operands[:1]
    elif name in ("pacman", "yay", "paru"):
        if any(a.startswith("-S") for a in args):
            packages = operands or ["(update)"]
    elif name == "yarn" and not operands:
        packages = ["(project dependencies)"]
    elif name in verbs and operands and operands[0] in verbs[name]:
        if name == "go" and operands[0] == "mod" and operands[1:2] != ["download"]:
            return False
        if name == "dotnet" and operands[0] == "add" and "package" not in operands:
            return False
        packages = operands[1:] or ["(project dependencies)"]
        if name == "dotnet" and "package" in operands:
            packages = operands[operands.index("package") + 1:] or ["?"]
    if packages is None:
        return False
    for index, arg in enumerate(args):                       # requirement files are read
        if arg in ("-r", "--requirement", "-c", "--constraint") and index + 1 < len(args):
            impact.add("reads", _resolve(args[index + 1], base))
        if arg in ("-i", "--index-url", "--extra-index-url", "--registry") and index + 1 < len(args):
            _hosts_in([args[index + 1]], impact)
    manager = "pip" if manager.startswith("pip") and manager != "pipx" else manager
    impact.packages.extend(f"{manager}:{p}" for p in packages if f"{manager}:{p}" not in impact.packages)
    host = PACKAGE_HOSTS.get(manager.replace("-get", "").replace("micromamba", "conda").replace("mamba", "conda"), "")
    if host:
        impact.add_host(host)
    impact.network = True
    if name in SYSTEM_MANAGERS or invocation.sudo or "--user" in args or "-g" in args or "--global" in args \
            or (name in ("pipx", "cargo", "go", "gem") and operands[:1] == ["install"]):
        impact.system_install = True
    return True


def _process_control(invocation: Invocation, impact: Impact) -> bool:
    name, args = invocation.name, invocation.argv[1:]
    operands = _operands(args, {"-s", "-n", "--signal", "-u", "-g", "-t", "-P"})
    if name in PROCESS_TOOLS:
        if name == "kill" and any(a in ("-l", "-L", "--list") for a in args):
            return False
        impact.processes.append(f"{name} {' '.join(operands)[:80]}".strip())
        return True
    if name == "fuser" and any("k" in a.lstrip("-") for a in args if a.startswith("-")):
        impact.processes.append(f"fuser -k {' '.join(operands)[:80]}")
        return True
    if name in ("systemctl", "service", "launchctl", "rc-service", "sv"):
        verb = next((o for o in operands if o in SERVICE_VERBS or o in ("load", "unload", "bootout", "kickstart")), None)
        if verb:
            impact.processes.append(f"{name} {' '.join(operands)[:80]}")
            return True
        return False
    if name in ("docker", "podman", "nerdctl") and operands[:1] and operands[0] in CONTAINER_VERBS:
        impact.processes.append(f"{name} {' '.join(operands)[:80]}")
        return True
    if name == "tmux" and operands[:1] and operands[0].startswith("kill"):
        impact.processes.append(f"tmux {' '.join(operands)[:80]}")
        return True
    return False


def _network_client(invocation: Invocation, base: Path, impact: Impact) -> None:
    name, args = invocation.name, invocation.argv[1:]
    _hosts_in(args, impact)
    impact.network = True
    downloaded_programs(name, args, impact)                     # a program file fetched by hand is an install
    if name == "curl":
        for index, arg in enumerate(args):
            if arg in ("-o", "--output") and index + 1 < len(args):
                impact.add("writes", _resolve(args[index + 1], base))
            elif arg.startswith(("--output=", "--output-dir=")):
                impact.add("writes", _resolve(arg.split("=", 1)[1], base))
            elif arg.startswith(("--upload-file=", "--config=")):
                impact.add("reads", _resolve(arg.split("=", 1)[1], base))
            elif arg == "--output-dir" and index + 1 < len(args):
                impact.add("writes", _resolve(args[index + 1], base))
            elif arg in ("-O", "--remote-name", "-J", "--remote-name-all"):
                impact.add("writes", base)
            elif arg in ("-T", "--upload-file", "-K", "--config", "--cacert", "--cert", "--key") and index + 1 < len(args):
                impact.add("reads", _resolve(args[index + 1], base))
            elif arg in ("-d", "--data", "--data-binary", "-F", "--form") and index + 1 < len(args):
                value = args[index + 1]
                if "@" in value:
                    impact.add("reads", _resolve(value.split("@", 1)[1].split(";")[0], base))
        return
    if name in ("wget", "aria2c"):
        target = None
        for index, arg in enumerate(args):
            if arg in ("-O", "--output-document", "-o") and index + 1 < len(args):
                target = _resolve(args[index + 1], base)
            elif arg in ("-P", "--directory-prefix", "-d", "--dir") and index + 1 < len(args):
                target = _resolve(args[index + 1], base)
            elif arg.startswith(("--output-document=", "--directory-prefix=")):
                target = _resolve(arg.split("=", 1)[1], base)
        impact.add("writes", target or base)
        return
    if name in ("scp", "rsync", "sftp"):
        operands = _operands(args, {"-P", "-i", "-o", "-F", "-e", "--rsh", "-p", "-l", "-c"})
        for index, operand in enumerate(operands):
            match = SCP_TARGET.match(operand)
            if match:
                impact.add_host(match.group(1))
            elif operand:
                kind = "writes" if index == len(operands) - 1 and len(operands) > 1 else "reads"
                impact.add(kind, _resolve(operand, base))
        return
    operands = _operands(args, {"-p", "-i", "-o", "-F", "-l", "-c", "-w", "-W", "-t", "-q", "-b", "-e", "-L", "-R", "-D",
                                "-J", "-s", "-m", "-I"})
    if name in ("ssh", "nc", "ncat", "netcat", "telnet", "ping", "ping6", "dig", "nslookup", "host", "traceroute",
                "tracepath", "mtr", "whois", "ftp", "lftp") and operands:
        target = operands[0].lstrip("@")
        impact.add_host(target.split("@")[-1].split(":")[0])
    if name in ("gh", "glab"):
        impact.add_host("github.com" if name == "gh" else "gitlab.com")
    if name in ("http", "https", "xh") and operands:
        word = next((o for o in operands if "." in o or ":" in o), "")
        if word and not URL_PATTERN.match(word):
            impact.add_host(urlparse("http://" + word).hostname or "")


# Options taking a separate value, per program (rsync's -t -o -g -S are flags: times, owner, group, sparse)
_COPY_VALUE = {"cp": {"-t", "--target-directory", "-S", "--suffix"},
               "mv": {"-t", "--target-directory", "-S", "--suffix"},
               "ln": {"-t", "--target-directory", "-S", "--suffix"},
               "install": {"-t", "--target-directory", "-S", "--suffix", "-m", "--mode", "-o", "--owner", "-g", "--group"},
               "rsync": {"-e", "--rsh", "--exclude", "--include", "--backup-dir", "--chmod", "-f", "--filter", "-T",
                         "--temp-dir", "-B", "--block-size", "-M", "--remote-option", "--suffix", "--exclude-from",
                         "--include-from", "--files-from", "--compare-dest", "--copy-dest", "--link-dest", "--chown",
                         "--rsync-path", "--log-file", "--partial-dir", "--max-size", "--min-size", "--timeout",
                         "--port", "--bwlimit"}}


def _copy_like(invocation: Invocation, base: Path, impact: Impact) -> None:
    name, args = invocation.name, invocation.argv[1:]
    target_dir = None
    for index, arg in enumerate(args):
        if name == "rsync":
            break                                               # rsync has no target-directory option
        if arg in ("-t", "--target-directory") and index + 1 < len(args):
            target_dir = args[index + 1]
        elif arg.startswith("--target-directory="):
            target_dir = arg.split("=", 1)[1]
    operands = _operands(args, _COPY_VALUE.get(name, set()))
    if name == "rsync" and any(SCP_TARGET.match(o) for o in operands):
        _network_client(invocation, base, impact)
        return
    if target_dir is not None:
        sources, destination = operands, target_dir
    elif len(operands) >= 2:
        sources, destination = operands[:-1], operands[-1]
    elif name == "ln" and operands:
        sources, destination = operands, "."
    else:
        sources, destination = operands, None
    for source in sources:
        impact.add("deletes" if name == "mv" else "reads", _resolve(source, base))
    if destination is not None:
        impact.add("writes", _resolve(destination, base))
    if name == "rsync" and "--delete" in " ".join(args):
        impact.add("deletes", _resolve(destination, base) if destination else None)


def _archive(invocation: Invocation, base: Path, impact: Impact) -> None:
    name, args = invocation.name, invocation.argv[1:]
    if name == "tar":
        flags = "".join(a.lstrip("-") for a in args[:1] if not a.startswith("--")) + "".join(
            a.lstrip("-") for a in args[1:] if a.startswith("-") and not a.startswith("--"))
        archive, directory = None, None
        for index, arg in enumerate(args):
            if (arg in ("-f", "--file") or (arg.startswith("-") and not arg.startswith("--") and arg.endswith("f"))
                    or (index == 0 and not arg.startswith("-") and arg.endswith("f"))) and index + 1 < len(args):
                archive = args[index + 1]
            elif arg.startswith("--file="):
                archive = arg.split("=", 1)[1]
            elif arg in ("-C", "--directory") and index + 1 < len(args):
                directory = args[index + 1]
        creating = any(c in flags for c in "cru") or "--create" in args
        if archive:
            impact.add("writes" if creating else "reads", _resolve(archive, base))
        if "x" in flags or "--extract" in args or "--get" in args:
            impact.add("writes", _resolve(directory, base) if directory else base)
        if creating:
            for operand in _operands(args[1:], {"-f", "--file", "-C", "--directory", "-T", "-X", "--exclude"}):
                if operand != archive:
                    impact.add("reads", _resolve(operand, base))
        return
    if name in ("unzip", "7z", "unrar"):
        operands = _operands(args, {"-d", "-x", "-P", "-o"})
        directory = next((args[i + 1] for i, a in enumerate(args) if a == "-d" and i + 1 < len(args)), None)
        directory = directory or next((a[2:] for a in args if a.startswith("-o") and len(a) > 2), None)
        if operands:
            impact.add("reads", _resolve(operands[1] if name == "7z" and len(operands) > 1 else operands[0], base))
        impact.add("writes", _resolve(directory, base) if directory else base)
        return
    if name in ("zip", "gzip", "gunzip", "bzip2", "xz", "zstd"):
        operands = _operands(args, {"-x", "-i", "-P", "-b", "-n", "-o"})
        if name == "zip" and operands:
            impact.add("writes", _resolve(operands[0], base))
            for operand in operands[1:]:
                impact.add("reads", _resolve(operand, base))
        else:
            for operand in operands:
                impact.add("writes", _resolve(operand, base))


def _edit_in_place(invocation: Invocation, base: Path, impact: Impact) -> None:
    """sed -i / perl -i: the files after the script are rewritten; without -i they are only read."""
    name, args = invocation.name, invocation.argv[1:]
    in_place = any(a == "-i" or a.startswith("-i") or a.startswith("--in-place") or
                   (a.startswith("-") and "i" in a[1:] and not a.startswith("--")) for a in args)   # -i, -Ei, -pi
    script_given = any(a in ("-e", "--expression", "-f", "--file", "-E") and name == "sed" or a in ("-e", "-E") and name == "perl"
                       for a in args) or any(name == "perl" and a.startswith("-") and "e" in a[1:] for a in args)
    operands = _operands(args, {"-e", "--expression", "-f", "--file", "-l", "--line-length", "-E", "-M", "-I"})
    files = operands if script_given else operands[1:]
    for file in files:
        impact.add("writes" if in_place else "reads", _resolve(file, base))


def _pattern_first(invocation: Invocation, base: Path, impact: Impact) -> None:
    name, args = invocation.name, invocation.argv[1:]
    if name in ("sed", "perl"):
        _edit_in_place(invocation, base, impact)
        return
    pattern_given = any(a in ("-e", "--regexp", "-f", "--file") for a in args)
    operands = _operands(args, {"-e", "--regexp", "-f", "--file", "-m", "--max-count", "-A", "-B", "-C", "--include",
                                "--exclude", "--exclude-dir", "-g", "--glob", "-t", "--type", "-T", "--type-not", "-F",
                                "-v", "--assign", "--context", "--after-context", "--before-context"} if name != "awk"
                         else {"-F", "-v", "-f", "--assign", "--field-separator"})
    files = operands if pattern_given else operands[1:]
    if not files and name in ("rg", "ag", "ack") or (not files and any(a in ("-r", "-R", "--recursive") for a in args)):
        impact.add("reads", base)
    for file in files:
        impact.add("reads", _resolve(file, base))


def _find(invocation: Invocation, base: Path, impact: Impact) -> None:
    args = invocation.argv[1:]
    starts = []
    for arg in args:
        if arg.startswith("-") or arg in ("(", "!", ")"):
            break
        starts.append(arg)
    deleting = "-delete" in args or any(a in ("-exec", "-execdir", "-ok", "-okdir") and i + 1 < len(args)
                                        and os.path.basename(args[i + 1]) in ("rm", "shred", "unlink")
                                        for i, a in enumerate(args))
    for start in starts or ["."]:
        impact.add("deletes" if deleting else "reads", _resolve(start, base))
