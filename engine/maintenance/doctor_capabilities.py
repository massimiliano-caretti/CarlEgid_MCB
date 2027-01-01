"""
Doctor checks of what the models and the agents can really do on this computer (engine/maintenance/doctor.py runs
them; the same deterministic rules: nothing is installed, downloaded or changed, no model is asked anything).

  model3d_check            the optional 3D programs (Blender, a slicer)
  precision_check          the precision of the configured chat models (engine/llm/residency/precision.py): a small
                           model at 4 bits or less with a higher-precision variant installed or fitting, Ollama's KV
                           cache below the small-model floor, and the ollama.precision_variant mode
  loaded_models_check      Ollama's limit of models loaded at once and where it comes from: the setting
                           ollama.max_loaded_models, detected (the Ollama server's environment) or Ollama's default
                           (engine/llm/residency/ollama_limits.py); an invalid setting is a warning.
                           model_limit_checks runs it, then precision_check and light_lane_check, after the Ollama
                           tuning row
  light_lane_check         server.light_lane_beside: mode, slots, the extra KV bytes of the parallel slot, fits yes/no
  agent_backends_check     the domain agents' optional backends (engine/domains/framework/capability_map.py)
  capability_checks        agent_backends_check, the fine-tuning feature's row (doctor_finetuning.py: its training
                           Python's packages), settings_check, desktop_helper_check, desktop_platform_check
  desktop_helper_check     only while desktop_agent is on: the desktop helper carlegid-deskd built and current, not
                           built (python scripts/install/build_deskd.py; the desktop tools keep today's path), or
                           built from an older source
  desktop_platform_check   only while desktop_agent is on: this desktop's capability matrix (DESK-15) in numbers and
                           the modes it offers
  settings_check           typos and wrong types in the free settings sections (integrations, calendar,
                           agent.specialists, mcp_servers): engine/core/settings/integration_sections.py
  mail_tls_checks          the mail account's TLS: certificates verified (system CAs / email.ca_file) or the ca_file
                           problem (engine/security/auth/mail_tls.py)
  channel_checks           the chat channels in use (paired and on, or holding an error): running, or the error they
                           recorded (docs/EXTENDING.md: a channel's failures are reported in its state, never raised);
                           a configured channel whose optional package is missing (msal for Teams) says what to install
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.maintenance.doctor import INFO, OK, WARN, check
from engine.maintenance.doctor_blockers import blocker_checks  # noqa: F401  (run_checks reads it from here)
from engine.maintenance.doctor_remote import remote_checks  # noqa: F401  (run_checks reads it from here)
from engine.maintenance.doctor_security import security_checks  # noqa: F401  (run_checks reads it from here)
from engine.core.service_views import MessagingChannels, ModelAccess, SettingsView


def model3d_check(services: SettingsView) -> dict:
    """The optional 3D programs: Blender (.blend files) and a slicer (G-code); reading and creating work without them."""
    from engine.formats.mesh3d.programs import find_blender, find_slicer

    settings = getattr(services.settings, "model3d", None)
    blender = find_blender(getattr(settings, "blender", "") or "")
    slicer = find_slicer(getattr(settings, "slicer", "") or "")
    detail = msg("Blender: {blender}; slicer: {slicer}", blender=blender or "not installed",
                 slicer=slicer[1] if slicer else "not installed")
    return check("model3d", "system", INFO if not (blender and slicer) else OK, msg("3D programs (optional)"), detail,
                 "" if blender else "blender (blender.org)")


async def precision_check(services: ModelAccess, installed: set[str]) -> dict:
    """One line per configured, installed chat model that the precision policy has something to say about."""
    from engine.llm.residency.precision import OFF, precision_mode, precision_state
    from engine.maintenance.doctor import _configured_models, _installed

    mode = precision_mode(services.settings)
    if mode == OFF:
        return check("precision", "system", INFO, msg("Model precision"), msg("Off (ollama.precision_variant: off)"))
    names = sorted({name for role, name in _configured_models(services.settings).items()
                    if role != "embedding" and _installed(name, installed)})
    notes, hints = [], []
    for name in names:
        state = await precision_state(services, name)
        if state.get("advice"):
            notes.append(state["advice"])
        if state.get("kv_below_floor"):
            notes.append(f"{name} is small and Ollama's KV cache is {state['ollama_kv_cache']}: a 4-bit cache adds "
                         f"its own errors (floor {state['kv_floor']}).")
            hints.append(f"OLLAMA_KV_CACHE_TYPE={state['kv_floor']}")
    if not notes:
        return check("precision", "system", OK, msg("Model precision"),
                     msg("Mode {mode}: nothing to improve for {models}", mode=mode, models=", ".join(names) or "-"))
    return check("precision", "system", WARN, msg("Model precision"),
                 msg("Mode {mode}: {notes}", mode=mode, notes=" ".join(notes)), "; ".join(dict.fromkeys(hints)))


def loaded_models_check(services: SettingsView) -> dict:
    """The limit of models Ollama keeps loaded at once that residency uses, with its source (setting / detected /
    default). A value of ollama.max_loaded_models that is not a positive integer is ignored, and said so."""
    from engine.llm.residency.ollama_limits import configured_limit, max_loaded_limit

    raw = getattr(services.settings.ollama, "max_loaded_models", None)
    limit, source = max_loaded_limit(raw)
    detail = msg("{limit} models at once (source: {source})", limit=limit, source=source)
    if raw not in (None, "") and configured_limit(raw) is None:
        return check("ollama_loaded_models", "system", WARN, msg("Ollama: models loaded at once"),
                     msg("ollama.max_loaded_models = {value} is not a positive integer: ignored. {detail}",
                         value=str(raw)[:40], detail=detail), "ollama.max_loaded_models: <positive integer or empty>")
    return check("ollama_loaded_models", "system", OK if source != "default" else INFO,
                 msg("Ollama: models loaded at once"), detail)


async def light_lane_check(services: ModelAccess) -> dict:
    """
    The light lane (server.light_lane_beside, engine/llm/residency/parallel_slot.lane_estimate): mode, slots, the extra
    KV the parallel slot costs (on Ollama a full num_ctx per slot: OLLAMA_NUM_PARALLEL=2 doubles the KV cache; with
    llama-server's llamacpp.kv_unified only the light reserve), and whether the model fits with it. Reads only.
    """
    from engine.llm.residency.parallel_slot import lane_estimate

    title = msg("Light lane")
    try:
        found = await lane_estimate(services)
    except Exception as exc:                           # noqa: BLE001  a diagnostic row, never a failure of the doctor
        return check("light_lane", "system", INFO, title, f"Not estimated: {str(exc)[:200]}")
    if found.mode != "slot":
        return check("light_lane", "system", INFO, title, found.describe())
    hint = "" if found.slots >= 2 else ("llamacpp.parallel: 2" if found.server == "llama-server"
                                        else "OLLAMA_NUM_PARALLEL=2 (Ollama's environment)")
    return check("light_lane", "system", WARN if found.fits is False else OK if found.slots >= 2 else INFO, title,
                 found.describe(), hint)


async def model_limit_checks(services: ModelAccess, installed: set[str]) -> list[dict]:
    """The rows after Ollama's tuning: the limit of loaded models, the models' precision, the light lane."""
    return [loaded_models_check(services), await precision_check(services, installed), await light_lane_check(services)]


async def agent_backends_check(services: SettingsView) -> dict:
    """The domain agents' optional backends: found (not exercised), missing, with what they limit."""
    from engine.domains.framework.capability_map import capability_report, summary_text
    from engine.domains.framework.registry import enabled

    if not enabled(services.settings):
        return check("agent_backends", "system", INFO, msg("Domain agents: optional backends"),
                     msg("Domain agents are off"))
    report: list[dict[str, Any]] = await asyncio.to_thread(capability_report, services.settings)
    required = [f"{row['agent']}: {', '.join(row['required_missing'])}" for row in report if row["required_missing"]]
    status = WARN if required else INFO if any(row["missing"] for row in report) else OK
    detail = summary_text(report)
    if required:
        detail = "Required and missing: " + "; ".join(required) + ". " + detail
    return check("agent_backends", "system", status, msg("Domain agents: optional backends"), detail,
                 "GET /api/system/agent-capabilities")


async def capability_checks(services: SettingsView) -> list[dict]:
    """The domain agents' optional backends, the fine-tuning feature, the settings (in this order); the desktop
    helper's row last, only while desktop_agent is on."""
    from engine.maintenance.doctor_finetuning import finetuning_check

    rows = [await agent_backends_check(services), await finetuning_check(services), settings_check(services)]
    helper = await asyncio.to_thread(desktop_helper_check, services)
    desktop = await asyncio.to_thread(desktop_platform_check, services) if helper else None
    return rows + ([helper] if helper else []) + ([desktop] if desktop else [])


def desktop_helper_check(services: SettingsView) -> dict | None:
    """carlegid-deskd (docs/DESKD.md): built and current, not built (the desktop tools keep today's path), or built
    from an older source / for another protocol. None while desktop_agent is off: no row, nothing imported."""
    if getattr(getattr(services.settings, "desktop_agent", None), "enabled", False) is not True:
        return None
    from engine.tools.desktop.deskd_build import status

    found = status()
    hint = "python scripts/install/build_deskd.py"
    if not found["built"]:
        return check("desktop_helper", "system", INFO, msg("Desktop agent"), msg("Not built yet"), hint)
    if not found["protocol_ok"] or not found["current"]:
        return check("desktop_helper", "system", WARN, msg("Desktop agent"),
                     msg("Built for another version of CarlEgid: rebuild it") + f" ({found['version'] or '?'})", hint)
    return check("desktop_helper", "system", OK, msg("Desktop agent"), msg("Ready") + f": {found['version']}", found["path"])


def desktop_platform_check(services: SettingsView) -> dict | None:
    """This desktop's capability matrix (DESK-15, engine/tools/desktop/platforms/): how many capabilities work, are
    not verified or are not here, and which modes it offers. Only while desktop_agent is on (None otherwise: no row,
    nothing imported). Read only: no portal is called, nothing is asked or installed."""
    if getattr(getattr(services.settings, "desktop_agent", None), "enabled", False) is not True:
        return None
    from engine.tools.desktop.platforms import choose
    from engine.tools.desktop.platforms.matrix import ABSENT, CONFIRMED, NOT_VERIFIED

    matrix = choose.current()
    states = list(matrix.states().values())
    detail = msg("{platform}: {working} capabilities work, {unverified} not verified, {absent} not here; {offered} of "
                 "4 modes offered", platform=matrix.label, working=sum(state in CONFIRMED for state in states),
                 unverified=states.count(NOT_VERIFIED), absent=states.count(ABSENT), offered=len(matrix.offered()))
    return check("desktop_platform", "system", INFO if NOT_VERIFIED in states else OK,
                 msg("Desktop: what this computer allows"), detail, "python -m engine.tools.desktop.platforms")


def settings_check(services: SettingsView) -> dict:
    """The free settings sections (integrations, calendar, agent.specialists, mcp_servers): unknown names / keys
    with the nearest valid key and wrong types (engine/core/settings/integration_sections.py; keys, never values);
    an unknown features profile or feature name (engine/app/features.py); the local overlay's keys this version
    does not know, ignored at load (config_files.without_unknown)."""
    from engine.core.features import problems as feature_problems
    from engine.core.settings.config_files import IGNORED_LOCAL_KEYS
    from engine.core.settings.integration_sections import config_problems

    problems = config_problems(services.settings) + feature_problems(services.settings)
    if IGNORED_LOCAL_KEYS:
        problems.append(msg("settings.local.yaml: unknown to this version, ignored: {keys}", keys=", ".join(IGNORED_LOCAL_KEYS)))
    if not problems:
        return check("settings", "system", OK, msg("Settings"), msg("no problem"))
    return check("settings", "system", WARN, msg("Settings"), "; ".join(problems),
                 "config/settings.yaml or config/settings.local.yaml")


def integration_checks(services: MessagingChannels) -> list[dict]:
    """The chat channels' rows, the mail account's TLS and OAuth sign-in, then the native connectors' (connectors/hub.py)."""
    return channel_checks(services) + mail_tls_checks(services) + mail_oauth_checks(services) + connector_checks(services)


def mail_tls_checks(services: SettingsView) -> list[dict]:
    """One row when a mail account is configured: its certificates verified (system CAs or email.ca_file), or the
    ca_file problem. No CarlEgid mail path connects in plain text (engine/security/auth/mail_tls.py)."""
    from engine.security.auth import mail_tls

    email_settings = getattr(getattr(services, "settings", None), "email", None)
    if email_settings is None or not (getattr(email_settings, "username", "") or getattr(email_settings, "address", "")):
        return []
    state, detail = mail_tls.status(email_settings)
    level = OK if state in ("verified", "custom_ca") and "unknown smtp_security" not in detail else WARN
    return [check("mail_tls", "connectors", level, msg("Mail account TLS"), detail, "config/settings.yaml email.ca_file")]


MAIL_OAUTH_STATES = {
    "signed_in": (OK, "signed in"),
    "missing": (WARN, "not signed in: Settings > Integrations > Mail account sign-in"),
    "expired": (WARN, "the sign-in expired or was revoked (the refresh was refused): sign in again"),
    "mismatch": (WARN, "the sign-in was made for another provider or tenant: sign in again"),
}


def mail_oauth_checks(services: SettingsView) -> list[dict]:
    """One row when the mail account signs in with OAuth2 (email.auth: oauth2); none with a password (as before)."""
    from engine.security.auth import mail_oauth

    settings = getattr(services, "settings", None)
    email_settings = getattr(settings, "email", None)
    if email_settings is None or not mail_oauth.uses_oauth(email_settings):
        return []
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    status = mail_oauth.keeper(Path(data_dir) / "secrets" if data_dir else None).status(email_settings)
    level, text = MAIL_OAUTH_STATES.get(status["state"], (WARN, str(status.get("problem") or status["state"])))
    who = " ".join(part for part in (status.get("label"), status.get("account")) if part) or "OAuth2"
    return [check("mail_oauth", "connectors", level, msg("Mail account (OAuth2)"),
                  msg("{status}: {error}", status=who, error=text), "config/settings.yaml email.auth")]


def connector_checks(services: SettingsView) -> list[dict]:
    """One row per native connector turned on (none configured: no row, nothing imported)."""
    settings = getattr(services, "settings", None)
    integrations = getattr(settings, "integrations", None) or {}
    if not ((integrations.get("connectors") or {}).get("services") if isinstance(integrations, dict) else None):
        return []
    from engine.integrations.connectors.hub import connector_rows

    levels = {"ok": OK, "warn": WARN, "info": INFO}
    return [check(f"connector_{name}", "connectors", levels[level], msg("Connectors"),
                  msg("{status}: {error}", status=label, error=detail))
            for name, level, label, detail in connector_rows(settings)]


# A channel the owner configured whose optional package or program is missing: what to install (never installed)
UNAVAILABLE_HINTS = {
    "msal_missing": lambda: msg("the msal package is missing: install it in CarlEgid's environment (pip install msal) "
                                "and restart CarlEgid."),
    "websockets_missing": lambda: msg("the websockets package is missing: install it in CarlEgid's environment "
                                      "(pip install websockets) and restart CarlEgid."),
    "signal_cli_missing": lambda: msg("signal-cli is not installed (https://github.com/AsamK/signal-cli)."),
}


def channel_checks(services: MessagingChannels) -> list[dict]:
    """One row per chat channel in use (paired and switched on, or holding an error); none when no channel is used.
    The error left by a channel that is off is shown as information: it may say why, but nothing is failing today."""
    manager = getattr(services, "channels", None)
    if manager is None:
        return []
    rows = []
    for status in manager.statuses():
        if not status.get("allowed"):
            continue
        error, label = str(status.get("last_error") or ""), str(status.get("label") or status.get("name"))
        active = bool(status.get("enabled") and status.get("paired"))
        missing = UNAVAILABLE_HINTS.get(str(status.get("unavailable_reason") or ""))
        if status.get("configured") and not status.get("available") and missing is not None:
            rows.append(check(f"channel_{status.get('name')}", "connectors", WARN, msg("Chat channels"),
                              msg("{status}: {error}", status=label, error=missing())))
            continue
        if active and status.get("doctor_notice"):
            rows.append(check(f"channel_{status.get('name')}_notice", "connectors", INFO, msg("Chat channels"),
                              msg("{status}: {error}", status=label, error=status["doctor_notice"])))
        if error:
            level, detail = WARN if active else INFO, msg("{status}: {error}", status=label, error=error[:200])
        elif active and status.get("running"):
            level, detail = OK, msg("{status}: {error}", status=label, error=msg("The channel is active."))
        elif active:
            level, detail = WARN, msg("{status}: {error}", status=label,
                                      error=msg("The channel is not running (it starts with the engine)."))
        else:
            continue
        rows.append(check(f"channel_{status.get('name')}", "connectors", level, msg("Chat channels"), detail))
    return rows
