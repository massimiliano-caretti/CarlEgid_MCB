"""
Impact of an action: what a shell command line or a Python script ACTUALLY touches.

The permission step (path_rules.py + permission_manager.py) decides from this, not from the tool name:

  paths       read / written / deleted, resolved from the folder the command runs in (cd chains, pushd,
              env -C, git -C, redirections < > >> &> included); cp/mv/rsync/install/ln sources and
              destinations, rm/rmdir/unlink/shred, touch/mkdir/truncate/tee/chmod/chown, sed -i / perl -i,
              dd if=/of=, tar/unzip/zip, curl -o / wget -O / -P, and path-like operands of other programs
  network     destinations: URLs in any argument, curl/wget/http/ssh/scp/rsync/nc/ping/dig hosts, the
              remote of git push/fetch/pull/clone/ls-remote, registries of the package managers, and
              in Python the URL literals and the network modules (requests, urllib, httpx, socket, ...)
  packages    installs of pip/uv/poetry/pdm/pipenv/conda/npm/yarn/pnpm/bun/npx/cargo/go/gem/bundle/composer/
              apt/dnf/yum/zypper/pacman/brew/snap/flatpak/dotnet/pipx (uninstalls are the destructive guard's job),
              and programs downloaded by hand: curl / wget / aria2c of a program file or archive, curl | sh
              (downloads.py; data files are not installs)
  git remote  push / fetch / pull / clone / ls-remote / remote update / submodule update / lfs
  processes   kill / pkill / killall / fuser -k / renice / systemctl start|stop|... / service / docker|podman stop|kill

Categories with their own policy (agent.impact_policies: auto | ask | deny):

  file_write          writes OUTSIDE the project, the chat's working folder, its scratch folder and the temp folder
  file_read_outside   reads outside those folders, the system folders and the toolchains/caches of HOME
  delete              deletes outside those folders (inside them the destructive guard judges what would be lost)
  network             any network destination (or an explicit request of the model, with its reason)
  package_install     package installs
  git_remote          git operations that talk to a remote
  process_control     signals / service control of processes
  no_sandbox          the sandbox cannot isolate the call on this computer (bubblewrap missing or unusable):
                      added by the path rules step, confirmed once per project ("Allow for this project")

A call whose impact has no category is "contained": inside the task sandbox (engine/sandbox/core/)
the sandbox itself enforces that, so it may run without a dialog (agent.impact_auto_allow_contained).
Parsing is the destructive guard's bash parser (security/destructive_guard.py): quotes, substitutions,
here-documents, wrappers (sudo, env, timeout, xargs, bash -c, eval, python -c) are handled there.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, words, commands, calls. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import ast
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from engine.security.guards.destructive_guard import (PYTHONS, SHELLS, Invocation, SimpleCommand, _dotted, _literal_text,
                                               shlex_split, split_command, unwrap)
from engine.security.guards.destructive_rules import (ARGV_POSITION, SHELL_STRING_FUNCTIONS, SUBPROCESS_FUNCTIONS, VARIADIC_ARGV,
                                               variadic_argv)
from engine.security.shell.shell_parse import TOO_DEEP
from engine.security.shell.shell_unwrap import DYNAMIC

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

from engine.security.permissions.impact.model import (
    ANY_HOST,
    CATEGORIES,
    CATEGORY_DELETE,
    CATEGORY_FILE_READ,
    CATEGORY_FILE_WRITE,
    CATEGORY_GIT_REMOTE,
    CATEGORY_NETWORK,
    CATEGORY_NO_SANDBOX,
    CATEGORY_PACKAGE,
    CATEGORY_PROCESS,
    CONTAINER_VERBS,
    COPIERS,
    DEFAULT_POLICIES,
    DELETERS,
    GIT_REMOTE_SUBCOMMANDS,
    GIT_WRITE_SUBCOMMANDS,
    IMPACT_TOOLS,
    INTERPRETERS,
    Impact,
    MAX_ITEMS,
    NETWORK_CLIENTS,
    NETWORK_MODULES,
    NO_TOUCH,
    OWNERS,
    PACKAGE_HOSTS,
    PATTERN_FIRST,
    POLICY_ASK,
    POLICY_AUTO,
    POLICY_DENY,
    PROCESS_TOOLS,
    READERS,
    SCP_TARGET,
    SERVICE_VERBS,
    SYSTEM_MANAGERS,
    SYSTEM_READ_ROOTS,
    URL_PATTERN,
    WRITERS,
    Zone,
    _is_private_mount,
)
from engine.security.permissions.impact.words import (
    _COPY_VALUE,
    _archive,
    _copy_like,
    _edit_in_place,
    _find,
    _git,
    _git_remote_host,
    _hosts_in,
    _network_client,
    _operands,
    _package_install,
    _pathlike,
    _pattern_first,
    _process_control,
    _resolve,
)
from engine.security.permissions.impact.commands import (
    PY_DELETE,
    PY_SHELL,
    PY_WRITE,
    READ_METHODS,
    WRITE_METHODS,
    invocation_impact,
    python_impact,
    shell_impact,
)
from engine.security.permissions.impact.calls import (
    call_cwd,
    policies,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "TEMP_ROOTS": "model",
    "impact_for_call": "calls",
    "zone_for": "model",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
