"""The impact model: categories, command families, Impact and the zone of a call."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.security.guards.destructive_guard import (SHELLS)
from engine.core.service_views import SettingsView

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext


CATEGORY_FILE_WRITE = "file_write"
CATEGORY_FILE_READ = "file_read_outside"
CATEGORY_DELETE = "delete"
CATEGORY_NETWORK = "network"
CATEGORY_PACKAGE = "package_install"
CATEGORY_GIT_REMOTE = "git_remote"
CATEGORY_PROCESS = "process_control"
CATEGORY_NO_SANDBOX = "no_sandbox"          # the task sandbox cannot isolate the call here (bubblewrap missing)
CATEGORIES = (CATEGORY_FILE_WRITE, CATEGORY_FILE_READ, CATEGORY_DELETE, CATEGORY_NETWORK, CATEGORY_PACKAGE,
              CATEGORY_GIT_REMOTE, CATEGORY_PROCESS, CATEGORY_NO_SANDBOX)
POLICY_AUTO, POLICY_ASK, POLICY_DENY = "auto", "ask", "deny"
DEFAULT_POLICIES = {category: POLICY_ASK for category in CATEGORIES}
IMPACT_TOOLS = {"run_shell", "shell_session", "run_python"}
ANY_HOST = "*"
MAX_ITEMS = 50

# Folders readable without asking (system, read-only inside the sandbox)
SYSTEM_READ_ROOTS = tuple(Path(p) for p in ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc", "/opt",
                                            "/proc", "/sys", "/dev", "/snap", "/nix", "/var/lib", "/var/cache",
                                            "/System", "/Library", "/Applications", "/private/etc"))
TEMP_ROOTS = tuple(Path(p) for p in ("/tmp", "/var/tmp", "/dev/null", "/dev/stdout", "/dev/stderr", "/dev/fd", "/dev/shm"))

NO_TOUCH = {"echo", "printf", "basename", "dirname", "true", "false", "test", "[", "[[", "expr", "seq", "date", "sleep",
            "which", "type", "whoami", "id", "uname", "export", "set", "unset", "alias", "read", "pwd", "hostname",
            "nproc", "free", "uptime", "clear", "history", "jobs", "wait", "shift", "return", "exit", "local",
            "declare", "let", "cd", "pushd", "popd", "trap", "umask", "ulimit", "hash", "getconf", "tput", "stty",
            "yes", "printenv", "locale", "time", "ps", "top", "htop", "df", "lsblk", "lscpu", "nvidia-smi"}
READERS = {"cat", "less", "more", "head", "tail", "wc", "file", "stat", "du", "ls", "tree", "bat", "batcat", "nl", "od",
           "xxd", "hexdump", "strings", "md5sum", "sha1sum", "sha256sum", "sha512sum", "b2sum", "cksum", "diff", "cmp",
           "sort", "uniq", "cut", "paste", "jq", "yq", "source", ".", "readlink", "realpath", "column", "tac", "rev",
           "fold", "fmt", "pr", "iconv", "base64", "comm", "join", "split", "csplit", "look", "exiftool", "identify",
           "pdftotext", "pdfinfo", "lsof", "ldd", "nm", "objdump", "readelf", "getfacl", "lsattr", "namei"}
PATTERN_FIRST = {"grep", "egrep", "fgrep", "rg", "ag", "ack", "awk", "gawk", "mawk", "sed", "perl"}
WRITERS = {"touch", "mkdir", "mkfifo", "mknod"}
DELETERS = {"rm", "rmdir", "unlink", "shred", "srm"}
COPIERS = {"cp", "mv", "install", "ln", "rsync"}
OWNERS = {"chmod", "chown", "chgrp", "setfacl", "chattr"}
INTERPRETERS = {"node", "deno", "bun", "ruby", "perl", "php", "java", "lua", "Rscript", "julia", "make", "cmake", "ninja",
                "pytest", "tox", "nox", "go", "cargo", "npm", "yarn", "pnpm", "npx", "mvn", "gradle", "gradlew", "dotnet",
                "ctest", "meson", "bazel", "jest", "vitest", "mocha", *SHELLS}
NETWORK_CLIENTS = {"curl", "wget", "http", "https", "xh", "aria2c", "ssh", "scp", "sftp", "nc", "ncat", "netcat",
                   "telnet", "ftp", "ping", "ping6", "dig", "nslookup", "host", "traceroute", "tracepath", "mtr",
                   "whois", "socat", "lftp", "gh", "glab"}
URL_PATTERN = re.compile(r"\b(?:https?|ftp|ftps|wss?|git|ssh|sftp|s3|gs)://[^\s'\"<>]+", re.IGNORECASE)
SCP_TARGET = re.compile(r"^(?:[\w.\-]+@)?([\w\-]+(?:\.[\w\-]+)+|[\w\-]+):(?!//)")
GIT_REMOTE_SUBCOMMANDS = {"push", "fetch", "pull", "clone", "ls-remote"}
GIT_WRITE_SUBCOMMANDS = {"commit", "checkout", "reset", "merge", "rebase", "add", "rm", "mv", "stash", "switch", "restore",
                         "cherry-pick", "revert", "apply", "am", "tag", "branch", "init", "clean", "pull", "worktree",
                         "submodule", "notes", "gc", "prune", "config", "clone"}
NETWORK_MODULES = {"requests", "urllib", "urllib3", "httpx", "aiohttp", "socket", "http", "ftplib", "smtplib", "imaplib",
                   "poplib", "paramiko", "websocket", "websockets", "boto3", "botocore", "pycurl", "grpc", "telnetlib",
                   "xmlrpc", "openai", "anthropic", "yfinance", "selenium", "playwright", "scrapy", "tweepy",
                   "googleapiclient", "huggingface_hub", "wget", "pytube", "yt_dlp"}
PROCESS_TOOLS = {"kill", "pkill", "killall", "killall5", "skill", "xkill", "renice"}
SERVICE_VERBS = {"start", "stop", "restart", "reload", "kill", "enable", "disable", "mask", "unmask", "try-restart",
                 "reload-or-restart", "isolate"}
CONTAINER_VERBS = {"stop", "kill", "rm", "restart", "pause", "unpause", "start"}
PACKAGE_HOSTS = {"pip": "pypi.org", "uv": "pypi.org", "poetry": "pypi.org", "pdm": "pypi.org", "pipenv": "pypi.org",
                 "pipx": "pypi.org", "conda": "conda.anaconda.org", "npm": "registry.npmjs.org", "yarn": "registry.npmjs.org",
                 "pnpm": "registry.npmjs.org", "bun": "registry.npmjs.org", "npx": "registry.npmjs.org",
                 "cargo": "crates.io", "go": "proxy.golang.org", "gem": "rubygems.org", "bundle": "rubygems.org",
                 "composer": "packagist.org", "dotnet": "api.nuget.org", "brew": "formulae.brew.sh",
                 "apt": "system repositories", "dnf": "system repositories", "yum": "system repositories",
                 "zypper": "system repositories", "pacman": "system repositories", "snap": "snapcraft.io",
                 "flatpak": "flathub.org", "apk": "system repositories"}
SYSTEM_MANAGERS = {"apt", "apt-get", "aptitude", "dnf", "yum", "zypper", "pacman", "yay", "paru", "brew", "snap", "flatpak",
                   "apk", "port", "emerge", "nix-env"}


# ---------------------------------------------------------------------------
# The impact
# ---------------------------------------------------------------------------

@dataclass
class Impact:
    cwd: Path
    reads: list[Path] = field(default_factory=list)
    writes: list[Path] = field(default_factory=list)
    deletes: list[Path] = field(default_factory=list)
    hosts: list[str] = field(default_factory=list)
    packages: list[str] = field(default_factory=list)           # "manager:name"
    git_remote: list[str] = field(default_factory=list)         # "push origin (github.com)"
    processes: list[str] = field(default_factory=list)
    network: bool = False
    network_reason: str = ""
    system_install: bool = False                                # apt/brew/... or --user/-g: needs the host
    sudo: bool = False
    opaque: list[str] = field(default_factory=list)             # programs whose effects are not known statically
    # judged as writes by the folder rules only (no impact category): git_push / forge_pr change what the repository
    # publishes, so a project whose writes are denied (read-only) never pushes nor touches its pull requests
    rule_writes: list[Path] = field(default_factory=list)

    def add(self, kind: str, path: Path | None) -> None:
        if path is None:
            return
        bucket = getattr(self, kind)
        if path not in bucket and len(bucket) < MAX_ITEMS:
            bucket.append(path)

    def add_host(self, host: str) -> None:
        host = (host or "").strip().lower().strip("[]")
        if host and host not in self.hosts and len(self.hosts) < MAX_ITEMS:
            self.hosts.append(host)
        if host:
            self.network = True

    def merge(self, other: "Impact") -> None:
        for kind in ("reads", "writes", "deletes", "rule_writes"):
            for path in getattr(other, kind):
                self.add(kind, path)
        for host in other.hosts:
            self.add_host(host)
        for kind in ("packages", "git_remote", "processes", "opaque"):
            bucket = getattr(self, kind)
            bucket.extend(item for item in getattr(other, kind) if item not in bucket)
        self.network = self.network or other.network
        self.system_install = self.system_install or other.system_install
        self.sudo = self.sudo or other.sudo
        self.network_reason = self.network_reason or other.network_reason

    # -------------------------------------------------------------- judgement
    def outside(self, zone: "Zone") -> dict[str, list[Path]]:
        return {"reads": [p for p in self.reads if not zone.readable(p)],
                "writes": [p for p in self.writes if not zone.writable(p)],
                "deletes": [p for p in self.deletes if not zone.writable(p)]}

    def categories(self, zone: "Zone") -> dict[str, list[str]]:
        """Category -> its targets (hosts, packages, folders...). Empty dict = contained."""
        out = self.outside(zone)
        found: dict[str, list[str]] = {}
        if out["writes"]:
            found[CATEGORY_FILE_WRITE] = [str(p) for p in out["writes"]]
        if out["reads"]:
            found[CATEGORY_FILE_READ] = [str(p) for p in out["reads"]]
        if out["deletes"]:
            found[CATEGORY_DELETE] = [str(p) for p in out["deletes"]]
        if self.network:
            found[CATEGORY_NETWORK] = list(self.hosts) or [ANY_HOST]
        if self.packages:
            found[CATEGORY_PACKAGE] = list(self.packages)
        if self.git_remote:
            found[CATEGORY_GIT_REMOTE] = list(self.git_remote)
        if self.processes:
            found[CATEGORY_PROCESS] = list(self.processes)
        return found

    def rule_pairs(self) -> list[tuple[str, Path]]:
        """(scope, path) pairs for the folder permission rules: every path the call touches."""
        pairs: list[tuple[str, Path]] = [("shell", self.cwd)]
        pairs += [("file_read", p) for p in self.reads]
        pairs += [("file_write", p) for p in [*self.writes, *self.deletes, *self.rule_writes]]
        return pairs

    def summary(self, zone: "Zone") -> dict[str, Any]:
        """What the permission dialog shows (and what the grants are made of)."""
        out = self.outside(zone)
        inside_writes = [p for p in [*self.writes, *self.deletes] if zone.writable(p)]
        return {
            "categories": sorted(self.categories(zone)),
            "cwd": str(self.cwd),
            "reads_outside": [str(p) for p in out["reads"]][:20],
            "writes_outside": [str(p) for p in out["writes"]][:20],
            "deletes_outside": [str(p) for p in out["deletes"]][:20],
            "writes_inside": len(inside_writes),
            "hosts": list(self.hosts)[:20], "packages": list(self.packages)[:20],
            "git_remote": list(self.git_remote)[:10], "processes": list(self.processes)[:10],
            "network": self.network, "network_reason": self.network_reason[:300],
            "opaque": list(self.opaque)[:10],
        }

    def needs_host(self) -> bool:
        """Runs outside the isolation (approved): credentials of git remotes, system packages, host processes, sudo."""
        return bool(self.git_remote or self.system_install or self.processes or self.sudo)


@dataclass
class Zone:
    """Folders where the agent may work freely, and folders readable without asking."""
    writable_roots: list[Path]
    readable_roots: list[Path]

    @staticmethod
    def _under(path: Path, roots) -> bool:
        return any(path == root or path.is_relative_to(root) for root in roots)

    def writable(self, path: Path) -> bool:
        if self._under(path, self.writable_roots):
            return True
        home = Path(os.path.realpath(Path.home()))
        return self._under(path, TEMP_ROOTS) and not self._under(path, [home])   # a HOME inside /tmp is still HOME

    def readable(self, path: Path) -> bool:
        return self.writable(path) or self._under(path, self.readable_roots) or self._under(path, SYSTEM_READ_ROOTS) \
            or (not self._under(path, [Path(os.path.realpath(Path.home()))]) and not _is_private_mount(path))


def _is_private_mount(path: Path) -> bool:
    return any(path == root or path.is_relative_to(root) for root in (Path("/media"), Path("/mnt"), Path("/run/media"),
                                                                       Path("/root"), Path("/home"), Path("/Users")))


def zone_for(context: "ToolContext") -> Zone:
    from engine.coding.workspace.scratch import scratch_dir
    from engine.sandbox.core import cache_paths, home_toolchains

    real = lambda p: Path(os.path.realpath(p))                     # noqa: E731
    writable = [real(context.workspace), real(scratch_dir(context))]
    if context.project_root:
        writable.append(real(context.project_root))
    writable += [real(root) for root in getattr(context, "extra_roots", None) or ()]   # /add-dir folders: as the project
    services: SettingsView = context.services
    agent = services.settings.agent
    readable = home_toolchains(getattr(agent, "python_executable", None), list(getattr(agent, "sandbox_toolchains", None) or []))
    readable += cache_paths(list(getattr(agent, "sandbox_cache_allowlist", None) or []))
    return Zone(writable, readable)
