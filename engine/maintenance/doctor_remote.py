"""
Doctor checks of what leaves this computer by the owner's choice (engine/maintenance/doctor.py runs them; the same
rules: nothing is installed or changed, no model is asked anything).

  telemetry_check   the OpenTelemetry export (telemetry.enabled): off, the SDK not installed, no or a refused
                    endpoint, or exporting (engine/core/telemetry.status)
  remote_model_checks  each remote_models endpoint: reachable with its model list (GET <base_url>/models, its
                    time), or why not (no address, a refused key, unreachable); nothing when remote_models is off
"""

from __future__ import annotations

from engine.core.i18n import msg
from engine.maintenance.doctor import INFO, OK, WARN, check
from engine.core.service_views import ModelAccess, SettingsView


# --------------------------------------------------------------------------- #
# Telemetry export
# --------------------------------------------------------------------------- #

def telemetry_check(services: SettingsView) -> dict:
    from engine.core import telemetry

    state = telemetry.status(services.settings)
    title = msg("Telemetry export")
    if state["state"] == telemetry.OFF:
        return check("telemetry", "system", INFO, title, msg("Off"))
    if state["state"] == telemetry.NOT_INSTALLED:
        return check("telemetry", "system", WARN, title,
                     msg("Not installed: the OpenTelemetry SDK is missing, nothing is exported"),
                     "pip install opentelemetry-sdk")
    if state["state"] == telemetry.NO_ENDPOINT:
        return check("telemetry", "system", WARN, title, msg("No collector address: nothing is exported"),
                     "telemetry.otlp_endpoint")
    if state["state"] == telemetry.BAD_ENDPOINT:
        return check("telemetry", "system", WARN, title,
                     msg("Collector address refused: {reason}", reason=state["detail"]), "telemetry.otlp_endpoint")
    return check("telemetry", "system", OK, title, msg("Exporting to {endpoint}", endpoint=state["detail"]))


# --------------------------------------------------------------------------- #
# Remote models
# --------------------------------------------------------------------------- #

async def remote_model_checks(services: ModelAccess) -> list[dict]:
    backend = getattr(services, "remote_models", None)
    if backend is None:
        return []
    rows = []
    for name in backend.endpoints:
        title = msg("Remote model endpoint {endpoint}", endpoint=name)
        result = await backend.probe(name)
        if result["ok"]:
            rows.append(check(f"remote_model_{name}", "system", OK, title,
                              msg("Reachable at {url}: {count} models ({ms} ms)", url=backend.base_url(name),
                                  count=result["models"], ms=result["ms"])))
        else:
            rows.append(check(f"remote_model_{name}", "system", WARN, title, result["error"],
                              f"PUT /api/models/remote/{name}/secret"))
    return rows


async def remote_checks(services: ModelAccess) -> list[dict]:
    """Every check of this module, in order."""
    return [telemetry_check(services), *await remote_model_checks(services)]


__all__ = ["remote_checks", "remote_model_checks", "telemetry_check"]
