"""
Where the technician meets the chat, through tools that already exist (no new tool; sys_fix has the technician's
action values since 2026-12-22, the owner's OK):

  run_case()          the diagnosis tool of the case's area (sys_hardware: webcam, sound, Wi-Fi / Bluetooth;
                      sys_disks: disk space; sys_services: a service; sys_network: Wi-Fi / Bluetooth), in a sysadmin
                      run whose request is a case (routing.case_for), runs the case: the machine, the checks with
                      their progress in the chat, the webcam's minimal capture only with the owner's consent (the
                      existing permission dialog), the ranked causes, the typed fix, and on a later check of the same
                      chat the verification. The case is kept (store.py) and audited.
  hint()              sys_overview's one line naming the tool that runs the request's case
  holds_root(...)     sys_fix asks it: while a chat has an open case, a fix that needs administrator rights is not run
                      (not even through pkexec): it is returned as the command for the owner, with why; the one
                      exception is the case's own proposed action of a kind the owner allowed (actions.ROOT_BY_OWNER,
                      2026-12-22), which gets root only from the system's own administrator dialog
  review(...)         sys_fix asks it for the plan of a disk cleanup: the space it frees, measured first
  note_fix(...)       sys_fix tells it the case's proposed action ran, with its undo (the next check verifies it)

Called only when sysadmin.technician is on (sys_hardware / sys_fix read the switch first, without importing this).
"""

from __future__ import annotations

import asyncio
import logging

from engine.core.i18n import mark, msg
from engine.core.service_views import PermissionsSandbox, SettingsView

logger = logging.getLogger(__name__)

AGENT = "sysadmin"
T_MACHINE = mark("Technician: identifying this computer…")
T_CHECKS = mark("Technician: checking the camera (USB, driver, video nodes, permissions, kernel log)…")
T_CAPTURE = mark("Technician: minimal capture test from {node} (the frames are discarded)…")
T_RANKING = mark("Technician: ranking the likely causes…")
T_CONSENT = mark("Open the camera {node} for a 5-frame test (nothing is saved)")
T_CONSENT_WARNING = mark("The webcam turns on for about a second: the frames go straight to /dev/null, no picture is "
                         "kept or shown. Refuse and the diagnosis goes on without this test.")
T_CHECKS_BY_KIND = {
    "audio": mark("Technician: checking the sound (cards, driver, sound server, outputs, mute)…"),
    "disk": mark("Technician: checking the disk space (file systems, what takes the space, safe cleanups)…"),
    "service": mark("Technician: checking the service (its state, last exit and journal)…"),
    "wifi": mark("Technician: checking Wi-Fi and Bluetooth (adapters, driver, radio switches, network manager)…"),
    "bluetooth": mark("Technician: checking Wi-Fi and Bluetooth (adapters, driver, radio switches, network manager)…"),
}
# kind -> (observations module, rules module) of the cases after the webcam
CASE_MODULES = {"audio": ("audio", "audio_rules"), "disk": ("disk", "disk_rules"),
                "service": ("service", "service_rules"), "wifi": ("radio", "radio_rules"),
                "bluetooth": ("radio", "radio_rules")}
MAX_OUTPUT = 16000


# --------------------------------------------------------------------------- #
# The case through sys_hardware
# --------------------------------------------------------------------------- #

def request_text(context) -> str:
    delegation = getattr(context, "delegation", None)
    return str(getattr(delegation, "request_text", "") or "")


def hint(context) -> str:
    """sys_overview's line when the request is a case: the tool that runs it ("" when it is none)."""
    from engine.domains.computing.sysadmin.technician import routing

    kind = routing.case_for(request_text(context))
    if not kind:
        return ""
    tool = sorted(routing.CASE_TOOLS[kind])[0] if kind not in ("wifi", "bluetooth") else "sys_network"
    return (f"[technician: this request is a {kind} case: call {tool} (no arguments) for its checks, the ranked "
            "causes and the typed fix]")


async def run_case(arguments: dict, context, fs=None, tool: str = "sys_hardware"):
    """The case's ToolResult, or None when the request is not a case of `tool` (the tool then runs as before)."""
    from engine.domains.computing.sysadmin.technician import routing

    text = request_text(context)
    kind = routing.case_for(text, str(arguments.get("module") or ""), tool)
    if not kind or not routing.takes(tool, arguments):
        return None
    from engine.domains.computing.sysadmin.main_tools import DATA_NOTE
    from engine.domains.computing.sysadmin.technician import host, probes, store
    from engine.domains.computing.sysadmin.technician.evidence import Case
    from engine.tools.framework.base import ToolResult, truncate

    services: SettingsView = context.services
    data_dir = services.settings.paths.data_dir
    fs = fs or probes.Fs()
    await context.status(msg(T_MACHINE))
    profile = await asyncio.to_thread(host.profile, None, host._read, str(getattr(context, "client", "") or ""))
    case = Case(kind, target=profile.to_dict(), data={"request": text[:500]})
    earlier = store.load(data_dir, context.conversation_id)
    if earlier.get("kind") != kind:
        earlier = {}                               # a chat's case of another kind is not this one's verification
    if kind == "webcam":
        await _webcam(case, context, fs, text, earlier)
    else:
        await _other(case, context, fs, text, dict(arguments), earlier)
    _resumed(case, earlier, profile.boot_id)
    from engine.domains.computing.sysadmin.technician.evidence import RESOLVED

    _keep(data_dir, context.conversation_id, case, earlier, profile.boot_id, bool(case.data.pop("_consent", False)),
          RESOLVED, store)
    _audit(context, case)
    return ToolResult(truncate(case.render() + _kit_line(case) + "\n" + DATA_NOTE, MAX_OUTPUT))


async def _other(case, context, fs, text: str, arguments: dict, earlier: dict) -> None:
    """The cases after the webcam: collect, diagnose and, after a fix, verify (their modules: CASE_MODULES)."""
    import importlib

    observations, rules = (importlib.import_module(f"engine.domains.computing.sysadmin.technician.{name}")
                           for name in CASE_MODULES[case.kind])
    await context.status(msg(T_CHECKS_BY_KIND[case.kind]))
    seen = await asyncio.to_thread(observations.collect, case, fs, text, arguments, earlier)
    await context.status(msg(T_RANKING))
    await asyncio.to_thread(rules.diagnose, case, seen)
    if earlier.get("cause"):
        rules.verify(case, earlier)


def _resumed(case, earlier: dict, boot_id: str) -> None:
    """The verification's context: a reboot since the fix was proposed, the fix run earlier in this chat."""
    if not earlier.get("cause"):
        return
    if earlier.get("boot_id") and earlier["boot_id"] != boot_id:
        case.verification.append("the computer was restarted since the fix was proposed: the checks above are "
                                 "from after the restart (the fix was not run again)")
    if earlier.get("applied"):
        applied = earlier["applied"]
        case.verification.insert(0, f"fix run earlier in this chat: {applied.get('action')} "
                                    f"({applied.get('outcome')})")


def _kit_line(case) -> str:
    """The offline kit of this case: the package names of this distribution family and the command that plans the
    kit for this machine (nothing is downloaded)."""
    from engine.domains.computing.sysadmin.technician import host, kit, routing

    profiles = list(routing.KIT_PROFILES.get(case.kind, ()))
    if case.kind == "webcam" or not profiles:
        return ""
    family = host.family_of(case.target.get("distro", ""), case.target.get("like") or [])
    names = list(kit.wanted(profiles, family))
    return ("\nOffline kit for this case (" + (", ".join(names) or f"no package list for {family}")
            + "; nothing is downloaded): python scripts/install/technician_kit.py plan "
            + " ".join(f"--profile {name}" for name in profiles) + " --out <folder>")


async def _webcam(case, context, fs, text: str, earlier: dict) -> None:
    """The first case: the webcam, with the minimal capture only after the owner's consent."""
    from engine.domains.computing.sysadmin.technician import webcam, webcam_rules
    from engine.domains.computing.sysadmin.technician.evidence import INCONCLUSIVE

    await context.status(msg(T_CHECKS))
    seen = await asyncio.to_thread(webcam.collect, case, fs, text)
    node = next((n["node"] for n in seen.capture_nodes if n.get("access")), "")
    consent = bool(earlier.get("consent"))
    if node:
        consent = consent or await _ask_capture(context, node)
        if consent:
            await context.status(msg(T_CAPTURE, node=node))
            seen.capture = await asyncio.to_thread(webcam.capture, case, node)
        else:
            case.check("capture", f"minimal capture from {node}", INCONCLUSIVE,
                       "not run: it opens the camera, which needs the owner's consent in a chat")
            case.limit("the capture test was not run (no consent)")
    await context.status(msg(T_RANKING))
    await asyncio.to_thread(webcam_rules.diagnose, case, seen)
    if earlier.get("cause"):
        webcam_rules.verify(case, earlier)
    case.data["_consent"] = consent


async def _ask_capture(context, node: str) -> bool:
    """The owner's consent to the minimal capture: the existing permission dialog, once per case of a chat (the
    verification after a fix reuses it; a resolved case forgets it)."""
    if getattr(context, "restricted", False) or not getattr(context, "interactive", False):
        return False
    permissions = getattr(context.services, "permissions", None)
    if permissions is None or not hasattr(permissions, "request"):
        return False
    warning = msg(T_CONSENT_WARNING)
    report: dict = {}
    try:
        return bool(await permissions.request(
            context.conversation_id, "sys_hardware", {"capture": node}, msg(T_CONSENT, node=node), context.emit,
            force_ask=True, always_ask=True, warning=warning, report=report))
    except Exception as exc:                      # no dialog: the diagnosis goes on without the capture
        logger.debug("Capture consent not asked: %s", exc)
        return False


def _keep(data_dir, conversation_id: str, case, earlier: dict, boot_id: str, consent: bool, resolved: str,
          store) -> None:
    top = case.top
    state = {"kind": case.kind, "case": case.to_dict(), "boot_id": boot_id, "consent": consent,
             "outcome": case.outcome}
    if case.outcome == resolved:
        state.update(resolved=True, consent=False)      # the next request in this chat starts a new case
    elif earlier.get("cause") and any(h.cause == earlier["cause"] and h.score >= 40 for h in case.hypotheses):
        state.update({key: earlier.get(key) for key in ("cause", "failed_check", "action", "applied")})
    elif top is not None and top.score >= 40:
        state.update(cause=top.cause, failed_check=case.data.get("failed_check", ""), action=top.action or {},
                     applied=None)
    try:
        store.save(data_dir, conversation_id, state)
    except OSError as exc:
        logger.warning("Technician case not kept: %s", exc)


def _audit(context, case) -> None:
    """One essential audit row per case run: kind, outcome, cause, machine (no personal data, no log lines)."""
    top = case.top
    try:
        services: PermissionsSandbox = context.services
        services.audit.record(f"{AGENT}:technician", {"case": case.kind, "cause": top.cause if top else "",
                                                     "machine": case.target.get("label", "")},
                              "ok", case.outcome, context.conversation_id, context.user_id, agent=AGENT)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# The hooks sys_fix asks
# --------------------------------------------------------------------------- #

def _open_case(context) -> dict:
    from engine.domains.computing.sysadmin.technician import store

    services: SettingsView = context.services
    state = store.load(services.settings.paths.data_dir, context.conversation_id)
    return state if state.get("cause") and not state.get("resolved") else {}


def holds_root(context, arguments: dict | None = None) -> bool:
    """A chat with an open case: no fix with administrator rights runs (it is the owner's command), except the case's
    own proposed action when its kind is one the owner allowed (actions.ROOT_BY_OWNER)."""
    from engine.domains.computing.sysadmin.technician import actions

    try:
        case = _open_case(context)
    except Exception:
        return True                                      # unsure: never elevate
    if not case:
        return False
    proposed = case.get("action") or {}
    return not (arguments is not None and proposed.get("kind") in actions.ROOT_BY_OWNER
                and actions.matches(proposed, arguments))


def review(os_name: str, plan, arguments: dict):
    """The plan of a disk cleanup with the space it frees first (fix_plans.review); other plans as they are."""
    from engine.domains.computing.sysadmin.technician import fix_plans

    return fix_plans.review(os_name, plan, arguments)


def note_fix(context, arguments: dict, outcome: str, undo: str = "") -> str:
    """The case's kind when the fix was the open case's proposed action ("" otherwise)."""
    from engine.domains.computing.sysadmin.technician import store

    try:
        services: SettingsView = context.services
        return store.note_applied(services.settings.paths.data_dir, context.conversation_id, arguments, outcome,
                                  undo)
    except Exception as exc:
        logger.debug("Technician fix not noted: %s", exc)
        return ""
