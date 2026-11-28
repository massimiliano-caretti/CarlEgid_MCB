"""Shared helpers of the home-safety tools: the owner check, the monitor of this engine, the lines of the output."""

from __future__ import annotations

from datetime import datetime

from engine.assistant.home_safety import monitor
from engine.core.service_views import MediaBackends
from engine.core.service_views import SettingsView
from engine.tools.framework.base import ToolContext

GROUP = "home_safety"
OWNER_ONLY = "home safety is reserved to the owner of this computer"
OFF = "home safety is off (home_safety.enabled in config/settings.yaml)"


def owner_refusal(context: ToolContext) -> str | None:
    """Why this turn may not use home safety (None = the owner's own turn)."""
    from engine.security.auth.access_policy import user_is_owner

    users = getattr(context.services, "users", None)
    user = users.get(context.user_id) if users is not None and context.user_id else None
    if getattr(context, "restricted", False) or not user_is_owner(user):
        return OWNER_ONLY
    return None


def settings_of(context: ToolContext):
    services: SettingsView = context.services          # only the settings (engine/core/service_views.py)
    return services.settings


def monitor_of(context: ToolContext) -> monitor.Monitor:
    return monitor.monitor_for(settings_of(context).paths.data_dir)


def follow_streams(services: MediaBackends, armed: bool) -> None:
    """The skeleton streams (HS2) follow the armed state: the webcam's started or stopped; disarmed, all stopped."""
    if not monitor.enabled(services.settings):
        return
    from engine.assistant.home_safety import pose_streams

    if armed:
        pose_streams.sync_webcam(services)
    else:
        pose_streams.stop_all()


def when(at) -> str:
    try:
        return datetime.fromtimestamp(float(at)).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return "?"


def event_line(row: dict) -> str:
    """One logged decision in one line: time, decision, kind, scores, reason, alert."""
    signal = row.get("signal") or {}
    parts = [when(row.get("at")), str(row.get("decision") or "?")]
    if signal:
        score = f"{signal.get('source')}:{signal.get('kind')} score {signal.get('score')}"
        if "raw_score" in signal:
            score += f" (raw {signal['raw_score']}, media)"
        parts.append(score)
    for key in ("reason", "by", "alert", "verdict", "latency_ms", "error"):
        if row.get(key):
            parts.append(f"{key} {row[key]}")
    if row.get("with"):
        parts.append("with " + ", ".join(row["with"]))
    if row.get("silent"):
        parts.append("silent")
    return " · ".join(parts)


def status_text(status: dict) -> str:
    lines = [f"Home safety: {'ARMED' if status['armed'] else 'disarmed'}"
             + (", the home empty (away)" if status.get("away") else "")
             + (f" (since {when(status['changed_at'])}, by {status['by']})" if status.get("changed_at") else "")]
    for sense in status["senses"]:
        if not sense["built"]:
            lines.append(f"- sense {sense['name']}: not built yet ({sense['item']})")
            continue
        state = "ready" if sense["ready"] else "on, needs " + ", ".join(sense["needs"]) if sense["on"] else "off"
        lines.append(f"- sense {sense['name']} ({sense['setting']}): {state}")
        lines += [f"  skeleton stream {item['camera']}: {item['state']}, {item['frames']} frames "
                  f"({item['with_person']} with a person), {item['fps']:g} fps {item['model']}"
                  + (f", {item['last_error']}" if item.get("last_error") else "") for item in sense.get("streams", [])]
    for path in status["alert_paths"]:
        lines.append(f"- alert path {path['name']} ({path['setting']}): {'on' if path['on'] else 'off'}, "
                     f"{path['status']}")
    counts = ", ".join(f"{key} {value}" for key, value in status["last_day"].items()) or "none"
    lines.append(f"Decisions in the last 24 h: {counts}")
    lines += ["Last:"] + [f"  {event_line(row)}" for row in status["last"]] if status["last"] else []
    lines.append(status["disclaimer"])
    return "\n".join(lines)
