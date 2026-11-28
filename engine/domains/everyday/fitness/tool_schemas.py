"""
The model-facing definitions of the Fitness tools (engine/domains/everyday/fitness/tools/): descriptions, input
schemas, operation catalogues (engine/tools/framework/operations.py; the tools are FLAT: each kind's / action's
arguments are first-level properties, the spec names the ones it needs) and annotations. Every statement here is
checked against the code of tools.py and of the modules it calls (strength, nutrition, body, points, load, exercises,
programme, imports, log, pose, endurance).
"""

from __future__ import annotations

from engine.domains.everyday.fitness.body import JP7_SITES
from engine.domains.everyday.fitness.exercises import EQUIPMENT, LEVELS, MUSCLES
from engine.domains.everyday.fitness.nutrition import ACTIVITY, GOALS
from engine.domains.everyday.fitness.pose import REP_RULES
from engine.domains.everyday.fitness.programme import GOALS as PROGRAMME_GOALS
from engine.domains.everyday.fitness.programme import PERIODISATIONS
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

DATE = {"type": "string", "format": "date"}
OFFLINE_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


def _object(properties: dict | None = None, required: tuple[str, ...] = ()) -> dict:
    schema: dict = {"type": "object", "properties": dict(properties or {})}
    if required:
        schema["required"] = list(required)
    return schema


def _pick(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = ()) -> dict:
    return _object({name: properties[name] for name in names}, required)


# --------------------------------------------------------------------------- fitness_calc
CALC_KINDS = ("one_rm", "rpe_load", "energy", "body_fat_navy", "body_fat_skinfolds", "bmi", "points", "hr_zones",
              "acwr")
SEX = {"type": "string", "enum": ["male", "female"], "description": "male or female (the published formulas have one "
                                                                   "set of coefficients each)"}
RPE = {"type": "number", "minimum": 6.5, "maximum": 10, "multipleOf": 0.5,
       "description": "RPE 6.5-10 in half points (RPE chart, 1-12 reps); or give rir"}
RIR = {"type": "number", "minimum": 0, "maximum": 3.5, "multipleOf": 0.5,
       "description": "Repetitions in reserve (RPE = 10 - RIR), used when rpe is not given"}
CALC_PROPERTIES = {
    "kind": {"type": "string", "enum": list(CALC_KINDS),
             "description": "The calculation (each kind's arguments: find_tools 'fitness_calc <kind>')"},
    "weight": {"type": "number", "exclusiveMinimum": 0,
               "description": "one_rm: load lifted (any unit; the results are in the same unit)"},
    "reps": {"type": "integer", "minimum": 1, "description": "one_rm: repetitions done; rpe_load: target "
                                                            "repetitions (1-12, the RPE chart's range)"},
    "formula": {"type": "string", "enum": ["epley", "brzycki"],
                "description": "Accepted but not needed: one_rm reports Epley and Brzycki (under 37 reps) both"},
    "rpe": RPE,
    "rir": RIR,
    "e1rm": {"type": "number", "exclusiveMinimum": 0, "description": "rpe_load: estimated 1RM in kg"},
    "weight_kg": {"type": "number", "exclusiveMinimum": 0, "description": "Body weight in kg (energy, bmi)"},
    "height_cm": {"type": "number", "exclusiveMinimum": 0, "description": "Height in cm"},
    "age": {"type": "number", "exclusiveMinimum": 0, "description": "Age in years"},
    "sex": SEX,
    "activity": {"type": "string", "enum": list(ACTIVITY), "default": "moderate",
                 "description": "energy: activity factor (sedentary 1.2, light 1.375, moderate 1.55, active 1.725, "
                                "very_active 1.9)"},
    "goal": {"type": "string", "enum": list(GOALS), "default": "maintain",
             "description": "energy: maintain, cut (deficit), bulk (surplus), recomp (maintenance, more protein)"},
    "body_fat_percent": {"type": "number", "minimum": 0,
                         "description": "Body fat %: energy uses Katch-McArdle with it (no sex / age needed; the "
                                        "tool refuses values outside 2-70); bmi adds lean mass and FFMI; 0 = not "
                                        "given"},
    "meals": {"type": "integer", "default": 0,
              "description": "energy: meals per day for a per-meal split (0 or less = no split)"},
    "change_percent": {"type": "number",
                       "description": "energy: calorie change from maintenance in % (cut -20, bulk +10 when "
                                      "omitted; a cut's positive value is taken as a deficit; limited to -25 / +20)"},
    "neck_cm": {"type": "number", "exclusiveMinimum": 0, "description": "body_fat_navy: neck circumference, cm"},
    "waist_cm": {"type": "number", "exclusiveMinimum": 0, "description": "body_fat_navy: waist circumference, cm"},
    "hip_cm": {"type": "number",
               "description": "body_fat_navy: hip circumference, cm (women: needed, positive; men: not used)"},
    "skinfolds_mm": {
        "type": "object", "properties": {site: {"type": "number", "exclusiveMinimum": 0, "description": f"{site} "
                                                "skinfold, mm"} for site in JP7_SITES},
        "description": "body_fat_skinfolds: skinfolds in mm by site; the 3 sites (men chest, abdomen, thigh; women "
                       "triceps, suprailiac, thigh) or all 7 (the 7-site formula)"},
    "total_kg": {"type": "number", "exclusiveMinimum": 0, "description": "points: lifted total (or bench) in kg"},
    "bodyweight_kg": {"type": "number", "exclusiveMinimum": 0, "description": "points: lifter's body weight in kg"},
    "equipment": {"type": "string", "enum": ["classic", "equipped"], "default": "classic",
                  "description": "points (IPF GL): classic (raw) or equipped"},
    "event": {"type": "string", "enum": ["powerlifting", "bench"], "default": "powerlifting",
              "description": "points (IPF GL): powerlifting total or bench press only"},
    "max_hr": {"type": "number", "exclusiveMinimum": 0,
               "description": "hr_zones: measured maximum heart rate, bpm (omitted: Tanaka 208 - 0.7 x age)"},
    "resting_hr": {"type": "number", "minimum": 25,
                   "description": "hr_zones: resting heart rate, bpm (zones by heart-rate reserve, Karvonen)"},
    "loads": {"type": "array", "description": "acwr: daily loads (any unit, e.g. TRIMP); days missing count 0",
              "items": _object({"date": {**DATE, "description": "Day, YYYY-MM-DD"},
                                "load": {"type": "number", "description": "Load of that day"}}, ("date", "load"))},
    "sessions": {"type": "array", "description": "acwr: sessions for sRPE loads (minutes x session RPE)",
                 "items": _object({"date": {**DATE, "description": "Day, YYYY-MM-DD"},
                                   "minutes": {"type": "number", "minimum": 0, "description": "Duration, minutes"},
                                   "rpe": {"type": "number", "minimum": 0, "maximum": 10,
                                           "description": "Session RPE 0-10"}},
                                  ("date", "minutes", "rpe"))},
    "source": {"type": "string", "enum": ["given", "garmin"], "default": "given",
               "description": "acwr: given (loads or sessions) or garmin (daily Banister TRIMP of the last 42 days "
                              "from the Garmin agent's local store)"},
}
CALC_OPERATIONS = {
    "one_rm": OperationSpec("Estimated 1RM from a set: Epley, Brzycki, and the RPE chart when rpe / rir is given",
                            _pick(CALC_PROPERTIES, ("weight", "reps", "rpe", "rir", "formula"), ("weight", "reps"))),
    "rpe_load": OperationSpec("Load for reps @ RPE from an estimated 1RM (RPE chart), rounded to the plate increment "
                              "of the setting fitness.plate_increment_kg; needs rpe or rir",
                              _object({**_pick(CALC_PROPERTIES, ("e1rm", "rpe", "rir"))["properties"],
                                       "reps": {**CALC_PROPERTIES["reps"], "maximum": 12}}, ("e1rm", "reps"))),
    "energy": OperationSpec("BMR (Mifflin-St Jeor, or Katch-McArdle with body fat), TDEE, calorie target of the goal "
                            "and macros; Mifflin-St Jeor needs height_cm, age and sex",
                            _pick(CALC_PROPERTIES, ("weight_kg", "height_cm", "age", "sex", "body_fat_percent",
                                                    "activity", "goal", "change_percent", "meals"), ("weight_kg",))),
    "body_fat_navy": OperationSpec("Body fat % by the US Navy circumference method (women need hip_cm)",
                                   _pick(CALC_PROPERTIES, ("sex", "height_cm", "neck_cm", "waist_cm", "hip_cm"),
                                         ("sex", "height_cm", "neck_cm", "waist_cm"))),
    "body_fat_skinfolds": OperationSpec("Body fat % by Jackson-Pollock 3 or 7 skinfolds + Siri",
                                        _pick(CALC_PROPERTIES, ("sex", "age", "skinfolds_mm"),
                                              ("sex", "age", "skinfolds_mm"))),
    "bmi": OperationSpec("BMI; with body_fat_percent also lean mass, FFMI and normalised FFMI",
                         _pick(CALC_PROPERTIES, ("weight_kg", "height_cm", "body_fat_percent"),
                               ("weight_kg", "height_cm"))),
    "points": OperationSpec("Wilks (original), DOTS and IPF GL points of a total",
                            _pick(CALC_PROPERTIES, ("total_kg", "bodyweight_kg", "sex", "equipment", "event"),
                                  ("total_kg", "bodyweight_kg", "sex"))),
    "hr_zones": OperationSpec("Five heart-rate zones from max_hr (or age) and optionally resting_hr",
                              _pick(CALC_PROPERTIES, ("max_hr", "age", "resting_hr"))),
    "acwr": OperationSpec("Acute:chronic workload ratio (7:28 rolling and EWMA) from loads, sessions or the Garmin "
                          "store", _pick(CALC_PROPERTIES, ("loads", "sessions", "source"))),
}
CALC_DESCRIPTION = (
    "Fitness calculator computed by CarlEgid's code from published formulas (estimates, not medical advice): kind "
    "one_rm (Epley / Brzycki / RPE chart), rpe_load (load for reps @ RPE), energy (BMR, TDEE, calorie target, "
    "macros), body_fat_navy, body_fat_skinfolds (Jackson-Pollock), bmi (+ FFMI), points (Wilks, DOTS, IPF GL), "
    "hr_zones, acwr (acute:chronic workload ratio from given loads, sRPE sessions or the Garmin agent's local "
    "store). Each kind's arguments: find_tools 'fitness_calc <kind>'. Running plans and race predictions: "
    "fitness_endurance; a logged training history: fitness_log. Returns the numbers as JSON; "
    "offline, writes nothing.")

# --------------------------------------------------------------------------- fitness_exercises
EXERCISES_DESCRIPTION = (
    "Searches the exercise library: CarlEgid's built-in exercises plus free-exercise-db / wger data when the user "
    "put those files on this computer (settings fitness.exercise_db_path / wger_data_path; never downloaded). "
    "Filters by words of the name, muscle, available equipment and level; or returns one exercise's details "
    "(muscles, equipment, cues, instructions) by name. For a whole programme use fitness_programme. Offline, "
    "read-only.")
EXERCISES_SCHEMA = _object({
    "query": {"type": "string", "description": "Words of the exercise name (English or Italian)"},
    "muscle": {"type": "string", "description": f"A muscle: {', '.join(MUSCLES)} (common anatomical names are "
                                                "mapped to these)"},
    "equipment": {"type": "array", "items": {"type": "string"},
                  "description": f"Equipment available ({', '.join(EQUIPMENT)}); bodyweight exercises always fit"},
    "level": {"type": "string", "enum": list(LEVELS),
              "description": "Highest level wanted (exercises above it are left out)"},
    "name": {"type": "string", "description": "One exercise's details by key or name (the search arguments are then "
                                              "ignored)"},
    "limit": {"type": "integer", "default": 15, "description": "Maximum results (0: 15; below 1: 1)"},
})

# --------------------------------------------------------------------------- fitness_programme
PROGRAMME_DESCRIPTION = (
    "Builds a periodised strength-training programme computed by CarlEgid's code (a template: split by days per "
    "week, weekly hard sets per muscle by goal and level, reps and RPE / RIR, deload weeks) from the exercise "
    "library and the equipment available. Returns the programme as Markdown; with export it also writes NEW files "
    "in the chat's outputs folder: an Excel workbook (uses openpyxl when installed; availability: see doctor) and / "
    "or an .ics calendar with one 60-minute event per session. Running plans: fitness_endurance; single exercises: "
    "fitness_exercises. Offline; general fitness information, not medical advice.")
PROGRAMME_SCHEMA = _object({
    "goal": {"type": "string", "enum": list(PROGRAMME_GOALS), "default": "hypertrophy", "description": "Training goal"},
    "level": {"type": "string", "enum": list(LEVELS), "default": "beginner", "description": "Training experience"},
    "days": {"type": "integer", "anyOf": [{"const": 0}, {"minimum": 2, "maximum": 6}], "default": 3,
             "description": "Training days per week, 2-6 (0: 3)"},
    "weeks": {"type": "integer", "anyOf": [{"const": 0}, {"minimum": 1, "maximum": 52}], "default": 8,
              "description": "Programme length, weeks, 1-52 (0: 8)"},
    "equipment": {"type": "array", "items": {"type": "string"}, "default": ["gym"],
                  "description": "'gym', 'home' (bodyweight, dumbbell, bands, pull-up bar) or items "
                                 f"({', '.join(EQUIPMENT)})"},
    "periodisation": {"type": "string", "enum": list(PERIODISATIONS),
                      "description": "Omitted: linear (beginner), undulating (intermediate), block (advanced)"},
    "deload_every": {"type": "integer", "minimum": 0,
                     "description": "A deload week every N weeks (0 = none; omitted: 6 / 5 / 4 weeks by level; "
                                    "programmes under 3 weeks have none)"},
    "export": {"type": "array", "items": {"type": "string", "enum": ["xlsx", "ics"]},
               "description": "Files to write in the chat's outputs folder"},
    "start_date": {**DATE, "description": "ics: sessions start from the first Monday on or after this day, YYYY-MM-DD "
                                          "(omitted: today)"},
    "weekdays": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 6},
                 "description": "ics: one weekday per training day (0 = Monday ... 6 = Sunday); omitted: a spread "
                                "per number of days"},
    "hour": {"type": "integer", "minimum": 0, "maximum": 23, "default": 18,
             "description": "ics: start hour of the sessions (local time)"},
})
PROGRAMME_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

# --------------------------------------------------------------------------- shared by read_export / log
ANALYSIS_PROPERTIES = {
    "exercises": {"type": "array", "items": {"type": "string"},
                  "description": "Only these exercises (a name, or words contained in the name)"},
    "target_reps": {"type": "integer", "default": 5,
                    "description": "Reps of the next-session load suggestion (clamped to 1-12; 0: 5)"},
    "target_rpe": {"type": "number", "anyOf": [{"const": 0}, {"minimum": 6.5, "maximum": 10, "multipleOf": 0.5}],
                   "default": 8, "description": "RPE of the next-session load suggestion, 6.5-10 in half points "
                                               "(0: 8)"},
    "chart": {"type": "boolean", "default": True,
              "description": "Draw a PNG of the e1RM trend (up to 6 exercises) in the chat's outputs folder"},
}
UNIT = {"type": "string", "enum": ["kg", "lb"],
        "description": "Weight unit of an export that does not state it (omitted: the setting fitness.units)"}

# --------------------------------------------------------------------------- fitness_read_export
READ_EXPORT_DESCRIPTION = (
    "Reads one workout export WITHOUT storing it: Strong / Hevy / FitNotes / generic CSV or a Garmin strength .fit "
    "-> per exercise the e1RM trend (Epley; estimates), PRs, next-session load, weekly volume per muscle and an "
    "e1RM chart PNG in the chat's outputs folder; an Apple Health export.xml (streamed) -> daily values of the chosen "
    "record types and the workouts. To keep the sets in the training log use fitness_log action=import. Offline; "
    "files up to the setting fitness.max_file_mb.")
READ_EXPORT_SCHEMA = _object({
    "path": {"type": "string", "description": "The export: .csv / .txt / .tsv, .fit, or Apple Health export.xml"},
    "format": {"type": "string", "enum": ["auto", "strong", "hevy", "fitnotes", "generic", "fit", "apple_health"],
               "default": "auto", "description": "File format (auto: from the extension and the CSV header; an .xml "
                                                 "file is read as Apple Health)"},
    "unit": UNIT,
    **ANALYSIS_PROPERTIES,
    "types": {"type": "array", "items": {"type": "string"},
              "description": "Apple Health: record types, short (BodyMass, StepCount, RestingHeartRate...) or full "
                             "HKQuantityTypeIdentifier names; omitted: a built-in set of 17 body / activity / diet "
                             "types"},
    "start": {**DATE, "description": "Apple Health: first day, YYYY-MM-DD"},
    "end": {**DATE, "description": "Apple Health: last day, YYYY-MM-DD"},
}, ("path",))
WRITES_CHART = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

# --------------------------------------------------------------------------- fitness_log
SET_ROW = _object({
    "date": {**DATE, "description": "Day of the set, YYYY-MM-DD (omitted: today)"},
    "exercise": {"type": "string", "description": "Exercise name"},
    "weight_kg": {"type": "number", "description": "Load in kg"},
    "reps": {"type": "integer", "description": "Repetitions"},
    "rpe": {"type": "number", "description": "RPE of the set"},
    "set_index": {"type": "integer", "description": "Set number within the session"},
}, ("exercise",))
MEASUREMENT = {
    "type": "object", "additionalProperties": True,
    "properties": {"date": {**DATE, "description": "Day, YYYY-MM-DD (omitted: today)"},
                   "weight_kg": {"type": "number", "description": "Body weight, kg"},
                   "waist_cm": {"type": "number", "description": "Waist, cm"},
                   "body_fat_percent": {"type": "number", "description": "Body fat, %"}},
    "description": "add_body: one day's measurements; any other numeric key (e.g. hip_cm) is stored too; at least "
                   "one number"}
LOG_PROPERTIES = {
    "action": {"type": "string", "enum": ["add_sets", "add_body", "import", "analyse", "body_trend", "clients"],
               "description": "What to do (each action's arguments: find_tools 'fitness_log <action>')"},
    "client": {"type": "string", "default": "me",
               "description": "Whose log: 'me' or a client's name (coach mode; letters, digits, spaces, dots, "
                              "dashes, up to 60)"},
    "client_consent": {"type": "boolean", "default": False,
                       "description": "true only after the user confirmed the client agreed: needed to create a new "
                                      "client's log"},
    "sets": {"type": "array", "items": SET_ROW,
             "description": "add_sets: the sets (one already in the log, same day / exercise / set / weight / reps, "
                            "is skipped)"},
    "measurement": MEASUREMENT,
    "path": {"type": "string", "description": "import: a Strong / Hevy / FitNotes / generic CSV or Garmin .fit export"},
    "unit": UNIT,
    **ANALYSIS_PROPERTIES,
}
LOG_OPERATIONS = {
    "add_sets": OperationSpec("Append sets to the log", _pick(LOG_PROPERTIES, ("sets", "client", "client_consent"),
                                                              ("sets",))),
    "add_body": OperationSpec("Append one day's body measurements",
                              _pick(LOG_PROPERTIES, ("measurement", "client", "client_consent"), ("measurement",))),
    "import": OperationSpec("Add the sets of a workout export to the log (sets already there are skipped)",
                            _pick(LOG_PROPERTIES, ("path", "unit", "client", "client_consent"), ("path",))),
    "analyse": OperationSpec("e1RM trend, PRs, next loads and weekly volume of the logged sets (+ chart PNG)",
                             _pick(LOG_PROPERTIES, ("client", "exercises", "target_reps", "target_rpe", "chart"))),
    "body_trend": OperationSpec("First / last / change of each body measurement", _pick(LOG_PROPERTIES, ("client",))),
    "clients": OperationSpec("The logs kept on this computer"),
}
LOG_DESCRIPTION = (
    "The training log kept on this computer (CarlEgid's data folder), one per person: 'me' or a coach's client. "
    "Actions: add_sets, add_body (measurements), import (a workout export), analyse (e1RM trend, PRs, next loads, "
    "weekly volume, chart PNG in the chat's outputs folder), body_trend, clients. Entries are appended (duplicate "
    "sets skipped); nothing is deleted. A new client's log needs client_consent=true after the user confirms the "
    "client agreed. To read an export without storing it: fitness_read_export. Offline.")
LOG_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

# --------------------------------------------------------------------------- fitness_technique
TECHNIQUE_DESCRIPTION = (
    "Technique observations from a training video, computed from MediaPipe Pose landmarks (uses MediaPipe and OpenCV "
    "in the agent's Python when installed; availability: see doctor): repetitions, the joint angle at the bottom, "
    "torso angle, squat depth (side view), knees inside the ankles (front view), horizontal wrist drift (a bar-path "
    "proxy), concentric time and, with metres_per_height, mean concentric speed. Observations of a 2-D video, not a "
    "biomechanical or medical judgement. Runs locally in the sandbox without network (time limit: the setting "
    "fitness.pose_timeout_s); reads the video only.")
TECHNIQUE_SCHEMA = _object({
    "path": {"type": "string", "description": "The video file"},
    "exercise": {"type": "string", "enum": list(REP_RULES), "default": "squat",
                 "description": "The lift (it chooses the joint that counts the repetitions)"},
    "view": {"type": "string", "enum": ["side", "front"], "default": "side", "description": "Camera position"},
    "metres_per_height": {"type": "number", "minimum": 0,
                          "description": "Metres covered by the image height (scale for the bar speed; 0: no speed)"},
}, ("path",))

# --------------------------------------------------------------------------- fitness_food
FOOD_DESCRIPTION = (
    "Nutrition facts of a packaged food by barcode from Open Food Facts (ONLINE: only the barcode is sent, the use "
    "is shown to the user; public community data, ODbL): kcal, protein, carbohydrates, sugars, fat, saturated fat, "
    "fibre and salt per 100 g, and per portion with grams. For energy needs and macro targets use fitness_calc "
    "kind=energy. Read-only.")
FOOD_SCHEMA = _object({
    "barcode": {"type": "string", "description": "EAN / UPC barcode, 8-14 digits (other characters are dropped)"},
    "grams": {"type": "number", "minimum": 0,
              "description": "Portion size in g for per-portion values (0: none)"},
}, ("barcode",))
FOOD_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

# --------------------------------------------------------------------------- fitness_endurance
ENDURANCE_PROPERTIES = {
    "action": {"type": "string", "enum": ["plan", "race_predict"], "default": "plan",
               "description": "What to do (each action's arguments: find_tools 'fitness_endurance <action>')"},
    "goal": {"type": "string", "enum": ["couch_to_5k", "5k", "10k", "half_marathon", "marathon"],
             "description": "plan: the race (couch_to_5k = the NHS 9-week run / walk programme; the other "
                            "arguments are then not used)"},
    "level": {"type": "string", "enum": list(LEVELS), "default": "beginner", "description": "plan: runner's level"},
    "days": {"type": "integer", "anyOf": [{"const": 0}, {"minimum": 3, "maximum": 6}], "default": 4,
             "description": "plan: runs per week, 3-6 (0: 4)"},
    "weeks": {"type": "integer", "anyOf": [{"const": 0}, {"minimum": 5, "maximum": 30}],
              "description": "plan: plan length, taper + 3 (5; marathon 6) to 30 (0 or omitted: 5k 8, 10k 10, half "
                             "12, marathon 16)"},
    "current_km": {"type": "number", "exclusiveMinimum": 0,
                   "description": "plan: current weekly running volume, km (omitted: 10 / 25 / 40 by level)"},
    "distance_km": {"type": "number", "exclusiveMinimum": 0,
                    "description": "race_predict: distance of a recent race, km"},
    "time": {"type": "string", "description": "race_predict: its time, mm:ss or h:mm:ss (a plain number = minutes)"},
}
ENDURANCE_OPERATIONS = {
    "plan": OperationSpec("Weekly running plan: volume, long run, quality and easy runs, cut-back and taper weeks",
                          _pick(ENDURANCE_PROPERTIES, ("goal", "level", "days", "weeks", "current_km"), ("goal",))),
    "race_predict": OperationSpec("Riegel predictions and paces for 5k, 10k, half and marathon from one race",
                                  _pick(ENDURANCE_PROPERTIES, ("distance_km", "time"), ("distance_km", "time"))),
}
ENDURANCE_DESCRIPTION = (
    "Running plans and race predictions computed by CarlEgid's code: action=plan (couch to 5K, or 5k / 10k / half "
    "marathon / marathon: weekly km rising at most 10% a week, long run, quality and easy runs, cut-back and taper "
    "weeks; a template), action=race_predict (Riegel's formula from one recent race: predicted times and paces). "
    "Heart-rate zones: fitness_calc kind=hr_zones; Garmin watch workouts: garmin_workout. Offline, writes nothing; "
    "not medical advice.")

# --------------------------------------------------------------------------- fitness_readiness
NUMBER_OR_TEXT = ["number", "string"]
READINESS_DESCRIPTION = (
    "Today's training readiness against the user's own baseline, computed by CarlEgid's heuristic: the last row is "
    "today, the previous rows (at least 7, up to 60) the baseline; HRV (rMSSD, log scale), resting heart rate, sleep "
    "and an optional acute:chronic load ratio -> green / amber / red with the reasons and numbers. Give rows or a "
    "CSV path (path replaces rows). Values from a Garmin watch already stored: garmin_daily / garmin_alerts. "
    "Offline, read-only; a heuristic, not a diagnosis.")
READINESS_SCHEMA = _object({
    "rows": {"type": "array", "description": "One row per day, at least 8 (sorted by date when dates are given)",
             "items": _object({
                 "date": {**DATE, "description": "Day, YYYY-MM-DD"},
                 "sleep_h": {"type": NUMBER_OR_TEXT, "description": "Sleep of the night, hours"},
                 "hrv_ms": {"type": NUMBER_OR_TEXT, "description": "Overnight HRV (rMSSD), ms"},
                 "resting_hr": {"type": NUMBER_OR_TEXT, "description": "Resting heart rate, bpm"}})},
    "path": {"type": "string", "description": "A CSV with a date column and sleep_h / hrv_ms / resting_hr columns "
                                              "(common aliases such as sleep, rmssd, rhr accepted)"},
    "acwr": {"type": "number", "description": "Acute:chronic workload ratio of today (fitness_calc kind=acwr); "
                                              "only values above 1.3 raise a flag"},
})
