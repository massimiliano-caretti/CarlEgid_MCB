"""
Garmin Connect: the ONLINE channel (the unofficial `garminconnect` library, only when installed, only after the user's
OK through engine/domains/framework/online.py), and the OFFLINE readers of the data the user exports from Garmin Connect.

Online (ConnectSession)
  - credentials are secrets (engine/integrations/channels/base.py SecretStore): the environment variables
    CARLEGID_GARMIN_EMAIL / CARLEGID_GARMIN_PASSWORD or the files data/secrets/garmin_email and
    data/secrets/garmin_password (readable only by the user); after the first login the library's tokens are kept in
    data/secrets/garmin_tokens (0700) and the password is no longer needed. Nothing secret reaches a prompt or a log;
  - multi-factor authentication: login() returns "needs_mfa" and keeps the half-done login in memory; the tool asks
    the user for the code and calls login(mfa_code=...);
  - sync(days): per day the daily summary (steps, resting heart rate, stress, Body Battery, calories, intensity
    minutes, SpO2, respiration), sleep (stages, score), HRV (last night, weekly, status), training readiness,
    VO2max, weight; then the activities of the range (summary values; the original FIT files only when asked).
    Every library call is guarded: a call missing in the installed version or failing is reported, not hidden;
  - upload_workout(json): a workout built by workouts.connect_workout (sent only after the user's confirmation).
  The library talks to Garmin's servers the way the Connect app does; Garmin may change them and break it.

Offline exports ("Export your data" on garmin.com, or the CSV of the Activities page)
  - *_sleepData.json, UDSFile_*.json (daily summaries), *_summarizedActivities.json (DI_CONNECT folders);
  - Activities.csv (columns matched by name: Activity Type, Date, Title, Distance, Time, Avg HR, Max HR, Calories,
    Total Ascent; a bare "Distance" is km unless the header names the unit, e.g. "Distance (mi)").
  Every distance is stored, returned and shown in METRES (the owner, 2026-10-19), whatever unit the source used.
  Unknown files are listed as skipped.
"""

from __future__ import annotations

import csv
import json
import os
import re
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from engine.domains.everyday.garmin.health_fit import derive_days
from engine.domains.everyday.garmin.store import HRV_STATUS_CODES, GarminStore, to_ts

SOURCE = "garmin_connect"
EXPORT_SOURCE = "connect_export"
TOKEN_DIR = "garmin_tokens"
EMAIL_FILE, PASSWORD_FILE = "garmin_email", "garmin_password"
EMAIL_ENV, PASSWORD_ENV = "CARLEGID_GARMIN_EMAIL", "CARLEGID_GARMIN_PASSWORD"


class ConnectError(RuntimeError):
    """A login or a call to Garmin Connect failed (the text is safe to show: no secret in it)."""


def secrets(data_dir: Path):
    from engine.integrations.channels.base import SecretStore

    folder = Path(data_dir) / "secrets"
    return SecretStore(folder, EMAIL_FILE, EMAIL_ENV), SecretStore(folder, PASSWORD_FILE, PASSWORD_ENV)


def token_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "secrets" / TOKEN_DIR


def has_tokens(data_dir: Path) -> bool:
    folder = token_dir(data_dir)
    return folder.is_dir() and any(folder.iterdir())


def credentials_help(data_dir: Path) -> str:
    folder = Path(data_dir) / "secrets"
    return (f"Garmin Connect credentials are not set. The user saves them as secrets (never in the chat): the "
            f"environment variables {EMAIL_ENV} and {PASSWORD_ENV}, or the files {folder / EMAIL_FILE} and "
            f"{folder / PASSWORD_FILE} (one line each, readable only by the user: chmod 600). After the first login "
            "CarlEgid keeps the session tokens and the password file can be removed by the user.")


# --------------------------------------------------------------------------- #
# Online
# --------------------------------------------------------------------------- #

_pending_mfa: dict[str, Any] = {}           # half-done logins waiting for the user's MFA code (memory only)
_lock = threading.Lock()


class ConnectSession:
    """One logged-in client of the garminconnect library (module injected by the tests)."""

    def __init__(self, data_dir: Path, module=None):
        self.data_dir = Path(data_dir)
        self.module = module
        self.client = None

    def _library(self):
        if self.module is None:
            import garminconnect                                # optional: checked by the tool before
            self.module = garminconnect
        return self.module

    def _save_tokens(self) -> None:
        folder = token_dir(self.data_dir)
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder, 0o700)
        # garminconnect >= 0.3.0 dropped garth (deprecated): its own token client is Garmin().client and dump(path)
        # writes garmin_tokens.json there; `.garth` is gone, so only looking for it saved nothing and every login
        # asked for the password (and the MFA code) again (CN-8 2026-10-29: README "Upgrading from 0.2.x (garth)",
        # https://github.com/cyberjunky/python-garminconnect/releases/tag/0.3.0). garth stays for 0.2.x installs.
        native = getattr(self.client, "client", None)
        if native is not None and hasattr(native, "dump"):
            native.dump(str(folder))
            return
        garth = getattr(self.client, "garth", None)
        if garth is not None and hasattr(garth, "dump"):
            garth.dump(str(folder))

    def login(self, mfa_code: str = "") -> str:
        """"ok", or "needs_mfa" (call again with the code). ConnectError when it fails."""
        library = self._library()
        key = str(self.data_dir)
        try:
            if mfa_code:
                with _lock:
                    pending = _pending_mfa.pop(key, None)
                if pending is None:
                    raise ConnectError("no login is waiting for a code: start the login again")
                client, state = pending
                client.resume_login(state, mfa_code.strip())
                self.client = client
                self._save_tokens()
                return "ok"
            if has_tokens(self.data_dir):
                client = library.Garmin()
                try:
                    client.login(str(token_dir(self.data_dir)))
                    self.client = client
                    return "ok"
                except Exception:
                    pass                                         # expired tokens: log in with the password
            email, password = (store.token() for store in secrets(self.data_dir))
            if not email or not password:
                raise ConnectError(credentials_help(self.data_dir))
            client = library.Garmin(email=email, password=password, return_on_mfa=True)
            result = client.login()
            if isinstance(result, tuple) and result and result[0] == "needs_mfa":
                with _lock:
                    _pending_mfa[key] = (client, result[1])
                return "needs_mfa"
            self.client = client
            self._save_tokens()
            return "ok"
        except ConnectError:
            raise
        except Exception as exc:                                 # the library's own errors: no secret in them
            raise ConnectError(f"Garmin Connect login failed: {type(exc).__name__}: {_safe(exc)}") from None

    def call(self, method: str, *args, problems: list[str] | None = None):
        function = getattr(self.client, method, None)
        if function is None:
            if problems is not None:
                problems.append(f"{method}: not in the installed garminconnect version")
            return None
        try:
            return function(*args)
        except Exception as exc:
            if problems is not None:
                problems.append(f"{method}: {type(exc).__name__}: {_safe(exc)}")
            return None

    def upload_workout(self, workout: dict) -> Any:
        problems: list[str] = []
        result = self.call("upload_workout", workout, problems=problems)
        if problems:
            raise ConnectError("; ".join(problems))
        return result


def _safe(exc: Exception) -> str:
    """An exception text without anything that looks like a credential."""
    text = str(exc)[:300]
    return re.sub(r"(password|token|ticket|cookie)\S*\s*[:=]\s*\S+", r"\1=***", text, flags=re.IGNORECASE)


def _get(data, *path, default=None):
    for key in path:
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict):
            return default
        data = data.get(key)
    return default if data is None else data


def sync(session: ConnectSession, store: GarminStore, first: date, last: date, activities: bool = True,
         progress: Callable[[str], None] | None = None) -> dict:
    """Daily values and activities of [first, last] into the store; returns counts and the problems met."""
    problems: list[str] = []
    stored = 0
    days: set[str] = set()
    day = first
    while day <= last:
        iso = day.isoformat()
        if progress:
            progress(iso)
        stats = session.call("get_stats", iso, problems=problems) or {}
        values = {"steps": _get(stats, "totalSteps"), "resting_hr": _get(stats, "restingHeartRate"),
                  "stress_avg": _get(stats, "averageStressLevel"),
                  "body_battery_max": _get(stats, "bodyBatteryHighestValue"),
                  "body_battery_min": _get(stats, "bodyBatteryLowestValue"),
                  "calories": _get(stats, "totalKilocalories"), "active_calories": _get(stats, "activeKilocalories"),
                  "spo2_avg": _get(stats, "averageSpo2"), "respiration_avg": _get(stats, "avgWakingRespirationValue"),
                  "floors": _get(stats, "floorsAscended"), "distance": _get(stats, "totalDistanceMeters")}
        moderate, vigorous = _get(stats, "moderateIntensityMinutes"), _get(stats, "vigorousIntensityMinutes")
        if moderate is not None or vigorous is not None:
            values["intensity_minutes"] = (moderate or 0) + 2 * (vigorous or 0)
        if values["stress_avg"] is not None and values["stress_avg"] < 0:
            values["stress_avg"] = None
        sleep = _get(session.call("get_sleep_data", iso, problems=problems) or {}, "dailySleepDTO", default={})
        for key, metric in (("sleepTimeSeconds", "sleep_total_min"), ("deepSleepSeconds", "sleep_deep_min"),
                            ("lightSleepSeconds", "sleep_light_min"), ("remSleepSeconds", "sleep_rem_min"),
                            ("awakeSleepSeconds", "sleep_awake_min")):
            if sleep.get(key) is not None:
                values[metric] = round(sleep[key] / 60, 1)
        values["sleep_score"] = _get(sleep, "sleepScores", "overall", "value")
        hrv = _get(session.call("get_hrv_data", iso, problems=problems) or {}, "hrvSummary", default={})
        values["hrv_last_night"] = hrv.get("lastNightAvg")
        values["hrv_weekly"] = hrv.get("weeklyAvg")
        status = str(hrv.get("status") or "").lower()
        values["hrv_status"] = HRV_STATUS_CODES.get(status) if status else None
        readiness = session.call("get_training_readiness", iso, problems=problems)
        values["training_readiness"] = _get(readiness, "score")
        values["vo2max"] = _get(session.call("get_max_metrics", iso, problems=problems), "generic",
                                "vo2MaxPreciseValue")
        weight = _get(session.call("get_body_composition", iso, iso, problems=problems) or {}, "dateWeightList")
        if isinstance(weight, list) and weight:
            grams = weight[-1].get("weight")
            values["weight"] = grams / 1000 if grams else None
            values["body_fat"] = weight[-1].get("bodyFat")
        for metric, value in values.items():
            if value is not None and store.put_daily(iso, metric, float(value), SOURCE):
                stored += 1
        days.add(iso)
        day += timedelta(days=1)
    added = 0
    if activities:
        for item in session.call("get_activities_by_date", first.isoformat(), last.isoformat(),
                                 problems=problems) or []:
            row = connect_activity(item)
            if row:
                store.put_activity(row, prefer_existing=True)
                added += 1
    derive_days(store, days)
    unique = list(dict.fromkeys(problems))
    return {"daily_values": stored, "activities": added, "days": len(days), "problems": unique[:20]}


def _parse_time(text) -> datetime | None:
    if isinstance(text, (int, float)):
        return datetime.fromtimestamp(text / 1000 if text > 1e11 else text, timezone.utc)
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "").replace(" ", "T"))
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


def connect_activity(item: dict) -> dict | None:
    start = _parse_time(item.get("startTimeGMT") or item.get("startTimeGmt"))
    if start is None:
        return None
    sport = _get(item, "activityType", "typeKey") or item.get("activityType") or item.get("sportType") or ""
    return {"id": f"act:{to_ts(start)}", "start": to_ts(start), "sport": str(sport).lower(),
            "name": item.get("activityName") or item.get("name") or "", "duration_s": item.get("duration"),
            "distance_m": item.get("distance"), "avg_hr": item.get("averageHR") or item.get("avgHr"),
            "max_hr": item.get("maxHR") or item.get("maxHr"), "calories": item.get("calories"),
            "ascent_m": item.get("elevationGain"), "training_effect": item.get("aerobicTrainingEffect"),
            "anaerobic_effect": item.get("anaerobicTrainingEffect"),
            "training_load": item.get("activityTrainingLoad"), "source": SOURCE}


# --------------------------------------------------------------------------- #
# Offline: the Garmin Connect data export
# --------------------------------------------------------------------------- #

def _plain_number(text: str) -> str:
    """
    A number of the export in the user's locale, written with "." as the decimal point: "5,23" (Italian km) is 5.23,
    "1,234" / "1.234.567" are thousands, "1.234,5" and "1,234.5" both 1234.5. A clock time ("1:02:03") is left as is.
    """
    if ":" in text:
        return text.replace(",", "")
    if "," in text and "." in text:                  # the last separator is the decimal point
        thousands = "." if text.rfind(",") > text.rfind(".") else ","
        return text.replace(thousands, "").replace(",", ".")
    if "," in text:
        return text.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+", text) else text.replace(",", ".")
    if re.fullmatch(r"-?\d{1,3}(\.\d{3}){2,}", text):  # 1.234.567: Italian thousands
        return text.replace(".", "")
    return text


def _number(value) -> float | None:
    if value in (None, "", "--"):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = _plain_number(str(value).strip())
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}(\.\d+)?", text):
        seconds = 0.0
        for part in text.split(":"):
            seconds = seconds * 60 + float(part)
        return seconds
    try:
        return float(text)
    except ValueError:
        return None


def import_export(paths: list[Path], store: GarminStore) -> dict:
    """Reads Garmin Connect export files (JSON / CSV, or folders holding them); returns counts and skipped files."""
    files: list[Path] = []
    for path in paths:
        path = Path(path)
        if path.is_dir():
            files += [p for p in sorted(path.rglob("*")) if p.suffix.lower() in (".json", ".csv")]
        else:
            files.append(path)
    counts = {"daily_values": 0, "activities": 0, "files": 0}
    skipped: list[str] = []
    days: set[str] = set()
    for path in files[:5000]:
        name = path.name.lower()
        try:
            if name.endswith(".csv"):
                added = _activities_csv(path, store)
                if added is None:
                    skipped.append(path.name)
                    continue
                counts["activities"] += added
            elif name.endswith("sleepdata.json"):
                for item in _json_list(path):
                    day = str(item.get("calendarDate") or "")[:10]
                    if not day:
                        continue
                    for key, metric in (("deepSleepSeconds", "sleep_deep_min"), ("lightSleepSeconds", "sleep_light_min"),
                                        ("remSleepSeconds", "sleep_rem_min"), ("awakeSleepSeconds", "sleep_awake_min")):
                        if item.get(key) is not None:
                            counts["daily_values"] += store.put_daily(day, metric, item[key] / 60, EXPORT_SOURCE)
                    asleep = sum(item.get(k) or 0 for k in ("deepSleepSeconds", "lightSleepSeconds", "remSleepSeconds"))
                    if asleep:
                        counts["daily_values"] += store.put_daily(day, "sleep_total_min", asleep / 60, EXPORT_SOURCE)
                    score = _get(item, "sleepScores", "overallScore")
                    if score is not None:
                        counts["daily_values"] += store.put_daily(day, "sleep_score", score, EXPORT_SOURCE)
                    days.add(day)
            elif name.startswith("udsfile") and name.endswith(".json"):
                for item in _json_list(path):
                    day = str(item.get("calendarDate") or "")[:10]
                    if not day:
                        continue
                    stress = next((a.get("averageStressLevel") for a in _get(item, "allDayStress", "aggregatorList",
                                                                              default=[]) or []
                                   if isinstance(a, dict) and a.get("type") == "TOTAL"), None)
                    battery = {s.get("bodyBatteryStatType"): s.get("statsValue")
                               for s in _get(item, "bodyBattery", "bodyBatteryStatList", default=[]) or []
                               if isinstance(s, dict)}
                    for metric, value in (("steps", item.get("totalSteps")), ("resting_hr", item.get("restingHeartRate")),
                                          ("calories", item.get("totalKilocalories")),
                                          ("active_calories", item.get("activeKilocalories")),
                                          ("stress_avg", stress if stress is None or stress >= 0 else None),
                                          ("body_battery_max", battery.get("HIGHEST")),
                                          ("body_battery_min", battery.get("LOWEST"))):
                        if value is not None:
                            counts["daily_values"] += store.put_daily(day, metric, value, EXPORT_SOURCE)
                    days.add(day)
            elif name.endswith("summarizedactivities.json"):
                for block in _json_list(path):
                    for item in (block.get("summarizedActivitiesExport") or [block]) if isinstance(block, dict) else []:
                        start = _parse_time(item.get("startTimeGmt"))
                        if start is None:
                            continue
                        # the export's units: duration in ms, distance and climb in cm
                        row = {"id": f"act:{to_ts(start)}", "start": to_ts(start),
                               "sport": str(item.get("activityType") or item.get("sportType") or "").lower(),
                               "name": item.get("name") or "",
                               "duration_s": (item.get("duration") or 0) / 1000 or None,
                               "distance_m": (item.get("distance") or 0) / 100 or None,
                               "avg_hr": item.get("avgHr"), "max_hr": item.get("maxHr"),
                               "calories": item.get("calories"),
                               "ascent_m": (item.get("elevationGain") or 0) / 100 or None,
                               "training_effect": item.get("aerobicTrainingEffect"),
                               "anaerobic_effect": item.get("anaerobicTrainingEffect"),
                               "training_load": item.get("activityTrainingLoad"), "source": EXPORT_SOURCE}
                        store.put_activity(row, prefer_existing=True)
                        counts["activities"] += 1
            else:
                skipped.append(path.name)
                continue
            counts["files"] += 1
        except (OSError, ValueError) as exc:
            skipped.append(f"{path.name} ({exc})")
    derive_days(store, days)
    return {**counts, "skipped": skipped[:50], "days": len(days)}


def _json_list(path: Path) -> list:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data if isinstance(data, list) else [data]


CSV_COLUMNS = {"sport": ("activity type",), "date": ("date", "start time"), "name": ("title", "activity name"),
               "distance": ("distance",), "time": ("time", "duration", "elapsed time"), "avg_hr": ("avg hr",),
               "max_hr": ("max hr",), "calories": ("calories",), "ascent": ("total ascent", "elev gain")}


# Metres per distance unit named in a header ("Distance (mi)"); a bare "Distance" is km (Garmin Connect's export).
DISTANCE_UNITS = {"km": 1000.0, "kilometers": 1000.0, "kilometres": 1000.0, "mi": 1609.344, "mile": 1609.344,
                  "miles": 1609.344, "m": 1.0, "meters": 1.0, "metres": 1.0, "yd": 0.9144, "yards": 0.9144}
_HEADER_UNIT = re.compile(r"^(.*?)\s*\(([^)]*)\)$")


def _activities_csv(path: Path, store: GarminStore) -> int | None:
    """
    Garmin Connect's Activities.csv; None when the file is not that CSV. The source values are km unless the header
    names another unit ("Distance (mi)", "Distance (m)"; an unknown unit is not read as a distance); without a stated
    unit a swim over 50 is in metres (Garmin's pool swims). Whatever the source unit, distance_m is stored in metres.
    """
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers, units = {}, {}
        for header in reader.fieldnames or []:
            name, unit = header.strip().lower(), None
            if match := _HEADER_UNIT.match(name):
                name, unit = match.group(1), match.group(2).strip()
            headers.setdefault(name, header)
            units.setdefault(name, unit)
        column = {key: next((headers[n] for n in names if n in headers), None) for key, names in CSV_COLUMNS.items()}
        stated_unit = next((units[n] for n in CSV_COLUMNS["distance"] if n in headers), None)
        metres_per_unit = DISTANCE_UNITS.get(stated_unit or "km")
        if metres_per_unit is None:
            column["distance"] = None
        if not column["date"] or not column["sport"]:
            return None
        added = 0
        for row in reader:
            start = _parse_time(row.get(column["date"]) or "")
            if start is None:
                continue
            start = start.replace(tzinfo=store.zone)                         # the CSV's times are local
            distance = _number(row.get(column["distance"])) if column["distance"] else None
            sport = str(row.get(column["sport"]) or "").strip().lower().replace(" ", "_")
            if distance is not None:
                # Garmin writes pool swims in metres in the same km column ("1,500"): no swim is 50 km long
                metres = 1.0 if stated_unit is None and "swim" in sport and distance > 50 else metres_per_unit
                distance *= metres
            store.put_activity({"id": f"act:{to_ts(start)}", "start": to_ts(start), "sport": sport,
                                "name": (row.get(column["name"]) or "") if column["name"] else "",
                                "duration_s": _number(row.get(column["time"])) if column["time"] else None,
                                "distance_m": distance,
                                "avg_hr": _number(row.get(column["avg_hr"])) if column["avg_hr"] else None,
                                "max_hr": _number(row.get(column["max_hr"])) if column["max_hr"] else None,
                                "calories": _number(row.get(column["calories"])) if column["calories"] else None,
                                "ascent_m": _number(row.get(column["ascent"])) if column["ascent"] else None,
                                "source": EXPORT_SOURCE}, prefer_existing=True)
            added += 1
    return added
