"""
Exercise library: a small built-in set written for CarlEgid (part of CarlEgid's own code and licence), and the
larger free databases when the user has put them on this computer (they are NOT downloaded by CarlEgid):

  free-exercise-db   https://github.com/yuhonas/free-exercise-db, public domain (Unlicense): `dist/exercises.json`,
                     ~800 exercises with name, level, mechanic, equipment, primaryMuscles, secondaryMuscles,
                     instructions, category (fitness.exercise_db_path, default
                     ~/.local/share/carlegid/fitness/free-exercise-db/dist/exercises.json)
  wger               https://wger.de, exercise data CC-BY-SA 4.0 (attribution required when shown): the JSON of the
                     API `exerciseinfo` endpoint saved to a file, a list or {"results": [...]} (fitness.wger_data_path,
                     default ~/.local/share/carlegid/fitness/wger/exerciseinfo.json)

Every record becomes an Exercise with the same muscle names (MUSCLES) and equipment names (EQUIPMENT), so the
programme generator and the search work on any source. The search filters by muscle, equipment available and level,
and matches words of the name.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_FREE_DB = "~/.local/share/carlegid/fitness/free-exercise-db/dist/exercises.json"
DEFAULT_WGER = "~/.local/share/carlegid/fitness/wger/exerciseinfo.json"

MUSCLES = ("chest", "lats", "upper_back", "shoulders", "rear_delts", "biceps", "triceps", "forearms", "quads",
           "hamstrings", "glutes", "calves", "abs", "lower_back", "adductors")
EQUIPMENT = ("bodyweight", "barbell", "dumbbell", "bench", "rack", "pullup_bar", "cable", "machine", "kettlebell",
             "bands", "dip_bars", "ez_bar")
LEVELS = ("beginner", "intermediate", "advanced")
# Names used by the other databases -> CarlEgid's names
MUSCLE_ALIASES = {
    "pectorals": "chest", "pecs": "chest", "pectoralis major": "chest", "chest": "chest",
    "lats": "lats", "latissimus dorsi": "lats", "middle back": "upper_back", "traps": "upper_back",
    "trapezius": "upper_back", "rhomboids": "upper_back", "shoulders": "shoulders", "anterior deltoid": "shoulders",
    "deltoids": "shoulders", "biceps": "biceps", "biceps brachii": "biceps", "brachialis": "biceps",
    "triceps": "triceps", "triceps brachii": "triceps", "forearms": "forearms", "quadriceps": "quads",
    "quadriceps femoris": "quads", "quads": "quads", "hamstrings": "hamstrings", "biceps femoris": "hamstrings",
    "glutes": "glutes", "gluteus maximus": "glutes", "calves": "calves", "gastrocnemius": "calves", "soleus": "calves",
    "abdominals": "abs", "abs": "abs", "rectus abdominis": "abs", "obliquus externus abdominis": "abs",
    "lower back": "lower_back", "erector spinae": "lower_back", "adductors": "adductors", "abductors": "glutes",
    "neck": "upper_back", "serratus anterior": "chest",
}
EQUIPMENT_ALIASES = {
    "body only": "bodyweight", "none (bodyweight exercise)": "bodyweight", "bodyweight": "bodyweight", "none": "bodyweight",
    "barbell": "barbell", "dumbbell": "dumbbell", "dumbbells": "dumbbell", "bench": "bench", "incline bench": "bench",
    "cable": "cable", "machine": "machine", "kettlebell": "kettlebell", "kettlebells": "kettlebell", "bands": "bands",
    "resistance band": "bands", "pull-up bar": "pullup_bar", "pullup bar": "pullup_bar", "e-z curl bar": "ez_bar",
    "sz-bar": "ez_bar", "ez bar": "ez_bar", "gym mat": "bodyweight", "swiss ball": "bodyweight",
    "exercise ball": "bodyweight", "medicine ball": "bodyweight", "foam roll": "bodyweight", "other": "machine",
}


@dataclass(frozen=True)
class Exercise:
    key: str
    name: str
    primary: tuple[str, ...]
    secondary: tuple[str, ...] = ()
    equipment: tuple[str, ...] = ("bodyweight",)      # ALL of these are needed
    pattern: str = ""                                 # squat, hinge, push_h, push_v, pull_h, pull_v, lunge, isolation, core, carry
    level: str = "beginner"
    compound: bool = True
    cues: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    name_it: str = ""
    source: str = "CarlEgid"
    instructions: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        data = {"key": self.key, "name": self.name, "primary": list(self.primary), "secondary": list(self.secondary),
                "equipment": list(self.equipment), "pattern": self.pattern, "level": self.level,
                "compound": self.compound, "source": self.source}
        for name in ("cues", "errors", "instructions"):
            if getattr(self, name):
                data[name] = list(getattr(self, name))
        if self.name_it:
            data["name_it"] = self.name_it
        return data


def _x(key, name, name_it, primary, secondary, equipment, pattern, level, compound, cues, errors) -> Exercise:
    return Exercise(key, name, tuple(primary), tuple(secondary), tuple(equipment), pattern, level, compound,
                    tuple(cues), tuple(errors), name_it)


BUILTIN: tuple[Exercise, ...] = (
    _x("back_squat", "Barbell back squat", "Squat con bilanciere", ["quads", "glutes"], ["adductors", "lower_back"],
       ["barbell", "rack"], "squat", "intermediate", True,
       ["brace before descending", "knees track over the toes", "hip crease below the knee top for full depth"],
       ["knees caving in (valgus)", "heels rising", "losing the back's neutral position at the bottom"]),
    _x("goblet_squat", "Goblet squat", "Goblet squat", ["quads", "glutes"], ["abs"], ["dumbbell"], "squat", "beginner",
       True, ["weight held at the chest", "sit between the hips, torso upright"], ["rounding the upper back"]),
    _x("bodyweight_squat", "Bodyweight squat", "Squat a corpo libero", ["quads", "glutes"], [], ["bodyweight"], "squat",
       "beginner", True, ["full foot on the floor", "controlled descent"], ["knees caving in"]),
    _x("front_squat", "Front squat", "Front squat", ["quads"], ["glutes", "upper_back", "abs"], ["barbell", "rack"],
       "squat", "advanced", True, ["elbows high", "upright torso"], ["elbows dropping", "bar rolling forward"]),
    _x("leg_press", "Leg press", "Leg press", ["quads", "glutes"], ["hamstrings"], ["machine"], "squat", "beginner", True,
       ["lower back stays on the pad"], ["pelvis lifting off the seat at the bottom", "locking the knees hard"]),
    _x("bulgarian_split_squat", "Bulgarian split squat", "Affondo bulgaro", ["quads", "glutes"], ["adductors"],
       ["dumbbell", "bench"], "lunge", "intermediate", True, ["front shin roughly vertical", "rear foot on the bench"],
       ["front knee collapsing inward"]),
    _x("walking_lunge", "Walking lunge", "Affondi in camminata", ["quads", "glutes"], ["hamstrings"], ["dumbbell"],
       "lunge", "beginner", True, ["long enough step", "rear knee close to the floor"], ["pushing off the back foot only"]),
    _x("deadlift", "Conventional deadlift", "Stacco da terra", ["hamstrings", "glutes", "lower_back"],
       ["upper_back", "forearms", "quads"], ["barbell"], "hinge", "intermediate", True,
       ["bar over mid-foot", "lats tight, chest up", "push the floor away, hips and shoulders rise together"],
       ["rounding the lower back", "bar drifting away from the legs", "hips shooting up first"]),
    _x("romanian_deadlift", "Romanian deadlift", "Stacco rumeno", ["hamstrings", "glutes"], ["lower_back"], ["barbell"],
       "hinge", "intermediate", True, ["hips back, soft knees", "bar close to the thighs"], ["rounding the back"]),
    _x("dumbbell_rdl", "Dumbbell Romanian deadlift", "Stacco rumeno con manubri", ["hamstrings", "glutes"],
       ["lower_back"], ["dumbbell"], "hinge", "beginner", True, ["hips back"], ["squatting the movement"]),
    _x("hip_thrust", "Barbell hip thrust", "Hip thrust", ["glutes"], ["hamstrings"], ["barbell", "bench"], "hinge",
       "beginner", True, ["chin tucked, ribs down", "full hip extension"], ["arching the lower back at the top"]),
    _x("glute_bridge", "Glute bridge", "Ponte glutei", ["glutes"], ["hamstrings"], ["bodyweight"], "hinge", "beginner",
       True, ["squeeze the glutes at the top"], ["arching the lower back"]),
    _x("kettlebell_swing", "Kettlebell swing", "Swing con kettlebell", ["glutes", "hamstrings"], ["lower_back", "abs"],
       ["kettlebell"], "hinge", "intermediate", True, ["hip snap, arms are ropes"], ["squatting the swing",
                                                                                    "lifting with the arms"]),
    _x("leg_curl", "Lying leg curl", "Leg curl", ["hamstrings"], ["calves"], ["machine"], "isolation", "beginner",
       False, ["hips on the pad"], ["hips lifting"]),
    _x("nordic_curl", "Nordic hamstring curl", "Nordic curl", ["hamstrings"], [], ["bodyweight"], "isolation",
       "advanced", False, ["slow eccentric", "hips extended"], ["breaking at the hips"]),
    _x("leg_extension", "Leg extension", "Leg extension", ["quads"], [], ["machine"], "isolation", "beginner", False,
       ["controlled lowering"], ["swinging the weight"]),
    _x("calf_raise", "Standing calf raise", "Calf raise in piedi", ["calves"], [], ["bodyweight"], "isolation",
       "beginner", False, ["full stretch at the bottom, pause at the top"], ["bouncing"]),
    _x("bench_press", "Barbell bench press", "Panca piana con bilanciere", ["chest", "triceps"], ["shoulders"],
       ["barbell", "bench", "rack"], "push_h", "intermediate", True,
       ["shoulder blades back and down", "feet planted", "bar to the lower chest"],
       ["bouncing the bar off the chest", "elbows flared at 90 degrees", "buttocks lifting off the bench"]),
    _x("dumbbell_bench_press", "Dumbbell bench press", "Panca piana con manubri", ["chest", "triceps"], ["shoulders"],
       ["dumbbell", "bench"], "push_h", "beginner", True, ["shoulder blades set"], ["dumbbells drifting too wide"]),
    _x("incline_dumbbell_press", "Incline dumbbell press", "Panca inclinata con manubri", ["chest", "shoulders"],
       ["triceps"], ["dumbbell", "bench"], "push_h", "beginner", True, ["bench at 30-45 degrees"], ["arching off the bench"]),
    _x("push_up", "Push-up", "Piegamenti sulle braccia", ["chest", "triceps"], ["shoulders", "abs"], ["bodyweight"],
       "push_h", "beginner", True, ["body in one line", "chest to a fist from the floor"], ["hips sagging"]),
    _x("dip", "Parallel bar dip", "Dip alle parallele", ["chest", "triceps"], ["shoulders"], ["dip_bars"], "push_v",
       "intermediate", True, ["shoulders down", "slight forward lean for chest"], ["going deeper than the shoulders allow"]),
    _x("cable_fly", "Cable fly", "Croci ai cavi", ["chest"], ["shoulders"], ["cable"], "isolation", "beginner", False,
       ["slight elbow bend kept constant"], ["turning it into a press"]),
    _x("overhead_press", "Standing overhead press", "Lento avanti in piedi", ["shoulders", "triceps"],
       ["upper_back", "abs"], ["barbell", "rack"], "push_v", "intermediate", True, ["glutes tight, ribs down",
                                                                                   "head through at the top"],
       ["leaning back excessively"]),
    _x("dumbbell_shoulder_press", "Seated dumbbell shoulder press", "Shoulder press con manubri",
       ["shoulders", "triceps"], [], ["dumbbell", "bench"], "push_v", "beginner", True, ["wrists over elbows"],
       ["arching the lower back"]),
    _x("pike_push_up", "Pike push-up", "Pike push-up", ["shoulders", "triceps"], ["chest"], ["bodyweight"], "push_v",
       "intermediate", True, ["hips high, head between the hands"], ["elbows flaring wide"]),
    _x("lateral_raise", "Dumbbell lateral raise", "Alzate laterali", ["shoulders"], ["upper_back"], ["dumbbell"],
       "isolation", "beginner", False, ["lead with the elbows", "stop at shoulder height"], ["swinging the torso"]),
    _x("face_pull", "Face pull", "Face pull", ["rear_delts", "upper_back"], [], ["cable"], "pull_h", "beginner", False,
       ["pull to the forehead, thumbs back"], ["leaning back"]),
    _x("band_pull_apart", "Band pull-apart", "Pull-apart con elastico", ["rear_delts", "upper_back"], [], ["bands"],
       "pull_h", "beginner", False, ["arms straight, squeeze the shoulder blades"], ["shrugging"]),
    _x("pull_up", "Pull-up", "Trazioni alla sbarra", ["lats", "biceps"], ["upper_back", "forearms"], ["pullup_bar"],
       "pull_v", "intermediate", True, ["start from a dead hang", "chest to the bar"], ["kipping", "half repetitions"]),
    _x("chin_up", "Chin-up", "Trazioni presa supina", ["lats", "biceps"], ["upper_back"], ["pullup_bar"], "pull_v",
       "intermediate", True, ["palms facing you"], ["swinging"]),
    _x("lat_pulldown", "Lat pulldown", "Lat machine", ["lats"], ["biceps", "upper_back"], ["cable"], "pull_v",
       "beginner", True, ["pull to the upper chest"], ["leaning far back", "pulling behind the neck"]),
    _x("barbell_row", "Barbell bent-over row", "Rematore con bilanciere", ["upper_back", "lats"],
       ["biceps", "lower_back", "rear_delts"], ["barbell"], "pull_h", "intermediate", True,
       ["torso at about 45 degrees, braced", "pull to the lower ribs"], ["jerking the torso up"]),
    _x("dumbbell_row", "One-arm dumbbell row", "Rematore con manubrio", ["lats", "upper_back"], ["biceps", "rear_delts"],
       ["dumbbell", "bench"], "pull_h", "beginner", True, ["flat back", "elbow to the hip"], ["rotating the torso"]),
    _x("seated_cable_row", "Seated cable row", "Pulley basso", ["upper_back", "lats"], ["biceps"], ["cable"], "pull_h",
       "beginner", True, ["chest up, shoulder blades together"], ["rocking back and forth"]),
    _x("inverted_row", "Inverted row", "Rematore inverso", ["upper_back", "lats"], ["biceps"], ["bodyweight", "rack"],
       "pull_h", "beginner", True, ["body in one line"], ["hips sagging"]),
    _x("band_row", "Resistance band row", "Rematore con elastico", ["upper_back", "lats"], ["biceps"], ["bands"],
       "pull_h", "beginner", True, ["shoulder blades together"], ["shrugging"]),
    _x("barbell_curl", "Barbell curl", "Curl con bilanciere", ["biceps"], ["forearms"], ["barbell"], "isolation",
       "beginner", False, ["elbows still at the sides"], ["swinging the torso"]),
    _x("dumbbell_curl", "Dumbbell curl", "Curl con manubri", ["biceps"], ["forearms"], ["dumbbell"], "isolation",
       "beginner", False, ["supinate on the way up"], ["swinging"]),
    _x("hammer_curl", "Hammer curl", "Curl a martello", ["biceps", "forearms"], [], ["dumbbell"], "isolation",
       "beginner", False, ["neutral grip"], ["elbows drifting forward"]),
    _x("triceps_pushdown", "Cable triceps pushdown", "Push-down ai cavi", ["triceps"], [], ["cable"], "isolation",
       "beginner", False, ["elbows pinned"], ["leaning over the bar"]),
    _x("overhead_triceps_extension", "Overhead dumbbell triceps extension", "Estensioni sopra la testa",
       ["triceps"], [], ["dumbbell"], "isolation", "beginner", False, ["elbows pointing up"], ["flaring the elbows"]),
    _x("close_grip_push_up", "Close-grip push-up", "Piegamenti presa stretta", ["triceps", "chest"], ["shoulders"],
       ["bodyweight"], "push_h", "beginner", True, ["elbows close to the body"], ["hips sagging"]),
    _x("plank", "Plank", "Plank", ["abs"], ["shoulders"], ["bodyweight"], "core", "beginner", False,
       ["ribs down, glutes tight"], ["hips sagging or piking"]),
    _x("hanging_leg_raise", "Hanging leg raise", "Sollevamento gambe alla sbarra", ["abs"], ["forearms"],
       ["pullup_bar"], "core", "intermediate", False, ["posterior pelvic tilt at the top"], ["swinging"]),
    _x("dead_bug", "Dead bug", "Dead bug", ["abs"], [], ["bodyweight"], "core", "beginner", False,
       ["lower back pressed to the floor"], ["arching the back"]),
    _x("pallof_press", "Pallof press", "Pallof press", ["abs"], [], ["bands"], "core", "beginner", False,
       ["resist the rotation"], ["turning toward the anchor"]),
    _x("back_extension", "Back extension", "Iperestensioni", ["lower_back", "glutes"], ["hamstrings"], ["machine"],
       "hinge", "beginner", False, ["neutral spine, hinge at the hips"], ["hyperextending at the top"]),
    _x("farmer_carry", "Farmer's carry", "Farmer's walk", ["forearms", "upper_back"], ["abs", "glutes"], ["dumbbell"],
       "carry", "beginner", True, ["tall posture, short quick steps"], ["leaning to one side"]),
)


def _norm(word: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(word or "").lower()).strip()


def muscle_name(value: str) -> str:
    key = _norm(value)
    return MUSCLE_ALIASES.get(key, key.replace(" ", "_"))


def equipment_name(value: str) -> str:
    key = str(value or "").strip().lower()
    return EQUIPMENT_ALIASES.get(key, _norm(key).replace(" ", "_"))


def _from_free_db(item: dict) -> Exercise | None:
    name = str(item.get("name") or "").strip()
    if not name:
        return None
    equipment = equipment_name(item.get("equipment") or "body only")
    mechanic = str(item.get("mechanic") or "").lower()
    return Exercise(
        key=str(item.get("id") or _norm(name).replace(" ", "_")), name=name,
        primary=tuple(dict.fromkeys(muscle_name(m) for m in item.get("primaryMuscles") or [])),
        secondary=tuple(dict.fromkeys(muscle_name(m) for m in item.get("secondaryMuscles") or [])),
        equipment=(equipment,), pattern=str(item.get("force") or ""), level={"expert": "advanced"}.get(
            str(item.get("level") or "").lower(), str(item.get("level") or "beginner").lower()),
        compound=mechanic != "isolation", source="free-exercise-db (public domain)",
        instructions=tuple(str(s) for s in item.get("instructions") or []))


def _wger_name(item: dict) -> str:
    if item.get("name"):
        return str(item["name"])
    translations = item.get("translations") or item.get("exercises") or []
    english = [t for t in translations if t.get("language") in (2, "2", "en")]
    for translation in english + list(translations):
        if translation.get("name"):
            return str(translation["name"])
    return ""


def _from_wger(item: dict) -> Exercise | None:
    name = _wger_name(item).strip()
    if not name:
        return None

    def names(values) -> tuple[str, ...]:
        found = []
        for value in values or []:
            text = value.get("name_en") or value.get("name") if isinstance(value, dict) else str(value)
            if text:
                found.append(muscle_name(text))
        return tuple(dict.fromkeys(found))

    equipment = tuple(dict.fromkeys(equipment_name(e.get("name") if isinstance(e, dict) else e)
                                    for e in item.get("equipment") or [])) or ("bodyweight",)
    return Exercise(key=f"wger_{item.get('id', _norm(name))}", name=name, primary=names(item.get("muscles")),
                    secondary=names(item.get("muscles_secondary")), equipment=equipment,
                    pattern=str((item.get("category") or {}).get("name", "") if isinstance(item.get("category"), dict)
                                else item.get("category") or ""),
                    source="wger (CC-BY-SA 4.0, wger.de)")


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_external(free_db_path: str = "", wger_path: str = "") -> tuple[list[Exercise], list[str]]:
    """The exercises of the optional databases found on this computer, and notes on what was (not) read."""
    found: list[Exercise] = []
    notes: list[str] = []
    for label, raw, default, convert in (("free-exercise-db", free_db_path, DEFAULT_FREE_DB, _from_free_db),
                                         ("wger", wger_path, DEFAULT_WGER, _from_wger)):
        path = Path(os.path.expanduser(raw or default))
        if not path.is_file():
            continue
        try:
            data = _read_json(path)
        except (OSError, ValueError) as exc:
            notes.append(f"{label} at {path} not readable: {exc}")
            continue
        items = data.get("results", []) if isinstance(data, dict) else data
        converted = [e for e in (convert(i) for i in items if isinstance(i, dict)) if e is not None]
        found.extend(converted)
        notes.append(f"{label}: {len(converted)} exercises from {path}")
    return found, notes


def library(settings=None) -> tuple[list[Exercise], list[str]]:
    """The built-in exercises plus the optional databases (fitness.exercise_db_path / wger_data_path)."""
    fitness = getattr(settings, "fitness", None)
    external, notes = load_external(getattr(fitness, "exercise_db_path", ""), getattr(fitness, "wger_data_path", ""))
    return list(BUILTIN) + external, notes


def available(exercise: Exercise, equipment: set[str] | None) -> bool:
    """All the exercise's equipment is available (bodyweight always is)."""
    if equipment is None:
        return True
    return all(item == "bodyweight" or item in equipment for item in exercise.equipment)


def search(exercises: list[Exercise], text: str = "", muscle: str = "", equipment: set[str] | None = None,
           level: str = "", limit: int = 20) -> list[Exercise]:
    words = _norm(text).split()
    wanted_muscle = muscle_name(muscle) if muscle else ""
    max_level = LEVELS.index(level) if level in LEVELS else len(LEVELS) - 1
    scored = []
    for exercise in exercises:
        if wanted_muscle and wanted_muscle not in exercise.primary + exercise.secondary:
            continue
        if not available(exercise, equipment):
            continue
        if exercise.level in LEVELS and LEVELS.index(exercise.level) > max_level:
            continue
        haystack = _norm(f"{exercise.name} {exercise.name_it} {exercise.key}")
        hits = sum(1 for w in words if w in haystack)
        if words and not hits:
            continue
        primary_bonus = 1 if wanted_muscle and wanted_muscle in exercise.primary else 0
        scored.append((-(hits * 2 + primary_bonus), exercise.source != "CarlEgid", exercise.name, exercise))
    scored.sort(key=lambda row: row[:3])
    return [row[3] for row in scored[:max(1, limit)]]


def find(exercises: list[Exercise], name: str) -> Exercise | None:
    """The exercise named (key, English or Italian name, or the best word match)."""
    key = _norm(name)
    for exercise in exercises:
        if key in (_norm(exercise.key), _norm(exercise.name), _norm(exercise.name_it)):
            return exercise
    words = key.split()
    for exercise in search(exercises, name, limit=5):
        haystack = _norm(f"{exercise.name} {exercise.name_it} {exercise.key}")
        if words and all(word in haystack for word in words):           # every word of the name, never a guess
            return exercise
    return None
