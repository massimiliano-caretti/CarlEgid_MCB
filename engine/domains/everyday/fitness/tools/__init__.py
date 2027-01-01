"""
Tools of the "fitness" domain agent (engine/domains/everyday/fitness/agent.py; the computations are in engine/domains/everyday/fitness).

They exist only in the agent's runs, except fitness_calc, the quick calculator that stays in the main loop as a
keyword-only tool ("my 1RM from 100 kg x 5", "TDEE", "Wilks / DOTS / IPF GL", "body fat with the Navy method").
Every number they return is computed by code, never by the model; estimates are labelled as estimates.

  fitness_calc         1RM (Epley / Brzycki / RPE chart), load for reps @ RPE, energy and macros, body fat (US Navy,
                       Jackson-Pollock), BMI / FFMI, powerlifting points (Wilks, DOTS, IPF GL), heart-rate zones,
                       acute:chronic workload ratio (given loads, sRPE sessions, or the Garmin store)
  fitness_exercises    the exercise library (built-in + free-exercise-db / wger when the user put them here)
  fitness_programme    a periodised programme (Markdown; Excel and .ics in the chat's outputs folder on request)
  fitness_read_export  reads a workout export (Strong, Hevy, FitNotes, generic CSV, Garmin FIT) or an Apple Health
                       export.xml WITHOUT storing it: 1RM trend, PRs, weekly volume per muscle, chart
  fitness_log          the training log kept on this computer (per client: coach mode): add sets / measurements,
                       import an export, analyse, body trend, list clients
  fitness_technique    a training video: repetitions, depth, knee valgus, torso angle, bar path, bar speed
                       (MediaPipe Pose + OpenCV in the agent's Python, when installed)
  fitness_food         a packaged food by barcode from Open Food Facts (online, public data, declared)

Health data rule: the tools that read the user's body or training data mark the chat as holding health data
(engine/formats/health/privacy.py), so nothing derived from it leaves this computer without an explicit approval; owner-only.
"""

from __future__ import annotations

# Split by responsibility into: common, calc, endurance, exercises, food, log, programme, read_export, readiness,
# technique. Every name of the old module stays importable from here: its imports, then its definitions (re-
# exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "datetime": ("date", "datetime"),
    "pathlib": ("Path",),
    "engine.core.i18n": ("msg",),
    "engine.formats.health.privacy": ("mark_health_data",),
    "engine.tools.framework.base": ("PATH_SCOPE_READ", "ToolContext", "ToolResult"),
    "engine.domains.framework.domain_tool": ("DomainTool", "finish", "megabytes", "readable_file", "to_json"),
    "engine.domains.everyday.fitness.tool_schemas": (
        "CALC_DESCRIPTION", "CALC_KINDS", "CALC_OPERATIONS", "CALC_PROPERTIES", "ENDURANCE_DESCRIPTION",
        "ENDURANCE_OPERATIONS", "ENDURANCE_PROPERTIES", "EXERCISES_DESCRIPTION", "EXERCISES_SCHEMA",
        "FOOD_ANNOTATIONS", "FOOD_DESCRIPTION", "FOOD_SCHEMA", "LOG_ANNOTATIONS", "LOG_DESCRIPTION", "LOG_OPERATIONS",
        "LOG_PROPERTIES", "OFFLINE_READ", "PROGRAMME_ANNOTATIONS", "PROGRAMME_DESCRIPTION", "PROGRAMME_SCHEMA",
        "READ_EXPORT_DESCRIPTION", "READ_EXPORT_SCHEMA", "READINESS_DESCRIPTION", "READINESS_SCHEMA",
        "TECHNIQUE_DESCRIPTION", "TECHNIQUE_SCHEMA", "WRITES_CHART",
    ),
    "engine.tools.files.files": ("is_sensitive_path",),
    "engine.tools.media.subtitles": ("unique_output",),
    "engine.domains.everyday.fitness.tools.common": (
        "NOT_ADVICE", "_FitnessTool", "_analysis_text", "_chart", "_outputs", "_readable_file", "fitness_settings",
    ),
    "engine.domains.everyday.fitness.tools.calc": ("FitnessCalcTool",),
    "engine.domains.everyday.fitness.tools.endurance": ("FitnessEnduranceTool",),
    "engine.domains.everyday.fitness.tools.exercises": ("FitnessExercisesTool",),
    "engine.domains.everyday.fitness.tools.food": ("FitnessFoodTool", "OFF_URL", "USER_AGENT", "TRANSPORT"),
    "engine.domains.everyday.fitness.tools.log": ("FitnessLogTool",),
    "engine.domains.everyday.fitness.tools.programme": ("FitnessProgrammeTool",),
    "engine.domains.everyday.fitness.tools.read_export": ("FitnessReadExportTool",),
    "engine.domains.everyday.fitness.tools.readiness": ("FitnessReadinessTool",),
    "engine.domains.everyday.fitness.tools.technique": ("FitnessTechniqueTool", "HELPER", "POSE_MARKER", "_agent"),
}, modules=("asyncio", "json", "httpx"))
