"""
A pure parser of the Garmin FIT protocol (Flexible and Interoperable Data Transfer), standard library only.

File layout: a 12- or 14-byte header (header size, protocol version, profile version, data size, ".FIT", optional
header CRC), the data records, a 2-byte CRC of everything before it; several FIT files may be chained back to back.
Each record starts with a header byte:
  normal header       bit 7 = 0; bit 6 = 1 for a definition message, 0 for a data message; bit 5 (definitions only)
                      = the definition also lists developer fields; bits 0-3 = the local message type (0-15)
  compressed time     bit 7 = 1; bits 5-6 = local message type (0-3); bits 0-4 = a time offset in seconds from the
                      last full timestamp (with roll-over every 32 s)
A definition message binds a local type to a global message number (file_id = 0, session = 18, lap = 19,
record = 20, event = 21, activity = 34...), the byte order (architecture byte) and the fields: (number, size, base
type). Developer fields (FIT 2.0) are described by their own developer-data messages: CarlEgid skips their bytes
(their sizes come with the definition) and counts them, which is always safe. A data message carries the values in
the defined order; a field whose size is a multiple of its base type is an array; all-ones (or zero for the "z"
types) means "invalid".

Decoding of the common fields follows the FIT profile: scale and offset (value / scale - offset), units,
semicircles to degrees (x 180 / 2^31), timestamps in seconds since 1989-12-31 00:00 UTC, and the enums the
activity summary needs (sport, sub-sport, manufacturer, lap trigger, intensity). The health and training messages of
a watch's other files (monitoring, sleep levels and assessment, HRV status and values, stress, SpO2, respiration,
weight, user profile, strength sets, workouts and their steps) are decoded too: engine/domains/everyday/garmin reads them; values the
profile scales by sub-field (the monitoring "cycles" are steps when walking / running) are left raw for that reader.
Unknown messages and fields stay available by number. CRCs are checked (header and file) and a mismatch is reported, not hidden; a truncated file
is read up to its last complete record, with a note.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from engine.formats.geodata.model import GeoError

FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)
SEMICIRCLE_DEGREES = 180.0 / 2 ** 31
MAX_FIT_BYTES = 256 * 1024 * 1024
MAX_MESSAGES = 5_000_000

CRC_TABLE = (0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
             0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400)


def crc16(data: bytes, crc: int = 0) -> int:
    """The FIT CRC-16 (the nibble-table algorithm of the FIT SDK)."""
    for byte in data:
        tmp = CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ CRC_TABLE[byte & 0xF]
        tmp = CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ CRC_TABLE[(byte >> 4) & 0xF]
    return crc


# base type number (low 5 bits) -> (struct code, size, invalid value); 7 = string, 13 = byte array
BASE_TYPES = {
    0: ("B", 1, 0xFF), 1: ("b", 1, 0x7F), 2: ("B", 1, 0xFF), 3: ("h", 2, 0x7FFF), 4: ("H", 2, 0xFFFF),
    5: ("i", 4, 0x7FFFFFFF), 6: ("I", 4, 0xFFFFFFFF), 7: ("s", 1, None), 8: ("f", 4, None), 9: ("d", 8, None),
    10: ("B", 1, 0x00), 11: ("H", 2, 0x0000), 12: ("I", 4, 0x00000000), 13: ("B", 1, 0xFF),
    14: ("q", 8, 0x7FFFFFFFFFFFFFFF), 15: ("Q", 8, 0xFFFFFFFFFFFFFFFF), 16: ("Q", 8, 0),
}

# Profile of the messages CarlEgid decodes: field number -> (name, scale, offset, units). Timestamps are the fields
# named *timestamp / *time_created / start_time; positions are named *position_lat / *position_long.
MESSAGES: dict[int, tuple[str, dict[int, tuple[str, float, float, str]]]] = {
    0: ("file_id", {0: ("type", 1, 0, ""), 1: ("manufacturer", 1, 0, ""), 2: ("product", 1, 0, ""),
                    3: ("serial_number", 1, 0, ""), 4: ("time_created", 1, 0, "s"), 8: ("product_name", 1, 0, "")}),
    12: ("sport", {0: ("sport", 1, 0, ""), 1: ("sub_sport", 1, 0, ""), 3: ("name", 1, 0, "")}),
    18: ("session", {253: ("timestamp", 1, 0, "s"), 2: ("start_time", 1, 0, "s"), 3: ("start_position_lat", 1, 0, "deg"),
                     4: ("start_position_long", 1, 0, "deg"), 5: ("sport", 1, 0, ""), 6: ("sub_sport", 1, 0, ""),
                     7: ("total_elapsed_time", 1000, 0, "s"), 8: ("total_timer_time", 1000, 0, "s"),
                     9: ("total_distance", 100, 0, "m"), 11: ("total_calories", 1, 0, "kcal"),
                     14: ("avg_speed", 1000, 0, "m/s"), 15: ("max_speed", 1000, 0, "m/s"),
                     16: ("avg_heart_rate", 1, 0, "bpm"), 17: ("max_heart_rate", 1, 0, "bpm"),
                     18: ("avg_cadence", 1, 0, "rpm"), 19: ("max_cadence", 1, 0, "rpm"),
                     20: ("avg_power", 1, 0, "W"), 21: ("max_power", 1, 0, "W"),
                     22: ("total_ascent", 1, 0, "m"), 23: ("total_descent", 1, 0, "m"), 26: ("num_laps", 1, 0, ""),
                     124: ("enhanced_avg_speed", 1000, 0, "m/s"), 125: ("enhanced_max_speed", 1000, 0, "m/s")}),
    19: ("lap", {253: ("timestamp", 1, 0, "s"), 0: ("event", 1, 0, ""), 1: ("event_type", 1, 0, ""),
                 2: ("start_time", 1, 0, "s"), 3: ("start_position_lat", 1, 0, "deg"),
                 4: ("start_position_long", 1, 0, "deg"), 5: ("end_position_lat", 1, 0, "deg"),
                 6: ("end_position_long", 1, 0, "deg"), 7: ("total_elapsed_time", 1000, 0, "s"),
                 8: ("total_timer_time", 1000, 0, "s"), 9: ("total_distance", 100, 0, "m"),
                 11: ("total_calories", 1, 0, "kcal"), 13: ("avg_speed", 1000, 0, "m/s"),
                 14: ("max_speed", 1000, 0, "m/s"), 15: ("avg_heart_rate", 1, 0, "bpm"),
                 16: ("max_heart_rate", 1, 0, "bpm"), 17: ("avg_cadence", 1, 0, "rpm"), 18: ("max_cadence", 1, 0, "rpm"),
                 19: ("avg_power", 1, 0, "W"), 20: ("max_power", 1, 0, "W"), 21: ("total_ascent", 1, 0, "m"),
                 22: ("total_descent", 1, 0, "m"), 23: ("intensity", 1, 0, ""), 24: ("lap_trigger", 1, 0, ""),
                 25: ("sport", 1, 0, ""), 110: ("enhanced_avg_speed", 1000, 0, "m/s"),
                 111: ("enhanced_max_speed", 1000, 0, "m/s")}),
    20: ("record", {253: ("timestamp", 1, 0, "s"), 0: ("position_lat", 1, 0, "deg"), 1: ("position_long", 1, 0, "deg"),
                    2: ("altitude", 5, 500, "m"), 3: ("heart_rate", 1, 0, "bpm"), 4: ("cadence", 1, 0, "rpm"),
                    5: ("distance", 100, 0, "m"), 6: ("speed", 1000, 0, "m/s"), 7: ("power", 1, 0, "W"),
                    13: ("temperature", 1, 0, "C"), 53: ("fractional_cadence", 128, 0, "rpm"),
                    73: ("enhanced_speed", 1000, 0, "m/s"), 78: ("enhanced_altitude", 5, 500, "m")}),
    21: ("event", {253: ("timestamp", 1, 0, "s"), 0: ("event", 1, 0, ""), 1: ("event_type", 1, 0, ""),
                   3: ("data", 1, 0, "")}),
    23: ("device_info", {253: ("timestamp", 1, 0, "s"), 0: ("device_index", 1, 0, ""), 2: ("manufacturer", 1, 0, ""),
                         4: ("product", 1, 0, ""), 27: ("product_name", 1, 0, "")}),
    34: ("activity", {253: ("timestamp", 1, 0, "s"), 0: ("total_timer_time", 1000, 0, "s"), 1: ("num_sessions", 1, 0, ""),
                      5: ("local_timestamp", 1, 0, "s")}),
    206: ("field_description", {}),
    207: ("developer_data_id", {}),
    # Health and training messages (engine/domains/everyday/garmin reads them: monitoring, sleep, HRV, stress, strength, workouts)
    3: ("user_profile", {1: ("gender", 1, 0, ""), 2: ("age", 1, 0, "years"), 3: ("height", 100, 0, "m"),
                         4: ("weight", 10, 0, "kg"), 8: ("resting_heart_rate", 1, 0, "bpm"),
                         11: ("default_max_heart_rate", 1, 0, "bpm")}),
    26: ("workout", {4: ("sport", 1, 0, ""), 6: ("num_valid_steps", 1, 0, ""), 8: ("wkt_name", 1, 0, ""),
                     11: ("sub_sport", 1, 0, "")}),
    27: ("workout_step", {254: ("message_index", 1, 0, ""), 0: ("wkt_step_name", 1, 0, ""),
                          1: ("duration_type", 1, 0, ""), 2: ("duration_value", 1, 0, ""),
                          3: ("target_type", 1, 0, ""), 4: ("target_value", 1, 0, ""),
                          5: ("custom_target_value_low", 1, 0, ""), 6: ("custom_target_value_high", 1, 0, ""),
                          7: ("intensity", 1, 0, ""), 8: ("notes", 1, 0, ""), 10: ("exercise_category", 1, 0, ""),
                          11: ("exercise_name", 1, 0, ""), 12: ("exercise_weight", 100, 0, "kg")}),
    30: ("weight_scale", {253: ("timestamp", 1, 0, "s"), 0: ("weight", 100, 0, "kg"), 1: ("percent_fat", 100, 0, "%"),
                          2: ("percent_hydration", 100, 0, "%"), 4: ("bone_mass", 100, 0, "kg"),
                          5: ("muscle_mass", 100, 0, "kg")}),
    55: ("monitoring", {253: ("timestamp", 1, 0, "s"), 1: ("calories", 1, 0, "kcal"), 2: ("distance", 100, 0, "m"),
                        3: ("cycles", 1, 0, "cycles"), 4: ("active_time", 1000, 0, "s"), 5: ("activity_type", 1, 0, ""),
                        11: ("local_timestamp", 1, 0, "s"), 19: ("active_calories", 1, 0, "kcal"),
                        26: ("timestamp_16", 1, 0, "s"), 27: ("heart_rate", 1, 0, "bpm"),
                        28: ("intensity_level", 10, 0, ""), 31: ("ascent", 1000, 0, "m"),
                        32: ("descent", 1000, 0, "m"), 33: ("moderate_activity_minutes", 1, 0, "min"),
                        34: ("vigorous_activity_minutes", 1, 0, "min")}),
    103: ("monitoring_info", {253: ("timestamp", 1, 0, "s"), 0: ("local_timestamp", 1, 0, "s"),
                              5: ("resting_metabolic_rate", 1, 0, "kcal/day")}),
    225: ("set", {254: ("timestamp", 1, 0, "s"), 0: ("duration", 1000, 0, "s"), 3: ("repetitions", 1, 0, ""),
                  4: ("weight", 16, 0, "kg"), 5: ("set_type", 1, 0, ""), 6: ("start_time", 1, 0, "s"),
                  7: ("category", 1, 0, ""), 8: ("category_subtype", 1, 0, ""), 10: ("message_index", 1, 0, ""),
                  11: ("wkt_step_index", 1, 0, "")}),
    227: ("stress_level", {0: ("stress_level_value", 1, 0, ""), 1: ("stress_level_time", 1, 0, "s")}),
    269: ("spo2_data", {253: ("timestamp", 1, 0, "s"), 0: ("reading_spo2", 1, 0, "%"),
                        1: ("reading_confidence", 1, 0, "")}),
    275: ("sleep_level", {253: ("timestamp", 1, 0, "s"), 0: ("sleep_level", 1, 0, "")}),
    297: ("respiration_rate", {253: ("timestamp", 1, 0, "s"), 0: ("respiration_rate", 100, 0, "breaths/min")}),
    346: ("sleep_assessment", {6: ("overall_sleep_score", 1, 0, ""), 11: ("awakenings_count", 1, 0, ""),
                               15: ("average_stress_during_sleep", 100, 0, "")}),
    370: ("hrv_status_summary", {253: ("timestamp", 1, 0, "s"), 0: ("weekly_average", 128, 0, "ms"),
                                 1: ("last_night_average", 128, 0, "ms"), 2: ("last_night_5_min_high", 128, 0, "ms"),
                                 3: ("baseline_low_upper", 128, 0, "ms"), 4: ("baseline_balanced_lower", 128, 0, "ms"),
                                 5: ("baseline_balanced_upper", 128, 0, "ms"), 6: ("hrv_status", 1, 0, "")}),
    371: ("hrv_value", {253: ("timestamp", 1, 0, "s"), 0: ("value", 128, 0, "ms")}),
}
# Fields added to the session for the training analysis (training effect, training stress score)
MESSAGES[18][1].update({24: ("total_training_effect", 10, 0, ""), 35: ("training_stress_score", 10, 0, ""),
                        137: ("total_anaerobic_training_effect", 10, 0, "")})
TIME_FIELDS = {"timestamp", "time_created", "start_time", "local_timestamp", "stress_level_time"}

SPORTS = {0: "generic", 1: "running", 2: "cycling", 3: "transition", 4: "fitness_equipment", 5: "swimming",
          6: "basketball", 7: "soccer", 8: "tennis", 9: "american_football", 10: "training", 11: "walking",
          12: "cross_country_skiing", 13: "alpine_skiing", 14: "snowboarding", 15: "rowing", 16: "mountaineering",
          17: "hiking", 18: "multisport", 19: "paddling", 20: "flying", 21: "e_biking", 22: "motorcycling",
          23: "boating", 24: "driving", 25: "golf", 26: "hang_gliding", 27: "horseback_riding", 28: "hunting",
          29: "fishing", 30: "inline_skating", 31: "rock_climbing", 32: "sailing", 33: "ice_skating",
          34: "sky_diving", 35: "snowshoeing", 36: "snowmobiling", 37: "stand_up_paddleboarding", 38: "surfing",
          39: "wakeboarding", 40: "water_skiing", 41: "kayaking", 42: "rafting", 43: "windsurfing",
          44: "kitesurfing", 45: "tactical", 46: "jumpmaster", 47: "boxing", 48: "floor_climbing", 53: "diving"}
SUB_SPORTS = {0: "generic", 1: "treadmill", 2: "street", 3: "trail", 4: "track", 5: "spin", 6: "indoor_cycling",
              7: "road", 8: "mountain", 9: "downhill", 10: "recumbent", 11: "cyclocross", 12: "hand_cycling",
              13: "track_cycling", 14: "indoor_rowing", 15: "elliptical", 16: "stair_climbing", 17: "lap_swimming",
              18: "open_water", 19: "flexibility_training", 20: "strength_training", 26: "cardio_training",
              27: "indoor_walking", 46: "gravel_cycling", 58: "virtual_activity"}
MANUFACTURERS = {1: "Garmin", 2: "Zephyr", 3: "Dayton", 13: "Dynastream", 15: "Dynastream", 23: "Suunto",
                 32: "Wahoo Fitness", 38: "Osynce", 40: "Concept2", 41: "Shimano", 48: "Pioneer", 63: "Specialized",
                 69: "Stages Cycling", 70: "Sigma Sport", 71: "TomTom", 73: "Wattbike", 76: "Moxy", 89: "Tacx",
                 95: "Stryd", 123: "Polar", 129: "Coros", 142: "Hammerhead", 255: "development", 265: "Strava",
                 294: "Zwift", 310: "Apple"}
LAP_TRIGGERS = {0: "manual", 1: "time", 2: "distance", 3: "position_start", 4: "position_lap",
                5: "position_waypoint", 6: "position_marked", 7: "session_end", 8: "fitness_equipment"}
INTENSITIES = {0: "active", 1: "rest", 2: "warmup", 3: "cooldown", 4: "recovery", 5: "interval"}
MONITORING_ACTIVITY_TYPES = {0: "generic", 1: "running", 2: "cycling", 3: "transition", 4: "fitness_equipment",
                             5: "swimming", 6: "walking", 8: "sedentary", 245: "all"}
SLEEP_LEVELS = {0: "unmeasurable", 1: "awake", 2: "light", 3: "deep", 4: "rem"}
HRV_STATUSES = {0: "none", 1: "poor", 2: "low", 3: "unbalanced", 4: "balanced"}
SET_TYPES = {0: "rest", 1: "active"}
ENUMS = {"sport": SPORTS, "sub_sport": SUB_SPORTS, "manufacturer": MANUFACTURERS, "lap_trigger": LAP_TRIGGERS,
         "intensity": INTENSITIES, "activity_type": MONITORING_ACTIVITY_TYPES, "sleep_level": SLEEP_LEVELS,
         "hrv_status": HRV_STATUSES, "set_type": SET_TYPES}


class FitError(GeoError):
    """The bytes are not a readable FIT file (the text says why)."""


@dataclass
class _Definition:
    global_number: int
    endian: str                                   # "<" or ">"
    fields: list[tuple[int, int, int]]            # (number, size, base type)
    developer_bytes: int                          # total size of the developer fields (skipped)
    developer_count: int
    size: int


@dataclass
class FitMessage:
    number: int                                   # global message number
    name: str                                     # profile name, or "message_<number>"
    fields: dict = field(default_factory=dict)    # decoded values by name (unknown fields as "field_<number>")


@dataclass
class FitFile:
    protocol: str = ""
    profile: str = ""
    messages: list[FitMessage] = field(default_factory=list)
    crc_ok: bool = True
    header_crc_ok: bool = True
    chained: int = 1                              # FIT files found back to back
    developer_fields: int = 0                     # developer field values skipped
    notes: list[str] = field(default_factory=list)

    def of(self, name: str) -> list[FitMessage]:
        return [m for m in self.messages if m.name == name]


def is_fit_bytes(head: bytes) -> bool:
    return len(head) >= 12 and head[0] in (12, 14) and head[8:12] == b".FIT"


def parse_fit(data: bytes, max_messages: int = MAX_MESSAGES) -> FitFile:
    if len(data) > MAX_FIT_BYTES:
        raise FitError(f"FIT file too large ({len(data):,} bytes)")
    if not is_fit_bytes(data[:12]):
        raise FitError("not a FIT file (no \".FIT\" header)")
    result = FitFile()
    offset = 0
    files = 0
    while offset + 12 <= len(data) and is_fit_bytes(data[offset:offset + 12]):
        files += 1
        offset = _parse_one(data, offset, result, max_messages)
    result.chained = files
    if offset < len(data):
        result.notes.append(f"{len(data) - offset} bytes after the last FIT file were ignored")
    return result


def _parse_one(data: bytes, start: int, result: FitFile, max_messages: int) -> int:
    header_size = data[start]
    if header_size < 12 or start + header_size > len(data):     # a cut header: never a raw struct.error
        raise FitError("FIT header truncated")
    protocol = data[start + 1]
    profile, data_size = struct.unpack("<HI", data[start + 2:start + 8])
    result.protocol = result.protocol or f"{protocol >> 4}.{protocol & 0x0F}"
    result.profile = result.profile or f"{profile / 100:.2f}"
    if header_size == 14:
        stored = struct.unpack("<H", data[start + 12:start + 14])[0]
        if stored and stored != crc16(data[start:start + 12]):
            result.header_crc_ok = False
            result.notes.append("the header CRC does not match")
    body_end = start + header_size + data_size
    if body_end + 2 > len(data):
        result.crc_ok = False
        result.notes.append(f"the file is truncated ({len(data) - start:,} of {header_size + data_size + 2:,} bytes): "
                            "read up to the last complete record")
        body_end = len(data)
    else:
        stored = struct.unpack("<H", data[body_end:body_end + 2])[0]
        if stored != crc16(data[start:body_end]):
            result.crc_ok = False
            result.notes.append("the file CRC does not match: the file may be damaged (values read as they are)")
    definitions: dict[int, _Definition] = {}
    last_time: int | None = None
    offset = start + header_size
    while offset < body_end:
        header = data[offset]
        offset += 1
        if header & 0x80:                                       # compressed timestamp header
            local = (header >> 5) & 0x03
            time_offset = header & 0x1F
            if last_time is None:
                result.notes.append("a compressed-timestamp record before any timestamp: stopped there")
                break
            last_time = (last_time & ~0x1F) + time_offset + (0x20 if time_offset < (last_time & 0x1F) else 0)
            stamp = last_time
        elif header & 0x40:                                     # definition message
            if offset + 5 > body_end:
                break
            endian = ">" if data[offset + 1] == 1 else "<"
            global_number = struct.unpack(endian + "H", data[offset + 2:offset + 4])[0]
            count = data[offset + 4]
            offset += 5
            fields = []
            for _ in range(count):
                if offset + 3 > body_end:
                    break
                fields.append((data[offset], data[offset + 1], data[offset + 2]))
                offset += 3
            dev_bytes = dev_count = 0
            if header & 0x20 and offset < body_end:             # developer fields: (number, size, developer index)
                dev_count = data[offset]
                offset += 1
                for _ in range(dev_count):
                    dev_bytes += data[offset + 1] if offset + 1 < body_end else 0
                    offset += 3
            definitions[header & 0x0F] = _Definition(global_number, endian, fields, dev_bytes, dev_count,
                                                     sum(f[1] for f in fields) + dev_bytes)
            continue
        else:
            local = header & 0x0F
            stamp = None
        definition = definitions.get(local)
        if definition is None:
            result.notes.append(f"a data message of local type {local} without a definition: stopped there")
            break
        if offset + definition.size > body_end:
            result.notes.append("the last record is incomplete")
            break
        message = _decode(data, offset, definition)
        offset += definition.size
        result.developer_fields += definition.developer_count
        raw_time = message.fields.pop("_raw_timestamp", None)
        if raw_time is not None:
            last_time = raw_time
        elif stamp is not None:
            message.fields["timestamp"] = FIT_EPOCH + timedelta(seconds=stamp)
        result.messages.append(message)
        if len(result.messages) > max_messages:
            raise FitError(f"too many FIT messages (more than {max_messages:,})")
    return body_end + 2


def _decode(data: bytes, offset: int, definition: _Definition) -> FitMessage:
    name, profile = MESSAGES.get(definition.global_number, (f"message_{definition.global_number}", {}))
    message = FitMessage(definition.global_number, name)
    at = offset
    for number, size, base in definition.fields:
        raw = data[at:at + size]
        at += size
        value = _value(raw, base, definition.endian)
        if value is None:
            continue
        known = profile.get(number)
        if known is None:
            message.fields[f"field_{number}"] = value
            continue
        field_name, scale, shift, _units = known
        if field_name in TIME_FIELDS and isinstance(value, int):
            if field_name == "timestamp":
                message.fields["_raw_timestamp"] = value
            message.fields[field_name] = FIT_EPOCH + timedelta(seconds=value)
        elif field_name.endswith(("position_lat", "position_long")) and isinstance(value, int):
            message.fields[field_name] = value * SEMICIRCLE_DEGREES
        elif field_name in ENUMS and isinstance(value, int):
            message.fields[field_name] = ENUMS[field_name].get(value, str(value))
        elif isinstance(value, (int, float)) and (scale != 1 or shift):
            message.fields[field_name] = value / scale - shift
        else:
            message.fields[field_name] = value
    return message


def _value(raw: bytes, base: int, endian: str):
    """A decoded field value: number, tuple (array), text; None when invalid or of an unknown type."""
    kind = BASE_TYPES.get(base & 0x1F)
    if kind is None or not raw:
        return None
    code, size, invalid = kind
    if code == "s":
        text = raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        return text or None
    if len(raw) % size:
        return None
    count = len(raw) // size
    values = struct.unpack(f"{endian}{count}{code}", raw)
    if code in "fd":
        cleaned = [None if raw[i * size:(i + 1) * size] == b"\xff" * size or v != v else v for i, v in enumerate(values)]
    else:
        cleaned = [None if v == invalid else v for v in values]
    if count == 1:
        return cleaned[0]
    return None if all(v is None for v in cleaned) else tuple(cleaned)
