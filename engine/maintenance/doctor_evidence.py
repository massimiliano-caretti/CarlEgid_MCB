"""
How far each health check's evidence goes (F163 / E006): a switch on or a program found is not a proof that the part
works, so every check of `carlegid doctor` (Settings > Health) also carries a LEVEL:

  off           switched off in the settings
  configured    set up, but nothing shows it running (a connector not started, a channel not running)
  executed      it is running (a connection open, a channel at work): not a proof that its results are right
  checked       what the check read (files, programs, records, limits) was compared with its own threshold;
                nothing was asked to answer
  verified      the part was asked to answer now (a request, a port, a probe, a test start): its answer, or its
                silence, decides the status
  not_checked   the check itself could not run

A check may state its level (its "level" field); otherwise it is read from the check's id and its detail's
message key (the tables below, one place to keep in step with the checks), and is "checked" by default.
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import localization_fields, msg

OFF, CONFIGURED, EXECUTED, CHECKED, VERIFIED, NOT_CHECKED = (
    "off", "configured", "executed", "checked", "verified", "not_checked")
LEVELS = (OFF, CONFIGURED, EXECUTED, CHECKED, VERIFIED, NOT_CHECKED)

# The parts asked to answer now: the engine answering this request, Ollama's /api/version, the interface's port
VERIFIED_IDS = frozenset({"engine", "ollama", "port_engine", "port_interface"})
VERIFIED_PREFIXES = ("remote_model_",)                       # a probe of the remote endpoint (doctor_remote.py)
# Detail keys of a check that did not run (an error, nothing asked yet, nothing to check against)
NOT_CHECKED_PREFIXES = ("Not checked", "Not readable", "Not verified", "Not estimated",
                        "The model list cannot be read")
# Detail keys of a part switched off in the settings
OFF_KEYS = frozenset({"Off", "Domain agents are off"})
OFF_PREFIXES = ("Off (", "Turned off", "The sandbox is turned off")
MCP_TEST_START = ("Test start: {result}", "Test start failed: {error}")


def _detail_key(row: dict[str, Any]) -> str:
    return str(row.get("detail_key") or row.get("detail") or "")


def level_of(row: dict[str, Any]) -> str:
    """The check's level: its own when it gives one, else from its id and its detail's key (module docstring)."""
    own = row.get("level")
    if own in LEVELS:
        return own
    key, check_id = _detail_key(row), str(row.get("id") or "")
    if key.startswith(NOT_CHECKED_PREFIXES):
        return NOT_CHECKED
    if key in OFF_KEYS or key.startswith(OFF_PREFIXES):
        return OFF
    if check_id in VERIFIED_IDS or check_id.startswith(VERIFIED_PREFIXES):
        return VERIFIED
    if check_id.startswith("mcp_"):                           # a connector: test-started, running, or only set up
        if key in MCP_TEST_START:
            return VERIFIED
        state = str((row.get("detail_params") or {}).get("status") or "not started")
        return CONFIGURED if state == "not started" else EXECUTED
    if check_id.startswith("channel_") and not check_id.endswith("_notice") and row.get("status") == "ok":
        return EXECUTED                                       # a chat channel paired, on and running
    return CHECKED


def legend() -> list[dict[str, Any]]:
    """Every level with its short label and what it means, localizable (the interface shows the ones present)."""
    rows = (
        (OFF, msg("Switched off"), msg("switched off in the settings")),
        (CONFIGURED, msg("Configured"), msg("set up, but nothing shows it running")),
        (EXECUTED, msg("Executed"), msg("it is running: not a proof that its results are right")),
        (CHECKED, msg("Checked"), msg("what the check read was compared with its own threshold; nothing was asked "
                                      "to answer")),
        (VERIFIED, msg("Verified"), msg("the part was asked to answer now: its answer decides the status")),
        (NOT_CHECKED, msg("Not checked"), msg("the check itself could not run")),
    )
    return [{"level": level, "label": str(label), **localization_fields(label, "label_"), "meaning": str(meaning),
             **localization_fields(meaning, "meaning_")} for level, label, meaning in rows]


def evidence_summary(checks: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Sets every check's "level" (kept when the check gave its own) and returns the report's evidence fields: the
    count of each level present, in LEVELS order, and the legend of every level.
    """
    for row in checks:
        row["level"] = level_of(row)
    levels = {level: count for level in LEVELS if (count := sum(1 for row in checks if row["level"] == level))}
    return {"levels": levels, "evidence_levels": legend()}


__all__ = ["CHECKED", "CONFIGURED", "EXECUTED", "LEVELS", "NOT_CHECKED", "OFF", "VERIFIED", "evidence_summary",
           "legend", "level_of"]
