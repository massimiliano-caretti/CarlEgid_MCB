"""Helpers shared by the tools."""

from __future__ import annotations

from pathlib import Path


from engine.formats.health.privacy import mark_health_data
from engine.tools.framework.base import ToolContext
from engine.domains.framework.domain_tool import DomainTool, megabytes, readable_file
from engine.tools.media.subtitles import unique_output
from engine.core.service_views import SettingsView


NOT_ADVICE = ("Estimates computed by CarlEgid: general fitness information, not medical advice. With pain, injuries, "
              "pregnancy, heart conditions or when starting out after 50, see a doctor or physiotherapist first.")


def fitness_settings(settings):
    from engine.core.settings import FitnessSettings

    return getattr(settings, "fitness", None) or FitnessSettings()


def _outputs(context: ToolContext) -> Path:
    return context.workspace / "outputs"


def _readable_file(raw: str, context: ToolContext) -> Path:
    services: SettingsView = context.services
    return readable_file(raw, context, max_bytes=megabytes(fitness_settings(services.settings).max_file_mb),
                         too_large="{name} is larger than fitness.max_file_mb")


class _FitnessTool(DomainTool):
    group = "health"
    owner_only = True

    def mark(self, context: ToolContext) -> None:
        mark_health_data(context, source="fitness data")


# --------------------------------------------------------------------------- #
# Exports and the training log
# --------------------------------------------------------------------------- #

def _analysis_text(result: dict, max_exercises: int = 12) -> str:
    lines = [f"{result['sets']} sets analysed. {result['estimate']}."]
    ranked = sorted(result["exercises"].items(), key=lambda item: -item[1]["sessions"])[:max_exercises]
    for name, data in ranked:
        prs = ", ".join(f"{p['date']} ({'+'.join(p['kinds'])})" for p in data["prs"][-5:]) or "none after the first"
        nxt = data["next_session"]
        lines.append(f"- {name}: {data['sessions']} sessions {data['first']}..{data['last']}; best e1RM "
                     f"{data['best_e1rm_kg']} kg; heaviest {data['heaviest_kg']:g} kg; last e1RM "
                     f"{data['last_e1rm_epley_kg']} (Epley) / {data['last_e1rm_brzycki_kg']} (Brzycki); PRs: {prs}; "
                     f"next: {nxt['load']:g} kg x {nxt['reps']} @ RPE {nxt['rpe']:g} ({nxt['percent_1rm']}% of e1RM)")
    weeks = list(result["weeks"].items())[-6:]
    if weeks:
        lines.append("Weekly volume (hard sets per muscle: primary 1, secondary 0.5):")
        for week, data in weeks:
            muscles = ", ".join(f"{m} {v:g}" for m, v in data["muscles"].items())
            lines.append(f"- {week}: {data['sets']} sets, {data['tonnage_kg']:g} kg tonnage; {muscles}")
    if result["unmapped_exercises"]:
        lines.append("Not in the exercise library (no muscle volume): " + ", ".join(result["unmapped_exercises"][:20]))
    return "\n".join(lines)


def _chart(result: dict, only: list[str] | None, context: ToolContext, stem: str) -> Path | None:
    from engine.domains.everyday.fitness.log import chart

    exercises = result["exercises"]
    names = [n for n in exercises if not only or n.lower() in {o.lower() for o in only}
             or any(o.lower() in n.lower() for o in only)]
    names = sorted(names, key=lambda n: -exercises[n]["sessions"])[:6]
    series = {n: exercises[n]["trend"] for n in names if len(exercises[n]["trend"]) >= 2}
    if not series:
        return None
    return chart(series, unique_output(_outputs(context), stem, ".png"))
