"""The sandbox plan of one run: profile, backend, network, GPU, and the full command prefix."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from engine.core.service_views import ChatWorkspace, SettingsView

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

from engine.core.platform import net_block
from engine.sandbox.core.profiles import NETWORK_ON_PURPOSES, PROFILE_HOST, PROFILE_OFF, PROFILE_TASK, normalize_profile
from engine.sandbox.core.detection import CONTAINER_RUNTIMES, _warn_once
from engine.sandbox.core.limits import ResourceLimits
from engine.sandbox.core import chat_tmp
from engine.sandbox.core import limits as _limits_module   # patched names: read at call time
from engine.sandbox.core.mounts import SECRET_ENV, _under, _unique_dirs, host_secret_pattern
from engine.sandbox.core.program_binds import search_path
from engine.sandbox.core import mounts as _mounts_module   # patched names: read at call time


# The network switch of a project's permission preset, (services, project) -> True / False / None (not set): given by
# engine/agents/tool_choice/toolbox.py, where the presets live (a layer above). None: the presets are not consulted.
PROJECT_NETWORK: Callable[[Any, dict | None], bool | None] | None = None
SCRATCH_FOLDER = "scratch"       # the chat's scratch folder under its working folder (engine/coding/workspace/scratch.py)
TEMP_VARIABLES = ("TMPDIR", "TEMP", "TMP")      # pointed at the sandbox's own /tmp unless they name a writable folder
GPU_IMPORTS = re.compile(r"^\s*(?:import|from)\s+(torch|tensorflow|jax|cupy|onnxruntime|rembg|diffusers|transformers|"
                         r"ultralytics|keras|pycuda|numba\.cuda|tensorrt)\b", re.MULTILINE)


# ---------------------------------------------------------------------------
# Plans: profile + network + limits for one run of the agent
# ---------------------------------------------------------------------------

@dataclass
class SandboxPlan:
    profile: str
    purpose: str
    network: bool
    gpu: bool
    isolated: bool                          # bubblewrap really used
    limits: ResourceLimits | None
    mechanisms: list[str] = field(default_factory=list)
    prefix: list[str] = field(default_factory=list)
    unit: str | None = None
    writable: list[str] = field(default_factory=list)
    readable: list[str] = field(default_factory=list)
    network_reason: str = ""
    host_reasons: list[str] = field(default_factory=list)   # host plans: why the call needs the host (HOST_SECRETS keys)
    # "Limited" network (engine/sandbox/network/proxy.py): the allowlist of the filtering proxy (() = not limited) and
    # whether a network namespace enforces it (False: proxy variables only, the program may ignore them)
    limited_hosts: tuple[str, ...] = ()
    limited_enforced: bool = False
    # Deletion guard (security/deletion_runtime.py): the chat the plan was built for (run_sandboxed snapshots its
    # writable user trees), whether the calling tool already took the snapshot, what the user confirmed deleting
    net_context: Any = field(default=None, repr=False, compare=False)
    net_done: bool = field(default=False, repr=False, compare=False)
    net_approved: Any = field(default=None, repr=False, compare=False)
    net_cwd: Any = field(default=None, repr=False, compare=False)
    # Container backend (container.py): the engine program, the carlegid.run label of the plan's container(s) and its
    # image; refusal: the chosen container backend is not ready, nothing runs (the prefix prints it and exits 126)
    container_engine: str = ""
    container_run: str = ""
    container_image: str = ""
    refusal: str = ""
    # Environment of a container task (engine/sandbox/environments/runtime.py): its variables and secrets added to the
    # run's environment after the secret-looking ones are removed (values never in describe() nor in a command line)
    environment_name: str = ""
    injected_env: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    # The chat's session container (engine/sandbox/session/binding.py, sandbox.session_container): None = not a
    # session run; its prepare() switches the prefix to `<engine> exec ... <container>` (shell_program: the image's)
    session: Any = field(default=None, repr=False, compare=False)
    shell_program: str = "/bin/bash"
    # The chat's own /tmp (chat_tmp.py), bound at /tmp and /var/tmp of the isolated runs ("" = empty private ones)
    tmp_dir: str = ""

    @property
    def network_label(self) -> str:
        """on | off | limited | limited (not enforced)."""
        if self.limited_hosts:
            return "limited" if self.limited_enforced else "limited (not enforced)"
        return "on" if self.network else "off"

    def describe(self) -> dict[str, Any]:
        described = {"profile": self.profile if self.isolated or self.profile == PROFILE_OFF else f"{self.profile} (limits only)",
                     "purpose": self.purpose, "network": self.network_label, "gpu": self.gpu,
                     "isolated": self.isolated, "limits": self.limits.describe() if self.limits else None,
                     "mechanisms": self.mechanisms, "network_reason": self.network_reason, "host_reasons": self.host_reasons}
        if self.limited_hosts:
            described["limited_hosts"] = list(self.limited_hosts)
        if self.container_engine:
            described["container"] = {"engine": Path(self.container_engine).name, "run": self.container_run,
                                      "image": self.container_image}
        if self.refusal:
            described["refusal"] = self.refusal
        if self.environment_name:
            described["environment"] = {"name": self.environment_name, "variables": sorted(self.injected_env)}
        from engine.sandbox.core.run_cards import summary
        described["sandbox"] = summary(self)
        return described

    def release_container(self) -> int:
        """Removes the containers still running under this plan (a long-lived session that was stopped)."""
        if self.session is not None and self.session.active:     # the session container stays: only this process
            from engine.sandbox.session.binding import release_marked
            return release_marked(self)
        if not self.container_engine:
            return 0
        from engine.sandbox.core.container import remove_containers

        return remove_containers(self.container_engine, self.container_run)

    def wrap(self, command: list[str]) -> list[str]:
        return [*self.prefix, *command]

    def target(self) -> str:
        """The session container this plan runs in ("" = its own sandbox)."""
        return self.session.container.spec.name if self.session is not None and self.session.active else ""

    def key(self) -> tuple:
        """What a long-lived process (shell session, Python kernel) started under this plan may do."""
        return (self.profile, self.isolated, self.network, self.gpu, tuple(sorted(self.writable)),
                tuple(sorted(self.readable)), self.limited_hosts, self.target())

    def covers(self, other: "SandboxPlan") -> bool:
        """True when a process started under this plan already allows everything `other` allows."""
        if (self.profile, self.isolated, self.target()) != (other.profile, other.isolated, other.target()):
            return False
        if (other.network and not self.network) or (other.gpu and not self.gpu):
            return False
        if other.limited_hosts and not self.network and not set(other.limited_hosts) <= set(self.limited_hosts):
            return False
        return set(other.writable) <= set(self.writable) and set(other.readable) <= set(self.readable)

    def environment(self, base: dict[str, str] | None = None) -> dict[str, str]:
        """
        The environment of a process run under this plan: in the task profile the secret-looking variables
        (tokens, passwords, SSH agent, D-Bus) are removed here too, so they are gone also when bubblewrap is
        missing (limits only). Host plans (approved git remotes, system packages, process control) keep only the
        ones their reasons need (HOST_SECRETS): the SSH agent and forge tokens for a git remote, the registry
        tokens for an install, nothing for process control.
        """
        env = dict(os.environ if base is None else base)
        if self.profile in (PROFILE_TASK, PROFILE_HOST):
            keep = host_secret_pattern(self.host_reasons, self.purpose) if self.profile == PROFILE_HOST else None
            for name in [n for n in env if SECRET_ENV.search(n) and not (keep and keep.search(n))]:
                del env[name]
        if self.isolated:
            # The sandbox has its own /tmp: a TMPDIR of the engine's (TMPDIR=/tmp/x) is hidden there or read-only, and
            # Octave's print / gnuplot, compilers... failed on it ("nonexistent directory"); Python fell back by itself
            writable = [os.path.realpath(path) for path in self.writable]
            for name in TEMP_VARIABLES:
                value = env.get(name)
                if value and not any(_under(Path(os.path.realpath(value)), Path(w)) for w in writable):
                    env[name] = "/tmp"
        env.update(self.injected_env)
        if self.isolated and not self.container_engine:
            env["PATH"] = search_path(env.get("PATH", ""))     # what program_paths finds, the shell finds too
        return env

    def wrap_shell(self, command: str) -> list[str] | str:
        """argv for a bash command line (or the line itself when nothing wraps it)."""
        return [*self.prefix, self.shell_program, "-c", command] if self.prefix else command


def project_matches(entries: list[str] | None, project_root: Path | None, project: dict | None = None) -> bool:
    """True when the open project is in a settings list of folders, names or ids."""
    if not entries or project_root is None:
        return False
    root = Path(os.path.realpath(project_root))
    names = {root.name.lower()}
    if project:
        names |= {str(project.get("name") or "").lower(), str(project.get("id") or "").lower()}
    for entry in entries:
        text = str(entry or "").strip()
        if not text:
            continue
        if text.lower() in names:
            return True
        expanded = os.path.expanduser(text)
        if os.path.isabs(expanded) and _under(root, Path(os.path.realpath(expanded))):
            return True
    return False


def project_network_allowed(context: "ToolContext | None") -> bool:
    """Tests and scripts of this project may use the network (setting per project, or a project grant)."""
    if context is None or context.project_root is None:
        return False
    services: ChatWorkspace = context.services
    agent = services.settings.agent
    project = None
    try:
        conversation = services.conversations.get_conversation(context.conversation_id)
        project_id = conversation.get("project_id") if conversation else None
        project = services.projects.get(project_id) if project_id else None
    except Exception:
        project = None
    override = PROJECT_NETWORK(services, project) if PROJECT_NETWORK else None   # the project's preset, None = not set
    if override is not None:
        return override
    if project_matches(list(getattr(agent, "sandbox_network_projects", None) or []), context.project_root, project):
        return True
    permissions = getattr(services, "permissions", None)
    checker = getattr(permissions, "project_network_granted", None)
    try:
        return bool(checker and checker(context))
    except Exception:
        return False


LIMITED_OFF, LIMITED_OFFLINE, LIMITED_ALL = "off", "offline", "all"


def limited_network_hosts(agent: Any, profile: str, network: bool) -> tuple[str, ...]:
    """
    The allowlist of the "limited" network for a run whose network was decided by the policy (not asked explicitly),
    () = the run keeps its on / off network. agent.sandbox_network_limited: off (default, unchanged) | offline (the
    runs that would be offline get the limited network instead) | all (also the runs that would get the full network
    by default: installs, app checks, project setting). Task profile only; an empty allowlist = not limited.
    """
    mode = str(getattr(agent, "sandbox_network_limited", LIMITED_OFF) or LIMITED_OFF).strip().lower()
    if profile != PROFILE_TASK or mode not in (LIMITED_OFFLINE, LIMITED_ALL) or (network and mode != LIMITED_ALL):
        return ()
    from engine.sandbox.network.proxy import allowlist

    return allowlist(list(getattr(agent, "sandbox_limited_presets", None) or []),
                     list(getattr(agent, "sandbox_limited_hosts", None) or []))


def gpu_wanted(agent: Any, requested: bool | None, code: str = "") -> bool:
    mode = str(getattr(agent, "sandbox_gpu", "auto") or "auto").lower()
    if mode in ("always", "on", "true"):
        return True
    if mode in ("never", "off", "false"):
        return False
    return bool(requested) or bool(code and GPU_IMPORTS.search(code))


def _backend_name(prefix: list[str]) -> str:
    """The isolation mechanism of a sandbox prefix: "bubblewrap", "container:<runtime>", or "refused"."""
    from engine.sandbox.core.container import is_refusal

    if is_refusal(prefix):
        return "refused"
    program = Path(prefix[0]).name if prefix else ""
    return f"container:{program}" if program in CONTAINER_RUNTIMES else "bubblewrap"


def warm_limited_network(agent: Any) -> bool:
    """
    Start-up warm-up (engine/app/warm_up.py, in a worker thread): the limited-network proxy of the configured
    allowlist, so the first run's plan_for does not start it (its thread, the TLS authority) on the event loop
    (review 2026-10-29). The other first-use probes of plan_for are warmed there too: bwrap_works and image_present
    through log_degraded_isolation (select_backend), systemd_scope_works directly. True when a proxy is running.
    """
    hosts = limited_network_hosts(agent, normalize_profile(getattr(agent, "sandbox", PROFILE_TASK)), False)
    if not hosts:
        return False
    from engine.sandbox.network.proxy import endpoint_for

    return endpoint_for(hosts) is not None


NET_BLOCKED_REASON = "Internet blocked (WEB button)"
# A program that failed on an unreachable host while the WEB button is red (engine/sandbox/core/runner.py): the
# sandbox's own "repeat with network=true" advice would not help (F150 live 2026-12-01: curl over MCP was told it)
NET_BLOCKED_NOTE = ("no network in this run because the user has blocked CarlEgid's Internet access with the WEB "
                    "button (it is red): network=true cannot open it. Not an error: do not retry; tell the user "
                    "this needs the Internet and that pressing the red WEB button unblocks it")
NET_BLOCKED_REFUSAL = ("[sandbox refused: the user has blocked the Internet with the WEB button and this computer cannot "
                       "start a program without network (bubblewrap does not work here). Nothing ran.]")


def offline_prefix() -> list[str] | None:
    """A network namespace with only a loopback around a command, the files as they are (None: bwrap cannot)."""
    from engine.sandbox.core import seccomp
    from engine.sandbox.core.detection import bwrap_path, bwrap_works

    if not bwrap_works():
        return None
    return [str(seccomp.launcher(bwrap_path())), "--dev-bind", "/", "/", *_mounts_module.resolver_masks(), "--unshare-net",
            "--"]


def _refused_offline(chosen: str, purpose: str, limits: Any, context: "ToolContext", cwd: Path | None) -> "SandboxPlan":
    from engine.sandbox.core.container import refusal_prefix

    return SandboxPlan(chosen, purpose, False, False, False, limits, ["refused"], refusal_prefix(NET_BLOCKED_REFUSAL),
                       None, [], [], NET_BLOCKED_REASON, refusal=NET_BLOCKED_REFUSAL, net_context=context,
                       net_cwd=cwd or context.code_root)


REQUIRED_REFUSAL = ("[sandbox refused: isolation is required (agent.sandbox_required) and this computer cannot isolate "
                    "the code: no working bubblewrap or container engine. Nothing ran. Install bubblewrap, or turn "
                    "the requirement off in the settings")


def plan_for(context: "ToolContext", *, purpose: str, writable: list[Path] | None = None, readable: list[Path] | None = None,
             cwd: Path | None = None, network: bool | None = None, gpu: bool | None = None, timeout_s: float | None = None,
             profile: str | None = None, network_reason: str = "", isolate: bool = True,
             include_project: bool = True, host_reasons: list[str] | None = None) -> SandboxPlan:
    """
    The sandbox of one run of the agent: profile from the settings, network by purpose/project/grants, limits.
    isolate=False: an approved call that needs the host (git remote credentials, system packages, host processes):
    no file system isolation, the resource limits still apply, and only the secret variables of its host_reasons
    (HOST_SECRETS keys, from call_sandbox) stay in its environment.
    """
    services: SettingsView = context.services
    agent = services.settings.agent
    environment = getattr(services, "sandbox_environment", None)       # an attempt of a container task
    blocked = net_block.blocked_for(getattr(context, "user_id", None))  # the WEB button: no network for this user
    if environment is not None:                 # its policy wins over the purpose and the call (runtime.py)
        agent, profile, isolate, network = environment.agent_view(agent), PROFILE_TASK, True, False
        readable, network_reason = [*(readable or []), *environment.readable()], f"environment {environment.name}"
    chosen = normalize_profile(profile or getattr(agent, "sandbox", PROFILE_TASK))
    if not isolate and chosen != PROFILE_OFF:
        limits = ResourceLimits.from_settings(agent, float(timeout_s or getattr(agent, "command_timeout_s", 600) or 600))
        unit = _limits_module.new_unit_name()
        wrapper, mechanisms = _limits_module.limits_prefix(limits, unit)
        if blocked:                                     # the host's files, but no network namespace of the host
            offline = offline_prefix()
            if offline is None:
                return _refused_offline(chosen, purpose, limits, context, cwd)
            wrapper, mechanisms, network_reason = [*offline, *wrapper], [*mechanisms, "no-network"], NET_BLOCKED_REASON
        return SandboxPlan(PROFILE_HOST, purpose, True, not blocked, False, limits, mechanisms, wrapper,
                           unit if "systemd-scope" in mechanisms else None, network_reason=network_reason or "approved",
                           host_reasons=list(host_reasons or []), net_context=context, net_cwd=cwd or context.code_root)
    by_policy = network is None
    if network is None:
        if chosen != PROFILE_TASK:
            network = True
        elif purpose in NETWORK_ON_PURPOSES:
            network = True
        else:
            network = project_network_allowed(context)
            if network and not network_reason:
                network_reason = "project setting"
    if blocked:
        network, by_policy, network_reason = False, False, NET_BLOCKED_REASON
    limited_hosts = limited_network_hosts(agent, chosen, bool(network)) if by_policy else ()
    if environment is not None:
        limited_hosts = environment.spec.hosts()
    endpoint = None
    if limited_hosts:
        from engine.sandbox.network.proxy import endpoint_for

        network = False                                 # the namespace gets no network: only the proxy's socket
        network_reason = network_reason or "limited network (allowlist)"
        endpoint = endpoint_for(limited_hosts)          # None: the proxy did not start, the run stays offline
    scratch = context.workspace / SCRATCH_FOLDER       # the chat's scratch folder (engine/coding/workspace/scratch.py)
    scratch.mkdir(parents=True, exist_ok=True)
    tmp = chat_tmp.folder_of(context.workspace) if chosen != PROFILE_OFF else None   # the chat's own /tmp
    timeout = float(timeout_s or getattr(agent, "command_timeout_s", 600) or 600)
    limits = ResourceLimits.from_settings(agent, timeout) if chosen != PROFILE_OFF else None
    if environment is not None:
        limits = environment.adjust_limits(limits)
    project = [context.project_root] if context.project_root and include_project else []
    if include_project:
        project += list(getattr(context, "extra_roots", None) or ())      # /add-dir folders: bound like the project
    write = _unique_dirs([*project, *(writable or [])])
    prefix = _mounts_module.sandbox_prefix(chosen, context.workspace, extra_writable=write, cwd=cwd or context.code_root, network=network,
                            readable=readable, gpu=bool(gpu), agent=agent, scratch=scratch, limits=limits,
                            limited=endpoint.folder if endpoint else None, project=context.project_root, tmp=tmp)
    tmp = tmp if prefix else None                       # bound only by the sandbox's own prefix (never limits only)
    if not prefix and chosen != PROFILE_OFF and getattr(agent, "sandbox_required", False) is True:
        # SR26-21: isolation is required and this computer cannot give it: refused, never run with limits only
        from engine.sandbox.core.container import refusal_prefix

        text = (REQUIRED_REFUSAL + " (" + purpose + ")]") if purpose else REQUIRED_REFUSAL + "]"
        return SandboxPlan(chosen, purpose, False, False, False, limits, ["refused"], refusal_prefix(text), None,
                           [str(p) for p in write], [], network_reason, refusal=text,
                           net_context=context, net_cwd=cwd or context.code_root)
    if blocked and not prefix:                          # sandbox off or no isolation here: a namespace without network
        prefix = offline_prefix()
        if prefix is None:
            return _refused_offline(chosen, purpose, limits, context, cwd)
    backend = _backend_name(prefix) if prefix else ""
    if backend == "refused":
        # The chosen container backend is not ready (no engine, or its image not downloaded yet): nothing runs
        return SandboxPlan(chosen, purpose, False, False, False, limits, ["refused"], prefix, None,
                           [str(p) for p in write], [], network_reason, refusal=prefix[3],
                           net_context=context, net_cwd=cwd or context.code_root)
    if environment is not None and not prefix:
        # An environment's runs are isolated or do not run (its network policy could not be enforced)
        from engine.sandbox.core.container import refusal_prefix

        text = (f"[sandbox refused: the environment {environment.name} needs bubblewrap or a container engine that "
                "works on this computer. Nothing ran.]")
        return SandboxPlan(chosen, purpose, False, False, False, limits, ["refused"], refusal_prefix(text), None,
                           [str(p) for p in write], [], network_reason, refusal=text, environment_name=environment.name,
                           net_context=context, net_cwd=cwd or context.code_root)
    in_container = backend.startswith("container:")
    unit = _limits_module.new_unit_name() if limits else None
    wrapper, mechanisms = _limits_module.limits_prefix(limits, unit)
    if "systemd-scope" not in mechanisms:
        unit = None
    if chosen != PROFILE_OFF and not prefix:
        _warn_once("limits-only", "agent code runs with resource limits only (no bubblewrap isolation)")
    relay, enforced = [], False
    if environment is not None:
        from engine.sandbox.environments.runtime import environment_prefix

        prefix, relay, enforced = environment_prefix(environment, prefix, endpoint, in_container, sys.executable)
        if not enforced:
            limited_hosts = ()                          # no proxy: the run is offline, reported as such
    elif endpoint is not None and (not prefix or _backend_name(prefix) == "bubblewrap"):
        # bubblewrap: the relay inside the namespace is the only way out (enforced). No isolation at all: the proxy
        # variables are advice only. The container backend gets no relay: no network at all (fails closed)
        relay, enforced = endpoint.relay_argv(sys.executable), bool(prefix)
        if not enforced:
            _warn_once("limited-soft", "limited network without bubblewrap: the proxy variables are set but not enforced")
    elif endpoint is not None:
        limited_hosts = ()                              # container backend: offline, reported as such
    from engine.sandbox.core.container import image_of, run_id_of

    gpu = bool(gpu) and (not in_container or bool(getattr(agent, "sandbox_container_gpu", False)))
    plan = SandboxPlan(chosen, purpose, bool(network) or (chosen != PROFILE_OFF and not prefix), gpu, bool(prefix),
                       limits, mechanisms + ([_backend_name(prefix)] if prefix else []), wrapper + prefix + relay, unit,
                       [str(p) for p in write], [str(p) for p in _unique_dirs(list(readable or []))], network_reason,
                       limited_hosts=limited_hosts, limited_enforced=enforced,
                       net_context=context, net_cwd=cwd or context.code_root,
                       container_engine=prefix[0] if in_container else "", container_run=run_id_of(prefix),
                       container_image=image_of(agent) if in_container else "",
                       environment_name=environment.name if environment is not None else "",
                       injected_env=environment.injected() if environment is not None else {},
                       tmp_dir=str(tmp) if tmp is not None else "")
    if include_project and getattr(getattr(services.settings, "sandbox", None), "session_container", False):
        from engine.sandbox.session.binding import attach   # sandbox.session_container (PC-3.1): nothing starts here
        attach(plan, context, cwd or context.code_root)
    return plan


def sandbox_prefix_for(context: "ToolContext", *, purpose: str, extra_writable: list[Path] | None = None,
                       cwd: Path | None = None, network: bool | None = None, readable: list[Path] | None = None,
                       gpu: bool | None = None) -> list[str]:
    """
    The prefix (isolation + limits) of a run from the chat's settings: the one-line replacement of sandbox_prefix().
    Writable: the working and scratch folders and `extra_writable` only (isolated copies never see the real project).
    """
    return plan_for(context, purpose=purpose, writable=extra_writable, readable=readable, cwd=cwd, network=network,
                    gpu=gpu, include_project=False).prefix
