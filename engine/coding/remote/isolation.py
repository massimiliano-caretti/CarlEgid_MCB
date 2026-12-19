"""
The sandbox of a remote workspace's commands (PC-3.3): the remote equivalent of the local task sandbox.

  probe     ONE remote command per host (cached in this process; Settings > Programming > Remote workspaces and a
            new binding check again) finds what can isolate there: bubblewrap, firejail, Podman / Docker with the
            image of agent.sandbox_container_image ALREADY present. bubblewrap and firejail count only when a run
            with the very options used below works (a kernel without user namespaces, an AppArmor rule...).
            Nothing is ever installed, pulled or built on the remote host.
  choose    the same decision as the local sandbox (engine/sandbox/core/container.py select_backend) on what the
            host has: agent.sandbox off = no sandbox; sandbox_backend container = a container or REFUSED;
            otherwise bubblewrap, then firejail (the remote side only), then (backend auto, or the bubblewrap
            backend's sandbox_container fallback) a container; nothing = the command runs WITHOUT isolation,
            said on the tool card and in Settings, like the local "limits only". With the WEB button red, a run
            that cannot be cut from the network is refused (the local NET_BLOCKED_REFUSAL).
  prefix    the shell lines that put the sandbox's argv in "$@" (workspace.py runs `exec "$@" sh -c ...`): the
            remote folder ($R) read-write, the system read-only, HOME hidden but its toolchains (read-only) and
            download caches (the local lists, engine/sandbox/core/mounts.py), /tmp private, network off unless the
            run has it, a new pid namespace; the secret-looking variables of the remote session are removed first
            (task profile), whatever isolates the run.
Every word that comes from a setting or a name is shlex-quoted; $R / $p / $HOME are expanded by the remote shell.
"""

from __future__ import annotations

import shlex
import time
from dataclasses import dataclass, field
from typing import Any

from engine.sandbox.core.mounts import DEFAULT_CACHE_ALLOWLIST, DEFAULT_TOOLCHAINS, SOCKET_ENV
from engine.sandbox.core.profiles import PROFILE_OFF, PROFILE_TASK, normalize_profile

BWRAP, FIREJAIL, CONTAINER, NONE, REFUSED, OFF, HOST = "bubblewrap", "firejail", "container", "none", "refused", \
    "off", "host"
RUNTIMES = ("podman", "docker")
PROBE_TIMEOUT_S = 40
# The secret-looking variables of the remote session (engine/sandbox/core/mounts.py SECRET_ENV, as an ERE)
SECRET_NAMES = ("TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|_AUTH$|^SSH_AUTH_SOCK$|"
                "^DBUS_SESSION_BUS_ADDRESS$|^GPG_AGENT_INFO$|^KRB5CCNAME$")
HIDDEN_MOUNTS = ("/media", "/mnt", "/run/media")
NET_BLOCKED = ("[remote sandbox refused: the user has blocked the Internet with the WEB button and nothing on the "
               "remote host can cut this command from the network (no bubblewrap, firejail or container there). "
               "Nothing ran.]")


@dataclass(frozen=True)
class HostTools:
    """What the remote host has (the probe's answer)."""
    found: tuple[str, ...] = ()           # programs on its PATH: bwrap, firejail, podman, docker
    works: tuple[str, ...] = ()           # bwrap / firejail that isolate a test run with our options
    images: tuple[str, ...] = ()          # runtimes that have the image already
    image: str = ""
    checked_at: float = 0.0


@dataclass(frozen=True)
class Choice:
    """How the commands of a remote chat are isolated (kind) and, for a refusal, why (model-facing English)."""
    kind: str
    runtime: str = ""
    image: str = ""
    reason: str = ""

    @property
    def isolated(self) -> bool:
        return self.kind in (BWRAP, FIREJAIL, CONTAINER)


@dataclass
class _Cache:
    tools: dict[tuple[str, int, str], HostTools] = field(default_factory=dict)
    errors: dict[tuple[str, int], str] = field(default_factory=dict)


_CACHE = _Cache()


def _q(word: str) -> str:
    return shlex.quote(word)


def _home_words(entries: tuple[str, ...]) -> str:
    return " ".join(_q(entry[2:]) for entry in entries if entry.startswith("~/"))


# --------------------------------------------------------------------------- #
# The sandbox argv, as shell lines that fill "$@"
# --------------------------------------------------------------------------- #

def unset_secrets() -> str:
    """Removes the secret-looking variables of the remote session (task profile, isolated or not)."""
    return (f"for __v in $(env | sed -n 's/^\\([A-Za-z_][A-Za-z0-9_]*\\)=.*/\\1/p' | grep -E -i {_q(SECRET_NAMES)}); "
            "do unset \"$__v\"; done 2>/dev/null")


def _bwrap(network: bool) -> str:
    hidden = " ".join(_q(path) for path in HIDDEN_MOUNTS)
    return "\n".join((
        "set -- bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --tmpfs /var/tmp",
        # no host /run (docker.sock, the buses, /run/user: a socket crosses the namespaces); with network the file
        # /etc/resolv.conf points to there (systemd-resolved's stub) is bound back read-only
        "[ -d /run ] && set -- \"$@\" --tmpfs /run",
        *(["__r=$(readlink -f /etc/resolv.conf); case \"$__r\" in /run/*) [ -f \"$__r\" ] && "
           "set -- \"$@\" --ro-bind \"$__r\" \"$__r\" ;; esac"] if network else []),
        f"for __h in {hidden}; do [ -d \"$__h\" ] || continue; case \"$HOME/\" in \"$__h\"/*) ;; "
        "*) set -- \"$@\" --tmpfs \"$__h\" ;; esac; done",
        "[ -n \"$HOME\" ] && [ \"$HOME\" != / ] && set -- \"$@\" --tmpfs \"$HOME\"",
        f"for __t in {_home_words(DEFAULT_TOOLCHAINS)}; do [ -e \"$HOME/$__t\" ] && "
        "set -- \"$@\" --ro-bind \"$HOME/$__t\" \"$HOME/$__t\"; done",
        f"for __c in {_home_words(DEFAULT_CACHE_ALLOWLIST)}; do [ -d \"$HOME/$__c\" ] && "
        "set -- \"$@\" --bind \"$HOME/$__c\" \"$HOME/$__c\"; done",
        "set -- \"$@\" --bind \"$R\" \"$R\"" + ("" if network else " --unshare-net")
        + " --unshare-pid --die-with-parent --new-session " + " ".join(f"--unsetenv {name}" for name in SOCKET_ENV)
        + " --setenv HOME \"$HOME\" --setenv CARLEGID_SANDBOX "
        + f"{PROFILE_TASK} --setenv CARLEGID_NETWORK {'on' if network else 'off'} --chdir \"$p\" --",
        *([abstract_scope()] if network else [])))


# SBX-IPC-2: with network the run shares the remote host's network namespace, where its abstract Unix sockets live
# (no file to hide). The sandboxed command's first program applies Landlock's abstract-socket scope (ABI 6, Linux
# 6.12; engine/sandbox/core/ipc_scope.py does the same locally with its own program) and runs the command. Remote
# kernels vary: where Landlock or the scope is missing the command runs as before (today's behaviour), and so it does
# without /usr/bin/python3 there (/usr is always visible inside).
SCOPE_SNIPPET = (
    "import ctypes, os, sys\n"
    "try:\n"
    "    libc = ctypes.CDLL(None, use_errno=True)\n"
    "    attr = (ctypes.c_uint64 * 3)(0, 0, 1)\n"
    "    if libc.prctl(38, 1, 0, 0, 0) == 0:\n"
    "        fd = libc.syscall(444, attr, 24, 0)\n"
    "        if fd >= 0:\n"
    "            libc.syscall(446, fd, 0)\n"
    "            os.close(fd)\n"
    "except Exception:\n"
    "    pass\n"
    "os.execvp(sys.argv[1], sys.argv[1:])\n")


def abstract_scope() -> str:
    """The shell line that puts the scope's program after the sandbox's options (when the host has python3)."""
    return f"[ -x /usr/bin/python3 ] && set -- \"$@\" /usr/bin/python3 -I -S -c {_q(SCOPE_SNIPPET)}"


def run_blacklist(network: bool, runs: tuple[str, ...] = ("/run", "/var/run"), conf: str = "/etc/resolv.conf") -> str:
    """firejail's equivalent of the local empty /run (it cannot mount a tmpfs as a user): every entry under the
    host's /run blacklisted, entry by entry; with network the file `conf` points to stays, the entries beside it on
    its way are blacklisted (never the resolver's sockets). Entries made after the start are not covered."""
    resolver = f"__r=$(readlink -f {_q(conf)} 2>/dev/null)" if network else "__r="
    return "\n".join((
        resolver,
        f"for __d in {' '.join(_q(run) for run in runs)}; do",
        "  { [ -d \"$__d\" ] && [ ! -L \"$__d\" ]; } || continue",
        "  while [ -n \"$__d\" ]; do",
        "    __n=",
        "    for __e in \"$__d\"/* \"$__d\"/.[!.]*; do",
        "      { [ -e \"$__e\" ] || [ -L \"$__e\" ]; } || continue",
        "      case \"$__r\" in \"$__e\") ;; \"$__e\"/*) __n=$__e ;; *) set -- \"$@\" --blacklist=\"$__e\" ;; esac",
        "    done",
        "    __d=$__n",
        "  done",
        "done"))


def _firejail(network: bool) -> str:
    return "\n".join((
        "set -- firejail --quiet --noprofile --caps.drop=all --nonewprivs --seccomp --nogroups --private-tmp "
        "--private-dev --read-only=/ --read-write=\"$R\"" + ("" if network else " --net=none"),
        "case \"$R/\" in \"$HOME\"/*) set -- \"$@\" --whitelist=\"$R\"",
        f"  for __t in {_home_words(DEFAULT_TOOLCHAINS)}; do [ -e \"$HOME/$__t\" ] && "
        "set -- \"$@\" --whitelist=\"$HOME/$__t\" --read-only=\"$HOME/$__t\"; done ;;",
        "*) set -- \"$@\" --private ;; esac",
        # SBX-IPC: no host /run (docker.sock, the buses, /run/user) and no variable that points at host IPC
        run_blacklist(network),
        "set -- \"$@\" " + " ".join(f"--rmenv={name}" for name in SOCKET_ENV),
        f"set -- \"$@\" --env=CARLEGID_SANDBOX={PROFILE_TASK} --env=CARLEGID_NETWORK={'on' if network else 'off'}",
        *([abstract_scope()] if network else [])))


def _container(runtime: str, image: str, network: bool, name: str) -> str:
    words = [runtime, "run", "--rm", "--init", "--pull", "never", "--label", "carlegid.sandbox=1", "--label",
             "carlegid.remote=1", "--name", name, "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
             "--tmpfs", "/tmp", "--tmpfs", "/var/tmp"] + ([] if network else ["--network", "none"]) \
        + (["--userns", "keep-id"] if runtime == "podman" else [])
    user = "" if runtime == "podman" else " --user \"$(id -u):$(id -g)\""
    env = ["-e", "HOME=/tmp", "-e", "CARLEGID_SANDBOX=container",
           "-e", f"CARLEGID_NETWORK={'on' if network else 'off'}"]
    return ("set -- " + " ".join(_q(word) for word in words) + user + " -v \"$R:$R\" -w \"$p\" "
            + " ".join(_q(word) for word in env) + " " + _q(image))


def offline_prefix() -> str:
    """The sandbox off (or an approved host run) while the WEB button is red: the files as they are, no network."""
    return "set -- bwrap --dev-bind / / --unshare-net --die-with-parent --"


def prefix(choice: Choice, network: bool, name: str = "", task_profile: bool = True) -> str:
    """The shell lines that put the sandbox's argv in "$@" ("$@" empty: the command runs as it is)."""
    lines = [unset_secrets()] if task_profile else []
    if choice.kind == BWRAP:
        lines.append(_bwrap(network))
    elif choice.kind == FIREJAIL:
        lines.append(_firejail(network))
    elif choice.kind == CONTAINER:
        lines.append(_container(choice.runtime, choice.image, network, name or "carlegid-remote"))
    elif choice.kind == "offline":
        lines.append(offline_prefix())
    else:
        lines.append("set --")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The probe
# --------------------------------------------------------------------------- #

def probe_script(image: str) -> str:
    """One script: the programs found, whether bubblewrap / firejail isolate a test run, the image per runtime."""
    test = "R=$(mktemp -d 2>/dev/null) || exit 0\np=$R\n"
    checks = []
    for kind, program in ((BWRAP, "bwrap"), (FIREJAIL, "firejail")):
        builder = _bwrap(False) if kind == BWRAP else _firejail(False)
        checks.append(f"if command -v {program} >/dev/null 2>&1; then echo found={program}\n"
                      f"( {builder}\n\"$@\" sh -c 'exit 0' ) >/dev/null 2>&1 </dev/null && echo works={kind}\nfi")
    for runtime in RUNTIMES:
        inspect = "image exists" if runtime == "podman" else "image inspect"
        checks.append(f"if command -v {runtime} >/dev/null 2>&1; then echo found={runtime}\n"
                      f"{runtime} {inspect} {_q(image)} >/dev/null 2>&1 </dev/null && echo image={runtime}\nfi")
    return test + "\n".join(checks) + "\nrmdir -- \"$R\" 2>/dev/null\nexit 0"


def parse_probe(text: str, image: str) -> HostTools:
    values: dict[str, list[str]] = {}
    for line in text.splitlines():
        key, _, value = line.strip().partition("=")
        if key in ("found", "works", "image") and value:
            values.setdefault(key, []).append(value)
    return HostTools(tuple(values.get("found", [])), tuple(values.get("works", [])),
                     tuple(name for name in values.get("image", []) if name in RUNTIMES), image, time.time())


def _key(address: Any) -> tuple[str, int]:
    return address.target, int(address.port or 0)


def image_of(agent: Any) -> str:
    return str(getattr(agent, "sandbox_container_image", "") or "").strip()


def cached(address: Any, agent: Any) -> HostTools | None:
    return _CACHE.tools.get((*_key(address), image_of(agent)))


def cached_error(address: Any) -> str:
    return _CACHE.errors.get(_key(address), "")


async def host_tools(transport: Any, address: Any, agent: Any, refresh: bool = False) -> HostTools:
    """What the host has, probed once per host (refresh: again). RemoteTransportError when it cannot be reached."""
    from engine.coding.remote.transport import RemoteTransportError

    image = image_of(agent)
    key = (*_key(address), image)
    if not refresh and key in _CACHE.tools:
        return _CACHE.tools[key]
    try:
        result = await transport.run(probe_script(image), timeout=PROBE_TIMEOUT_S, cap=20_000)
    except RemoteTransportError as exc:
        _CACHE.errors[_key(address)] = str(exc)[:300]
        raise
    _CACHE.errors.pop(_key(address), None)
    tools = parse_probe(result.text(), image)
    _CACHE.tools[key] = tools
    return tools


def forget(address: Any = None) -> None:
    """Drops the probe of one host (None: of all)."""
    if address is None:
        _CACHE.tools.clear()
        _CACHE.errors.clear()
        return
    for key in [key for key in _CACHE.tools if key[:2] == _key(address)]:
        _CACHE.tools.pop(key, None)


# --------------------------------------------------------------------------- #
# The decision (the local select_backend on the remote host's programs)
# --------------------------------------------------------------------------- #

def _runtimes(agent: Any, available: tuple[str, ...]) -> list[str]:
    wanted = str(getattr(agent, "sandbox_container_engine", "auto") or "auto").strip().lower()
    order = [wanted] if wanted in RUNTIMES else list(RUNTIMES)
    return [runtime for runtime in order if runtime in available]


def _image_refusal(image: str, runtime_found: bool) -> str:
    where = "has no Podman or Docker" if not runtime_found else f"does not have the image {image}"
    return (f"[remote sandbox refused: the sandbox is set to containers (agent.sandbox_backend) and the remote host "
            f"{where}; CarlEgid never installs or pulls anything there. Nothing ran.]")


def choose(agent: Any, tools: HostTools) -> Choice:
    """The isolation of the remote commands, as the local sandbox would decide it on the host's programs."""
    if normalize_profile(getattr(agent, "sandbox", PROFILE_TASK)) == PROFILE_OFF:
        return Choice(OFF)
    backend = str(getattr(agent, "sandbox_backend", "bubblewrap") or "bubblewrap").strip().lower()
    ready = _runtimes(agent, tools.images)
    present = _runtimes(agent, tuple(name for name in tools.found if name in RUNTIMES))
    container = Choice(CONTAINER, ready[0], tools.image) if ready else None
    if backend == "container":
        return container or Choice(REFUSED, reason=_image_refusal(tools.image, bool(present)))
    if BWRAP in tools.works:
        return Choice(BWRAP)
    if FIREJAIL in tools.works:
        return Choice(FIREJAIL)
    if backend == "auto":
        if not present:
            return Choice(NONE)
        return container or Choice(REFUSED, reason=_image_refusal(tools.image, True))
    fallback = str(getattr(agent, "sandbox_container", "auto") or "auto").strip().lower() != "off"
    return container if (container and fallback) else Choice(NONE)


def for_run(choice: Choice, tools: HostTools, blocked: bool, needs_host: bool = False) -> Choice:
    """The choice of ONE run: an approved host run is not isolated; with the WEB button red a run that cannot be cut
    from the network is refused (the sandbox off and host runs keep the files as they are, in bubblewrap offline)."""
    if needs_host:
        choice = Choice(HOST)                   # local: an approved host call ignores the backend (isolate=False)
    if not blocked or choice.kind not in (OFF, NONE, HOST):
        return choice
    if choice.kind == NONE:
        return Choice(REFUSED, reason=NET_BLOCKED)
    return Choice("offline") if BWRAP in tools.works else Choice(REFUSED, reason=NET_BLOCKED)


def describe(choice: Choice | None, tools: HostTools | None, error: str = "") -> dict[str, Any]:
    """The state Settings and the remote-folder section show: {kind, runtime, image, found, checked_at, error}."""
    if tools is None:
        return {"kind": "unknown", "runtime": "", "image": "", "found": [], "checked_at": 0, "error": error}
    return {"kind": choice.kind if choice else NONE, "runtime": choice.runtime if choice else "",
            "image": tools.image, "found": list(tools.found), "works": list(tools.works),
            "images": list(tools.images), "checked_at": int(tools.checked_at), "error": error}


def card(choice: Choice, network: bool, host: str) -> dict[str, Any]:
    """One run of the tool card's sandbox badge (interface/js/components/sandbox_badge.js)."""
    kind = {OFF: "off", HOST: "host", NONE: "host", "offline": "host"}.get(choice.kind, choice.kind)
    entry: dict[str, Any] = {"kind": kind, "network": "on" if network else "off", "remote": host}
    if choice.kind == CONTAINER:
        entry.update({"runtime": choice.runtime, "image": choice.image, "session": False})
    return entry
