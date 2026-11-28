"""
Training log: the sets and body measurements of each person, kept only on this computer, and what is computed
from them.

Store: <data_dir>/fitness/<user>/<client>/sets.jsonl and body.jsonl (one JSON object per line). <user> is the
CarlEgid user ("owner" for the owner), <client> is "me" or the name of a client of a personal trainer (coach mode):
every client's data is a separate folder, never mixed in an analysis; a new client folder is created only with the
client's consent stated by the caller. Imports skip the sets already stored (same day, exercise, set number, weight,
reps), so importing the same export twice adds nothing. Nothing is ever deleted here.

Analysis (analyse()):
  per exercise   sessions, best estimated 1RM (Epley; Brzycki given too), heaviest set, last session, the trend of
                 the best e1RM per session, the PRs (a session whose best e1RM or heaviest weight beat every earlier
                 one), the next-session suggestion (the RPE chart load for the target reps / RPE from the latest e1RM)
  per week       tonnage (kg x reps) and hard sets per muscle (the exercise library maps names to muscles; a primary
                 muscle counts 1 set, a secondary 0.5; unknown exercises are listed)
  chart          a PNG of the best e1RM per session of the chosen exercises (Pillow), in the chat's outputs folder
"""

from __future__ import annotations

import json
import re
import threading
from collections import defaultdict
from datetime import date
from pathlib import Path

from engine.domains.everyday.fitness.exercises import Exercise, find
from engine.domains.everyday.fitness.strength import brzycki, epley, next_load

CLIENT_PATTERN = re.compile(r"^[\w .-]{1,60}$", re.UNICODE)
_lock = threading.Lock()


def _slug(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", str(text).strip().lower()).strip("._") or "me"


class LogStore:
    def __init__(self, data_dir: Path, user_id: str | None = None):
        self.root = Path(data_dir) / "fitness" / _slug(user_id or "owner")

    def folder(self, client: str = "me", create: bool = False, consent: bool = False) -> Path:
        client = str(client or "me").strip()
        if not CLIENT_PATTERN.match(client):
            raise ValueError("client names: letters, digits, spaces, dots and dashes (60 at most)")
        folder = self.root / _slug(client)
        if not folder.exists():
            if not create:
                raise FileNotFoundError(f"no training log for {client!r} yet")
            if _slug(client) != "me" and not consent:
                raise PermissionError(f"a new client log for {client!r} needs the client's consent: ask the user to "
                                      "confirm the client agreed to have their training data kept on this computer, "
                                      "then call again with client_consent=true")
            folder.mkdir(parents=True, exist_ok=True)
        return folder

    def clients(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir())

    @staticmethod
    def _read(path: Path) -> list[dict]:
        if not path.is_file():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows

    def sets(self, client: str = "me") -> list[dict]:
        return self._read(self.folder(client) / "sets.jsonl")

    def body(self, client: str = "me") -> list[dict]:
        return self._read(self.folder(client) / "body.jsonl")

    @staticmethod
    def _key(row: dict) -> tuple:
        return (row.get("date"), str(row.get("exercise", "")).lower(), row.get("set_index"), row.get("weight_kg"),
                row.get("reps"))

    def add_sets(self, rows: list[dict], client: str = "me", consent: bool = False) -> tuple[int, int]:
        """(added, already present)."""
        folder = self.folder(client, create=True, consent=consent)
        with _lock:
            known = {self._key(r) for r in self._read(folder / "sets.jsonl")}
            fresh = []
            for row in rows:
                key = self._key(row)
                if key in known:
                    continue
                known.add(key)
                fresh.append(row)
            if fresh:
                with open(folder / "sets.jsonl", "a", encoding="utf-8") as handle:
                    for row in fresh:
                        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        return len(fresh), len(rows) - len(fresh)

    def add_body(self, entry: dict, client: str = "me", consent: bool = False) -> None:
        folder = self.folder(client, create=True, consent=consent)
        with _lock, open(folder / "body.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

def _valid(row: dict) -> bool:
    return bool(row.get("weight_kg")) and bool(row.get("reps")) and row.get("set_type", "normal") not in ("warmup",)


def _week(day: str) -> str:
    year, week, _ = date.fromisoformat(day).isocalendar()
    return f"{year}-W{week:02d}"


def per_exercise(rows: list[dict], target_reps: int = 5, target_rpe: float = 8.0, increment: float = 2.5) -> dict:
    by: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if _valid(row) and row.get("date"):
            by[str(row["exercise"])][row["date"]].append(row)
    out = {}
    for exercise, days in by.items():
        sessions = []
        best_e1rm = best_weight = 0.0
        prs = []
        for day in sorted(days):
            sets = days[day]
            top = max(sets, key=lambda r: epley(r["weight_kg"], int(r["reps"])))
            e1rm = epley(top["weight_kg"], int(top["reps"]))
            heaviest = max(r["weight_kg"] for r in sets)
            tonnage = sum(r["weight_kg"] * int(r["reps"]) for r in sets)
            kinds = []
            if sessions and e1rm > best_e1rm + 1e-9:
                kinds.append("e1RM")
            if sessions and heaviest > best_weight + 1e-9:
                kinds.append("weight")
            if kinds:
                prs.append({"date": day, "kinds": kinds, "e1rm_kg": round(e1rm, 1), "heaviest_kg": heaviest})
            best_e1rm, best_weight = max(best_e1rm, e1rm), max(best_weight, heaviest)
            sessions.append({"date": day, "sets": len(sets), "top_set": f"{top['weight_kg']:g} x {int(top['reps'])}",
                             "e1rm_kg": round(e1rm, 1), "tonnage_kg": round(tonnage, 1)})
        last = sessions[-1]
        reps = max(1, min(12, int(target_reps)))
        suggestion = next_load(last["e1rm_kg"], reps, target_rpe, increment)
        top_last = max(days[last["date"]], key=lambda r: epley(r["weight_kg"], int(r["reps"])))
        out[exercise] = {
            "sessions": len(sessions), "first": sessions[0]["date"], "last": last["date"],
            "best_e1rm_kg": round(best_e1rm, 1), "heaviest_kg": best_weight,
            "last_e1rm_epley_kg": last["e1rm_kg"],
            "last_e1rm_brzycki_kg": round(brzycki(top_last["weight_kg"], int(top_last["reps"])), 1)
            if int(top_last["reps"]) < 37 else None,
            "trend": [(s["date"], s["e1rm_kg"]) for s in sessions], "prs": prs, "history": sessions[-8:],
            "next_session": {"reps": reps, "rpe": target_rpe, **suggestion},
        }
    return out


def weekly(rows: list[dict], exercises: list[Exercise]) -> tuple[dict, list[str]]:
    """{week: {"tonnage_kg", "sets", "muscles": {muscle: hard sets}}}, and the exercises not in the library."""
    weeks: dict[str, dict] = {}
    unknown: set[str] = set()
    cache: dict[str, Exercise | None] = {}
    for row in rows:
        if not row.get("date") or not row.get("reps"):
            continue
        if row.get("set_type") == "warmup":
            continue
        entry = weeks.setdefault(_week(row["date"]), {"tonnage_kg": 0.0, "sets": 0, "muscles": defaultdict(float)})
        entry["sets"] += 1
        entry["tonnage_kg"] += (row.get("weight_kg") or 0) * int(row["reps"])
        name = str(row.get("exercise", ""))
        if name not in cache:
            cache[name] = find(exercises, name)
        exercise = cache[name]
        if exercise is None:
            unknown.add(name)
            continue
        for muscle in exercise.primary:
            entry["muscles"][muscle] += 1
        for muscle in exercise.secondary:
            entry["muscles"][muscle] += 0.5
    return ({w: {"tonnage_kg": round(v["tonnage_kg"], 1), "sets": v["sets"],
                 "muscles": {m: round(x, 1) for m, x in sorted(v["muscles"].items())}}
             for w, v in sorted(weeks.items())}, sorted(unknown))


def analyse(rows: list[dict], exercises: list[Exercise], only: list[str] | None = None, target_reps: int = 5,
            target_rpe: float = 8.0, increment: float = 2.5) -> dict:
    if only:
        wanted = {o.lower() for o in only}
        rows = [r for r in rows if str(r.get("exercise", "")).lower() in wanted
                or any(w in str(r.get("exercise", "")).lower() for w in wanted)]
    weeks, unknown = weekly(rows, exercises)
    return {"exercises": per_exercise(rows, target_reps, target_rpe, increment), "weeks": weeks,
            "unmapped_exercises": unknown, "sets": len(rows),
            "estimate": "1RM values are estimates (Epley; Brzycki shown for the last session), most reliable up to "
                        "about 10 repetitions"}


def body_trend(entries: list[dict]) -> dict:
    """First / last / change of each measurement (weight_kg, waist_cm, body_fat_percent...)."""
    series: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for entry in sorted(entries, key=lambda e: e.get("date", "")):
        for key, value in entry.items():
            if key != "date" and isinstance(value, (int, float)):
                series[key].append((entry.get("date", ""), float(value)))
    return {key: {"first": values[0], "last": values[-1], "change": round(values[-1][1] - values[0][1], 2),
                  "entries": len(values)} for key, values in series.items()}


# --------------------------------------------------------------------------- #
# Chart
# --------------------------------------------------------------------------- #

COLOURS = ((31, 119, 180), (214, 39, 40), (44, 160, 44), (148, 103, 189), (255, 127, 14), (23, 190, 207))


def chart(series: dict[str, list[tuple[str, float]]], target: Path, title: str = "Estimated 1RM (kg)",
          width: int = 1000, height: int = 520) -> Path:
    """Lines of values per day (dates on the x axis in proportion), one colour per series, with a legend."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.load_default(size=14)
    except TypeError:
        font = ImageFont.load_default()
    points = [(date.fromisoformat(d), v) for values in series.values() for d, v in values]
    if not points:
        raise ValueError("nothing to draw")
    first, last = min(p[0] for p in points), max(p[0] for p in points)
    low, high = min(p[1] for p in points), max(p[1] for p in points)
    if high - low < 1e-9:
        low, high = low - 1, high + 1
    pad = (high - low) * 0.08
    low, high = low - pad, high + pad
    left, right, top, bottom = 70, 20, 40, 60
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    draw.text((left, 10), title, fill="black", font=font)
    span_days = max((last - first).days, 1)

    def xy(day: date, value: float) -> tuple[float, float]:
        x = left + (day - first).days / span_days * (width - left - right)
        y = top + (high - value) / (high - low) * (height - top - bottom)
        return x, y

    for step in range(6):
        value = low + (high - low) * step / 5
        _, y = xy(first, value)
        draw.line((left, y, width - right, y), fill=(225, 225, 225))
        draw.text((5, y - 7), f"{value:.1f}", fill="black", font=font)
    draw.text((left, height - bottom + 8), first.isoformat(), fill="black", font=font)
    draw.text((width - right - 90, height - bottom + 8), last.isoformat(), fill="black", font=font)
    for index, (name, values) in enumerate(series.items()):
        colour = COLOURS[index % len(COLOURS)]
        coords = [xy(date.fromisoformat(d), v) for d, v in sorted(values)]
        if len(coords) > 1:
            draw.line(coords, fill=colour, width=2)
        for x, y in coords:
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=colour)
        draw.text((left + 10 + index * 160, height - 25), name[:22], fill=colour, font=font)
    image.save(target)
    return target
