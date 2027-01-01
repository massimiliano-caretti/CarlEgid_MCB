"""
Running git in a repository without executing that repository's own configuration.

A repository's .git/config (or a file it includes, or config.worktree) can name programs that git starts by itself:
core.fsmonitor (run by `git status`, `git diff`, `git ls-files`...), filter.<driver>.clean/smudge/process,
diff.external, diff.<driver>.command/textconv, hooks (core.hooksPath), core.sshCommand, credential helpers, gpg
programs... A downloaded repository would run arbitrary commands as soon as CarlEgid looks at it with git.

git_argv(repo, *args) builds the whole command line:
- `-c` overrides for every call: no fsmonitor hook, no hooks, no ext:: transport;
- for every command-running key that the REPOSITORY itself sets (local/worktree scope, includes followed) a harmless
  value: empty, or `cat` for textconv. The user's own global/system configuration is trusted and kept (git-lfs
  filters, credential helpers);
- `--no-ext-diff --no-textconv` after diff/log/show: an empty diff.external or diff.<driver>.command is not "off"
  for git (it tries to run ""), so external diff programs are turned off by these flags instead.

identity_args(repo) is the identity of a commit CarlEgid makes on its own branch (a `carlegid batch` item, a forge
request): the person's whenever git has one, `-c user.name=CarlEgid -c user.email=carlegid@localhost` only when git
cannot tell who commits there (no user.name / user.email in any config, no GIT_AUTHOR_* / GIT_COMMITTER_*).

safe_git_env(repo) carries the same overrides as GIT_CONFIG_COUNT/KEY/VALUE variables, for programs that run git
themselves (gh, glab). Never raises: when git is missing only the fixed overrides are returned.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
from pathlib import Path

LIST_TIMEOUT_S = 10
TRUSTED_SCOPES = {"system", "global", "command"}
FIXED_OVERRIDES: tuple[tuple[str, str], ...] = (
    ("core.fsmonitor", "false"),
    ("core.hooksPath", os.devnull),                # "/dev/null" on POSIX, "nul" on Windows
    ("protocol.ext.allow", "never"),
)
# Keys whose value is a command (or a program) that git may run.
EXECUTABLE_KEY = re.compile(
    r"^(?:core\.(?:fsmonitor|hookspath|sshcommand|gitproxy|askpass|editor|pager|alternaterefscommand)"
    r"|sequence\.editor|pager\..+|diff\..+\.textconv"
    r"|filter\..+\.(?:clean|smudge|process)|merge\..+\.driver|credential\.(?:.+\.)?helper"
    r"|gpg\.(?:.+\.)?program|gpg\.ssh\.defaultkeycommand|remote\..+\.(?:uploadpack|receivepack)"
    r"|uploadpack\.packobjectshook|trailer\..+\.(?:command|cmd)|submodule\..+\.update"
    r"|(?:diff|merge)tool\..+\.cmd)$", re.IGNORECASE)
FIXED_KEYS = {key.lower() for key, _ in FIXED_OVERRIDES}
DIFF_SUBCOMMANDS = {"diff", "log", "show", "whatchanged"}
DIFF_FLAGS = ("--no-ext-diff", "--no-textconv")


def _env() -> dict:
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


def _list_config(repo: Path) -> list[tuple[str, str]]:
    """(scope, key) of every configuration entry seen from `repo`; scope "local" when git cannot tell."""
    base = ["git", "-C", str(repo), "config", "--list", "--includes", "-z"]
    try:
        done = subprocess.run([*base, "--show-scope"], capture_output=True, timeout=LIST_TIMEOUT_S, env=_env())
        if done.returncode == 0:
            tokens = done.stdout.decode("utf-8", errors="replace").split("\0")
            return [(tokens[i], tokens[i + 1].split("\n", 1)[0]) for i in range(0, len(tokens) - 1, 2)]
        # git older than 2.26 (no --show-scope): the repository's own files only.
        entries = []
        for option in ("--local", "--worktree"):
            done = subprocess.run([*base[:4], option, "--list", "--includes", "-z"], capture_output=True,
                                  timeout=LIST_TIMEOUT_S, env=_env())
            if done.returncode == 0:
                entries += [("local", token.split("\n", 1)[0])
                            for token in done.stdout.decode("utf-8", errors="replace").split("\0") if token]
        return entries
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def harmless_value(key: str) -> str:
    """The value that turns a command-running key off: empty, `cat` for textconv, `checkout` for submodule.*.update
    (an empty update mode is invalid, while "!command" would run the command)."""
    if key.endswith(".textconv"):
        return "cat"
    if key.startswith("submodule.") and key.endswith(".update"):
        return "checkout"
    return ""


def overrides(repo: Path | str | None) -> list[tuple[str, str]]:
    """The (key, value) overrides for a git call in `repo`."""
    result = list(FIXED_OVERRIDES)
    if repo is None or not Path(repo).is_dir():
        return result
    seen = set(FIXED_KEYS)
    for scope, key in _list_config(Path(repo)):
        lowered = key.lower()
        if scope in TRUSTED_SCOPES or lowered in seen or not EXECUTABLE_KEY.match(key):
            continue
        seen.add(lowered)
        result.append((key, harmless_value(lowered)))
    return result


def safe_git_args(repo: Path | str | None) -> list[str]:
    """`-c key=value` options to put right after "git" (before the subcommand)."""
    args: list[str] = []
    for key, value in overrides(repo):
        args += ["-c", f"{key}={value}"]
    return args


def with_diff_flags(args: tuple[str, ...] | list[str]) -> list[str]:
    """The git arguments (subcommand first) with external diff and textconv turned off for diff/log/show."""
    args = list(args)
    index = 0
    while index < len(args) and args[index].startswith("-"):            # global options before the subcommand
        index += 2 if args[index] in ("-c", "-C", "--git-dir", "--work-tree") else 1
    if index < len(args) and args[index] in DIFF_SUBCOMMANDS:
        return [*args[:index + 1], *DIFF_FLAGS, *args[index + 1:]]
    return args


def git_argv(repo: Path | str, *args: str, cwd_option: bool = True) -> list[str]:
    """["git", <overrides>, "-C", repo, <args>]; cwd_option=False leaves out "-C" (the caller sets the cwd)."""
    location = ["-C", str(repo)] if cwd_option else []
    return ["git", *safe_git_args(repo), *location, *with_diff_flags(args)]


async def git_argv_async(repo: Path | str, *args: str, cwd_option: bool = True) -> list[str]:
    return await asyncio.to_thread(git_argv, repo, *args, cwd_option=cwd_option)


FALLBACK_IDENTITY = (("user.name", "CarlEgid"), ("user.email", "carlegid@localhost"))


def identity_args(repo: Path | str) -> list[str]:
    """`-c` options giving a commit CarlEgid's identity when git has none in `repo` (module docstring), else []."""
    for ident in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        try:
            done = subprocess.run(git_argv(repo, "var", ident), capture_output=True, timeout=LIST_TIMEOUT_S,
                                  env=_env(), stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return []                                    # git itself is missing: the commit will say so
        if done.returncode != 0:
            return [arg for key, value in FALLBACK_IDENTITY for arg in ("-c", f"{key}={value}")]
    return []


def safe_git_env(repo: Path | str | None, base: dict | None = None) -> dict:
    """GIT_CONFIG_COUNT/KEY_n/VALUE_n variables (git >= 2.31) for programs that run git themselves."""
    env = dict(os.environ if base is None else base)
    try:
        count = int(env.get("GIT_CONFIG_COUNT") or 0)
    except ValueError:
        count = 0
    for key, value in overrides(repo):
        env[f"GIT_CONFIG_KEY_{count}"] = key
        env[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    return env
