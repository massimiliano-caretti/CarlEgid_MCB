"""
Where the technician meets the chat, through tools that already exist (no new tool, no schema change):

  run_case()          sys_hardware, in a sysadmin run whose request is a case (routing.case_for), runs the case:
                      the machine, the checks with their progress in the chat, the minimal capture only with the
                      owner's consent (the existing permission dialog), the ranked causes, the typed fix, and on a
                      later check of the same chat the verification. The case is kept (store.py) and audited.
  holds_root(...)     sys_fix asks it: while a chat has an open case, a fix that needs administrator rights is never
                      run (not even through pkexec): it is returned as the command for the owner, with why
  note_fix(...)       sys_fix tells it the case's proposed action ran (the next check verifies it)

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
MAX_OUTPUT = 16000


# --------------------------------------------------------------------------- #
# The case through sys_hardware
# --------------------------------------------------------------------------- #

def request_text(context) -> str:
    delegation = getattr(context, "delegation", None)
    return str(getattr(delegation, "request_text", "") or "")


async def run_case(arguments: dict, context, fs=None):
    """The case's ToolResult, or None when the request is not a case (sys_hardware then runs as before)."""
    from engine.domains.computing.sysadmin.technician import routing

    text = request_text(context)
    kind = routing.case_for(text, str(arguments.get("module") or ""))
    if not kind:
        return None
    from engine.domains.computing.sysadmin.main_tools import DATA_NOTE
    from engine.domains.computing.sysadmin.technician import host, probes, store, webcam, webcam_rules
    from engine.domains.computing.sysadmin.technician.evidence import INCONCLUSIVE, RESOLVED, Case
    from engine.tools.framework.base import ToolResult, truncate

    services: SettingsView = context.services
    data_dir = services.settings.paths.data_dir
    fs = fs or probes.Fs()
    await context.status(msg(T_MACHINE))
    profile = await asyncio.to_thread(host.profile, None, host._read, str(getattr(context, "client", "") or ""))
    case = Case(kind, target=profile.to_dict(), data={"request": text[:500]})
    earlier = store.load(data_dir, context.conversation_id)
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
        if earlier.get("boot_id") and earlier["boot_id"] != profile.boot_id:
            case.verification.append("the computer was restarted since the fix was proposed: the checks above are "
                                     "from after the restart (the fix was not run again)")
        if earlier.get("applied"):
            applied = earlier["applied"]
            case.verification.insert(0, f"fix run earlier in this chat: {applied.get('action')} "
                                        f"({applied.get('outcome')})")
    _keep(data_dir, context.conversation_id, case, earlier, profile.boot_id, consent, RESOLVED, store)
    _audit(context, case)
    return ToolResult(truncate(case.render() + "\n" + DATA_NOTE, MAX_OUTPUT))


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


def holds_root(context) -> bool:
    """A chat with an open case: no fix with administrator rights runs; it is the owner's command."""
    try:
        return bool(_open_case(context))
    except Exception:
        return True                                      # unsure: never elevate


def note_fix(context, arguments: dict, outcome: str) -> None:
    from engine.domains.computing.sysadmin.technician import store

    try:
        services: SettingsView = context.services
        store.note_applied(services.settings.paths.data_dir, context.conversation_id, arguments, outcome)
    except Exception as exc:
        logger.debug("Technician fix not noted: %s", exc)
