"""
Pre-production and shooting paperwork, computed from the screenplay (engine/domains/arts/film/screenplay.py) and from the data the
user gives, never invented:

  breakdown    per scene: cast speaking, characters named in the action, the elements tagged in Fountain notes
               ([[prop: knife; costume: red coat]]) and the CAPITALISED words of the action (the screenwriting
               convention for props, sounds and new characters: listed to check, not assumed)
  shot list    shots validated (shot sizes, movements), durations summed per scene and in total
  schedule     a stripboard: scenes grouped by location, INT / EXT and day / night, packed into shooting days of at
               most N eighths of a page (a scene is never split), cast per day, company moves counted
  call sheet   one shooting day as Markdown and PDF: what is not given is written "TBD", never guessed
  budget       quantity x units x rate per line, subtotals per category, contingency, grand total
  take log     slate / take records with durations from the timecodes, circled takes per shot
  storyboard   frames (images) with shot data laid out in a PDF, several per page (Pillow)
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta
from pathlib import Path

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.screenplay import Screenplay, eighths_text

CATEGORIES = ("cast", "extras", "props", "costumes", "makeup", "vehicles", "animals", "sfx", "vfx", "sound", "music",
              "set_dressing", "stunts", "weapons", "special_equipment", "notes")
CATEGORY_ALIASES = {"prop": "props", "costume": "costumes", "wardrobe": "costumes", "hair": "makeup", "mua": "makeup",
                    "vehicle": "vehicles", "car": "vehicles", "animal": "animals", "extra": "extras",
                    "background": "extras", "fx": "sfx", "special effects": "sfx", "visual effects": "vfx",
                    "set": "set_dressing", "set dressing": "set_dressing", "stunt": "stunts", "weapon": "weapons",
                    "equipment": "special_equipment", "oggetto": "props", "oggetti": "props", "costumi": "costumes",
                    "trucco": "makeup", "veicoli": "vehicles", "animali": "animals", "comparse": "extras",
                    "effetti": "sfx", "armi": "weapons", "musica": "music", "suono": "sound"}
NOT_ELEMENTS = {"INT", "EXT", "EST", "CUT", "TO", "FADE", "IN", "OUT", "V.O", "O.S", "O.C", "CONT'D", "CONTINUOUS",
                "LATER", "DAY", "NIGHT", "POV", "THE", "END", "A", "I", "OK", "TV", "CU", "ECU", "MS", "LS", "WS"}
SHOT_SIZES = {"EWS", "ELS", "WS", "LS", "FS", "MLS", "MS", "MCU", "CU", "ECU", "BCU", "OTS", "POV", "TWO SHOT",
              "THREE SHOT", "INSERT", "CUTAWAY", "ESTABLISHING", "AERIAL", "MASTER", "REACTION", "COWBOY"}
MOVEMENTS = {"STATIC", "PAN", "TILT", "DOLLY", "TRUCK", "PEDESTAL", "ZOOM", "HANDHELD", "STEADICAM", "GIMBAL", "CRANE",
             "JIB", "DRONE", "TRACKING", "PUSH IN", "PULL OUT", "WHIP PAN", "ARC", "DOLLY ZOOM", "RACK FOCUS"}
MAX_ROWS = 2000


def _caps_words(text: str) -> list[str]:
    found = []
    for match in re.finditer(r"\b[A-ZÀ-ÖØ-Þ][A-ZÀ-ÖØ-Þ'’\-]+(?:\s+[A-ZÀ-ÖØ-Þ][A-ZÀ-ÖØ-Þ'’\-]+)*\b", text):
        phrase = match.group(0).strip()
        if phrase.rstrip(".") not in NOT_ELEMENTS and len(phrase.replace(" ", "")) >= 3:
            found.append(phrase)
    return found


def _tagged(notes: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for note in notes:
        for part in re.split(r"[;\n]", note):
            if ":" not in part:
                continue
            key, _, values = part.partition(":")
            key = key.strip().lower()
            key = CATEGORY_ALIASES.get(key, key.replace(" ", "_"))
            if key not in CATEGORIES:
                continue
            for value in re.split(r",", values):
                if value.strip():
                    out.setdefault(key, []).append(value.strip())
    return out


def breakdown(script: Screenplay) -> dict:
    characters = script.characters()
    patterns = {name: re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE) for name in characters}
    scenes = []
    totals: dict[str, dict[str, list[str]]] = {}
    for scene in script.scenes:
        action = "\n".join(e.text for e in scene.elements if e.kind == "action")
        speaking = scene.speaking()
        mentioned = [n for n, p in patterns.items() if n not in speaking and p.search(action)]
        tagged = _tagged([n for e in scene.elements for n in e.notes])
        upper_names = {n.upper() for n in characters}
        capitalised = [w for w in dict.fromkeys(_caps_words(action)) if w.upper() not in upper_names]
        number = scene.number or str(scene.index)
        row = {"scene": number, "heading": scene.heading, "int_ext": scene.int_ext, "location": scene.location,
               "time": scene.time, "length_eighths": scene.eighths, "length": eighths_text(scene.eighths),
               "cast": speaking, "non_speaking_named": mentioned, **tagged,
               "capitalised_to_check": capitalised}
        scenes.append(row)
        for name in [*speaking, *mentioned]:
            totals.setdefault("cast", {}).setdefault(name, []).append(number)
        for key, values in tagged.items():
            for value in values:
                totals.setdefault(key, {}).setdefault(value, []).append(number)
    return {"scenes": scenes,
            "by_element": {k: [{"item": item, "scenes": nums} for item, nums in v.items()] for k, v in totals.items()},
            "note": "Elements come from [[category: item]] notes and the cast from the dialogue; CAPITALISED words are "
                    "candidates to check (props, sounds or new characters by convention), not facts."}


def breakdown_csv(result: dict) -> str:
    buffer = io.StringIO()
    keys = ["scene", "heading", "int_ext", "location", "time", "length", "cast", "non_speaking_named",
            *[c for c in CATEGORIES if c != "cast"], "capitalised_to_check"]
    writer = csv.writer(buffer)
    writer.writerow(keys)
    for row in result["scenes"]:
        writer.writerow(["; ".join(row.get(k) or []) if isinstance(row.get(k, ""), list) else row.get(k, "")
                         for k in keys])
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Shot list
# --------------------------------------------------------------------------- #

def _seconds(value) -> float:
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().lower().rstrip("s")
    if ":" in text:
        parts = [float(p) for p in text.split(":")]
        total = 0.0
        for part in parts:
            total = total * 60 + part
        return total
    try:
        return float(text)
    except ValueError as exc:
        raise FilmError(f"duration not understood: {value} (seconds or mm:ss)") from exc


def _shot_letter(scene: str, number: int) -> str:
    """1A ... 1Z, then 1AA, 1AB... (the number-th shot of the scene)."""
    letters = ""
    while number > 0:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return f"{scene}{letters}"


def shot_list(shots: list[dict]) -> dict:
    if not shots:
        raise FilmError("give the shots: [{scene, shot, size, lens, movement, description, duration_s}]")
    if len(shots) > MAX_ROWS:
        raise FilmError(f"at most {MAX_ROWS} shots")
    rows, warnings, per_scene = [], [], {}
    letters: dict[str, int] = {}                       # default shot names count within each scene: 1A, 1B, 2A...
    for index, shot in enumerate(shots, 1):
        size = str(shot.get("size") or shot.get("type") or "").strip().upper()
        movement = str(shot.get("movement") or "STATIC").strip().upper()
        if size and size not in SHOT_SIZES:
            warnings.append(f"shot {index}: size '{size}' is not a standard shot size ({', '.join(sorted(SHOT_SIZES))})")
        if movement and movement not in MOVEMENTS:
            warnings.append(f"shot {index}: movement '{movement}' is not a standard camera move")
        seconds = _seconds(shot.get("duration_s", shot.get("duration")))
        scene = str(shot.get("scene") or "")
        per_scene[scene] = per_scene.get(scene, 0.0) + seconds
        letters[scene] = letters.get(scene, 0) + 1
        rows.append({"#": index, "scene": scene, "shot": str(shot.get("shot") or _shot_letter(scene, letters[scene])),
                     "size": size, "angle": str(shot.get("angle") or ""), "lens_mm": shot.get("lens_mm", shot.get("lens", "")),
                     "movement": movement, "description": str(shot.get("description") or ""),
                     "duration_s": round(seconds, 2), "setup": str(shot.get("setup") or ""),
                     "notes": str(shot.get("notes") or "")})
    total = sum(per_scene.values())
    setups = len({(r["scene"], r["setup"] or r["#"]) for r in rows})
    return {"shots": rows, "per_scene_s": {k: round(v, 2) for k, v in per_scene.items()},
            "total_s": round(total, 2), "total": f"{round(total * 10) // 600}:{(round(total * 10) % 600) / 10:04.1f}", "setups": setups,
            "warnings": warnings}


def rows_csv(rows: list[dict]) -> str:
    buffer = io.StringIO()
    if rows:
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "; ".join(v) if isinstance(v, list) else v for k, v in row.items()})
    return buffer.getvalue()


def markdown_table(rows: list[dict], keys: list[str] | None = None) -> str:
    if not rows:
        return ""
    keys = keys or list(rows[0])

    def cell(value) -> str:
        text = "; ".join(map(str, value)) if isinstance(value, list) else str(value)
        return text.replace("|", "\\|").replace("\n", " ")

    out = ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
    out += ["| " + " | ".join(cell(row.get(k, "")) for k in keys) + " |" for row in rows]
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# Schedule (stripboard)
# --------------------------------------------------------------------------- #

def _work_dates(start: str, count: int, work_days: list[int]) -> list[str]:
    try:
        day = date.fromisoformat(start)
    except ValueError as exc:
        raise FilmError(f"start_date must be YYYY-MM-DD: {start}") from exc
    days = sorted({int(d) for d in work_days if 0 <= int(d) <= 6}) or [0, 1, 2, 3, 4]
    out = []
    while len(out) < count:
        if day.weekday() in days:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def schedule(script: Screenplay, max_eighths_per_day: int = 40, start_date: str = "",
             work_days: list[int] | None = None, order: str = "location") -> dict:
    if not script.scenes:
        raise FilmError("the screenplay has no scene headings")
    max_eighths = max(1, int(max_eighths_per_day))
    scenes = list(script.scenes)
    if order == "location":
        # Day exteriors first within a location (the light), then interiors, nights last
        first_seen = {}
        for scene in scenes:
            first_seen.setdefault(scene.location, len(first_seen))

        def night(scene) -> int:
            return 1 if scene.time in ("NIGHT", "NOTTE", "DUSK", "EVENING", "SERA") else 0

        scenes.sort(key=lambda s: (first_seen[s.location], night(s), 0 if s.int_ext == "EXT" else 1, s.index))
    elif order != "script":
        raise FilmError("order must be location | script")
    days: list[dict] = []
    current: dict | None = None
    for scene in scenes:
        if current is None or current["eighths"] + scene.eighths > max_eighths and current["scenes"]:
            current = {"day": len(days) + 1, "scenes": [], "eighths": 0, "locations": [], "cast": []}
            days.append(current)
        current["scenes"].append({"scene": scene.number or str(scene.index), "heading": scene.heading,
                                  "length": eighths_text(scene.eighths), "cast": scene.speaking()})
        current["eighths"] += scene.eighths
        if scene.location not in current["locations"]:
            current["locations"].append(scene.location)
        for name in scene.speaking():
            if name not in current["cast"]:
                current["cast"].append(name)
    dates = _work_dates(start_date, len(days), work_days or [0, 1, 2, 3, 4]) if start_date else []
    for index, day in enumerate(days):
        day["company_moves"] = max(0, len(day["locations"]) - 1)
        day["pages"] = eighths_text(day["eighths"])
        if dates:
            day["date"] = dates[index]
        oversize = [s for s in day["scenes"] if len(day["scenes"]) == 1 and day["eighths"] > max_eighths]
        if oversize:
            day["warning"] = f"one scene longer than the {eighths_text(max_eighths)}-page day: plan more days for it"
    cast_days: dict[str, int] = {}
    for day in days:
        for name in day["cast"]:
            cast_days[name] = cast_days.get(name, 0) + 1
    return {"days": days, "shooting_days": len(days), "pages_per_day_limit": eighths_text(max_eighths),
            "cast_days": cast_days, "company_moves": sum(d["company_moves"] for d in days),
            "method": "stripboard: grouped by location, day before night, exteriors first; days packed up to the "
                      "page limit without splitting a scene"}


# --------------------------------------------------------------------------- #
# Call sheet, budget, take log
# --------------------------------------------------------------------------- #

def call_sheet(info: dict, day: dict | None = None) -> tuple[str, list[tuple[str, list[str]]]]:
    """Markdown + the sections for the PDF. Fields the user did not give are 'TBD'."""

    def value(key: str) -> str:
        text = str(info.get(key) or "").strip()
        return text or "TBD"

    title = f"CALL SHEET - {value('production')} - Day {info.get('day') or (day or {}).get('day') or 'TBD'}"
    general = [f"Date: {value('date') if info.get('date') else (day or {}).get('date', 'TBD')}",
               f"Crew call: {value('crew_call')}", f"Shooting call: {value('shooting_call')}",
               f"Location(s): {value('location') if info.get('location') else ', '.join((day or {}).get('locations', [])) or 'TBD'}",
               f"Parking / base: {value('parking')}", f"Nearest hospital: {value('hospital')}",
               f"Weather: {value('weather')}", f"Sunrise / sunset: {value('sunrise')} / {value('sunset')}",
               f"Director: {value('director')}", f"Producer / AD contact: {value('contact')}"]
    scenes = [f"Sc. {s['scene']}  {s['heading']}  ({s['length']} pp)  cast: {', '.join(s['cast']) or '-'}"
              for s in (info.get("scenes") or (day or {}).get("scenes") or [])]
    calls = info.get("cast_calls") if isinstance(info.get("cast_calls"), dict) else {}
    cast_names = list(dict.fromkeys([*((day or {}).get("cast") or []), *calls]))
    cast = [f"{name}: call {calls.get(name) or 'TBD'}" for name in cast_names]
    crew = [f"{role}: {when}" for role, when in (info.get("crew_calls") or {}).items()] \
        if isinstance(info.get("crew_calls"), dict) else []
    notes = [str(n) for n in (info.get("notes") or [])] if isinstance(info.get("notes"), list) else \
        ([str(info["notes"])] if info.get("notes") else [])
    sections = [("General", general), ("Scenes", scenes or ["TBD"]), ("Cast", cast or ["TBD"]),
                ("Crew", crew or ["TBD"]), ("Notes / safety", notes or ["-"])]
    text = "# " + title + "\n\n" + "\n\n".join(f"## {name}\n\n" + "\n".join(f"- {line}" for line in lines)
                                               for name, lines in sections) + "\n"
    return text, [(title, [])] + sections


def budget(lines: list[dict], contingency_pct: float = 10.0, currency: str = "EUR") -> dict:
    if not lines:
        raise FilmError("give the budget lines: [{category, item, quantity, units, rate}]")
    if len(lines) > MAX_ROWS:
        raise FilmError(f"at most {MAX_ROWS} lines")
    rows, categories = [], {}
    for line in lines:
        try:
            quantity = float(line.get("quantity", 1) or 0)
            units = float(line.get("units", 1) or 0)
            rate = float(line.get("rate", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise FilmError(f"line '{line.get('item')}': quantity, units and rate must be numbers") from exc
        total = round(quantity * units * rate, 2)
        category = str(line.get("category") or "other")
        categories[category] = round(categories.get(category, 0.0) + total, 2)
        rows.append({"category": category, "item": str(line.get("item") or ""), "quantity": quantity,
                     "units": units, "unit_name": str(line.get("unit_name") or ""), "rate": rate, "total": total})
    subtotal = round(sum(categories.values()), 2)
    contingency = round(subtotal * float(contingency_pct) / 100.0, 2)
    return {"currency": currency, "lines": rows, "by_category": categories, "subtotal": subtotal,
            "contingency_pct": float(contingency_pct), "contingency": contingency,
            "total": round(subtotal + contingency, 2),
            "note": "rates are the user's: CarlEgid only computes the totals"}


def take_log(takes: list[dict], rate="25") -> dict:
    from engine.domains.arts.film.timecode import frames_to_seconds, to_frames

    if not takes:
        raise FilmError("give the takes: [{scene, shot, take, tc_in, tc_out, circled, notes}]")
    rows, shots = [], {}
    for take in takes[:MAX_ROWS]:
        duration = ""
        if take.get("tc_in") not in (None, "") and take.get("tc_out") not in (None, ""):
            frames = to_frames(take["tc_out"], rate) - to_frames(take["tc_in"], rate)
            if frames < 0:
                raise FilmError(f"take {take.get('scene')}/{take.get('shot')}/{take.get('take')}: out before in")
            duration = round(frames_to_seconds(frames, rate), 2)
        key = f"{take.get('scene', '')}/{take.get('shot', '')}"
        circled = bool(take.get("circled"))
        entry = shots.setdefault(key, {"takes": 0, "circled": []})
        entry["takes"] += 1
        if circled:
            entry["circled"].append(str(take.get("take", "")))
        rows.append({"slate": f"{take.get('scene', '')}{take.get('shot', '')}-{take.get('take', '')}",
                     "scene": str(take.get("scene", "")), "shot": str(take.get("shot", "")),
                     "take": str(take.get("take", "")), "camera": str(take.get("camera", "")),
                     "tc_in": str(take.get("tc_in", "")), "tc_out": str(take.get("tc_out", "")),
                     "duration_s": duration, "circled": "yes" if circled else "",
                     "sound_roll": str(take.get("sound_roll", "")), "notes": str(take.get("notes", ""))})
    return {"takes": rows, "per_shot": shots,
            "uncircled_shots": [k for k, v in shots.items() if not v["circled"]]}


# --------------------------------------------------------------------------- #
# PDFs (Pillow: storyboard pages, text pages)
# --------------------------------------------------------------------------- #

def _font(size: int):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in str(text).split("\n"):
        words, line = paragraph.split(), ""
        for word in words:
            trial = f"{line} {word}".strip()
            if draw.textlength(trial, font=font) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def text_pdf(sections: list[tuple[str, list[str]]], target: Path, dpi: int = 110) -> Path:
    """A plain A4 text PDF: the first section's name is the title, then headed lists."""
    from PIL import Image, ImageDraw

    width, height = int(8.27 * dpi), int(11.69 * dpi)
    margin, line_h = int(0.6 * dpi), int(dpi * 0.2)
    title_font, head_font, body_font = _font(int(dpi * 0.22)), _font(int(dpi * 0.16)), _font(int(dpi * 0.13))
    pages, state = [], {}

    def new_page():
        page = Image.new("RGB", (width, height), "white")
        pages.append(page)
        state.update(draw=ImageDraw.Draw(page), y=margin)

    def room(needed: int):
        if state["y"] + needed > height - margin:
            new_page()

    new_page()
    for index, (name, lines) in enumerate(sections):
        font = title_font if index == 0 else head_font
        room(line_h * 2)
        state["draw"].text((margin, state["y"]), name, fill="black", font=font)
        state["y"] += int(line_h * (1.8 if index == 0 else 1.4))
        for line in lines:
            for part in _wrap(state["draw"], "• " + line, body_font, width - 2 * margin):
                room(line_h)
                state["draw"].text((margin, state["y"]), part, fill="black", font=body_font)
                state["y"] += line_h
        state["y"] += line_h // 2
    pages[0].save(target, "PDF", resolution=dpi, save_all=True, append_images=pages[1:])
    return target


def storyboard_pdf(frames: list[dict], target: Path, title: str = "", columns: int = 2, rows: int = 3,
                   dpi: int = 110) -> Path:
    """frames: [{image: Path or None, shot, size, movement, duration_s, caption}] -> a landscape A4 PDF."""
    from PIL import Image, ImageDraw

    if not frames:
        raise FilmError("give the storyboard frames")
    columns, rows = max(1, min(4, int(columns))), max(1, min(4, int(rows)))
    width, height = int(11.69 * dpi), int(8.27 * dpi)
    margin, gap = int(0.4 * dpi), int(0.15 * dpi)
    header = int(0.45 * dpi)
    caption_h = int(0.75 * dpi)
    cell_w = (width - 2 * margin - (columns - 1) * gap) // columns
    cell_h = (height - 2 * margin - header - (rows - 1) * gap) // rows
    image_h = max(10, cell_h - caption_h)
    per_page = columns * rows
    small, title_font = _font(int(dpi * 0.12)), _font(int(dpi * 0.2))
    pages = []
    for start in range(0, len(frames), per_page):
        page = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(page)
        draw.text((margin, margin), f"{title or 'Storyboard'}  -  page {start // per_page + 1}", fill="black",
                  font=title_font)
        for offset, frame in enumerate(frames[start:start + per_page]):
            col, row = offset % columns, offset // columns
            x = margin + col * (cell_w + gap)
            y = margin + header + row * (cell_h + gap)
            box = (x, y, x + cell_w, y + image_h)
            draw.rectangle(box, outline="black", width=2)
            path = frame.get("image")
            if path:
                with Image.open(path) as source:
                    picture = source.convert("RGB")
                    picture.thumbnail((cell_w - 4, image_h - 4))
                    page.paste(picture, (x + (cell_w - picture.width) // 2, y + (image_h - picture.height) // 2))
            else:
                draw.text((x + 8, y + 8), "(no image)", fill=(120, 120, 120), font=small)
            facts = "  ".join(t for t in (f"#{start + offset + 1}", str(frame.get("shot") or ""),
                                          str(frame.get("size") or ""), str(frame.get("movement") or ""),
                                          f"{frame['duration_s']}s" if frame.get("duration_s") else "") if t)
            lines = [facts, *_wrap(draw, str(frame.get("caption") or ""), small, cell_w)]
            for number, line in enumerate(lines[:4]):
                draw.text((x, y + image_h + 4 + number * int(dpi * 0.16)), line, fill="black", font=small)
        pages.append(page)
    pages[0].save(target, "PDF", resolution=dpi, save_all=True, append_images=pages[1:])
    return target
