"""
A writer of FIT workout files (file type 5), standard library only: what a Garmin watch loads from GARMIN/NewFiles
(USB) or what Garmin Connect imports.

Layout (the FIT protocol, the same one engine/formats/geodata/fit.py reads): a 14-byte header with its CRC, then for each message
type one definition message (local type, global number, fields as (number, size, base type), little-endian) and its
data messages, and the CRC-16 of everything. Messages written:
  file_id       (0)   type 5 = workout, manufacturer 255 = development, product 0, serial, time created
  workout       (26)  sport, sub-sport, number of valid steps, name
  workout_step  (27)  one per step, in order: message index, name, duration type / value, target type / value,
                      custom low / high, intensity, notes, and for strength steps the exercise category and weight

Encodings of the FIT profile (WorkoutStep): durations in ms (time) or cm (distance), "repeat" steps point back to
the first step of the block (duration type 6, duration value = that step's index, target value = the repetitions);
heart-rate custom targets are bpm + 100 (0-100 means % of max), power targets W + 1000, speed targets mm/s;
a zone target has target_value = the zone and no custom range. Invalid / unused values are the all-ones value of the
base type. Strings are UTF-8 padded with NULs to the longest one of the message type.
"""

from __future__ import annotations

import struct
from datetime import datetime, timezone

from engine.formats.geodata.fit import FIT_EPOCH, crc16

PROTOCOL_VERSION = 0x20               # 2.0
PROFILE_VERSION = 2132                # 21.32
MANUFACTURER_DEVELOPMENT = 255
FILE_TYPE_WORKOUT = 5

# base types: (code, struct format, invalid value)
ENUM, UINT8, UINT16, UINT32, STRING, UINT32Z = 0x00, 0x02, 0x84, 0x86, 0x07, 0x8C
FORMATS = {ENUM: ("B", 0xFF), UINT8: ("B", 0xFF), UINT16: ("H", 0xFFFF), UINT32: ("I", 0xFFFFFFFF),
           UINT32Z: ("I", 0x00000000)}

DURATION_TYPES = {"time": 0, "distance": 1, "hr_less_than": 2, "hr_greater_than": 3, "calories": 4, "open": 5,
                  "repeat_until_steps_cmplt": 6, "power_less_than": 14, "power_greater_than": 15, "reps": 29}
TARGET_TYPES = {"speed": 0, "heart_rate": 1, "open": 2, "cadence": 3, "power": 4}
INTENSITIES = {"active": 0, "rest": 1, "warmup": 2, "cooldown": 3, "recovery": 4, "interval": 5}
SPORT_CODES = {"generic": 0, "running": 1, "cycling": 2, "fitness_equipment": 4, "swimming": 5, "training": 10,
               "walking": 11, "cross_country_skiing": 12, "rowing": 15, "hiking": 17}
SUB_SPORT_CODES = {"generic": 0, "treadmill": 1, "trail": 3, "track": 4, "indoor_cycling": 6, "road": 7,
                   "mountain": 8, "lap_swimming": 17, "open_water": 18, "strength_training": 20,
                   "cardio_training": 26}


class _Encoder:
    def __init__(self):
        self.body = bytearray()
        self._local = 0

    def message(self, global_number: int, fields: list[tuple[int, int, int]], rows: list[list]) -> None:
        """One definition (a new local type) and its data messages."""
        local = self._local
        self._local = (self._local + 1) % 16
        self.body += bytes([0x40 | local, 0, 0]) + struct.pack("<H", global_number) + bytes([len(fields)])
        for number, size, base in fields:
            self.body += bytes([number, size, base])
        for row in rows:
            self.body += bytes([local])
            for (number, size, base), value in zip(fields, row):
                if base == STRING:
                    raw = (value or "").encode("utf-8")[:size - 1]
                    self.body += raw.ljust(size, b"\x00")
                else:
                    code, invalid = FORMATS[base]
                    self.body += struct.pack("<" + code, invalid if value is None else int(value))

    def build(self) -> bytes:
        header = struct.pack("<BBHI4s", 14, PROTOCOL_VERSION, PROFILE_VERSION, len(self.body), b".FIT")
        header += struct.pack("<H", crc16(header))
        content = header + bytes(self.body)
        return content + struct.pack("<H", crc16(content))


def _string_size(values: list[str | None], minimum: int = 1, maximum: int = 64) -> int:
    longest = max((len((v or "").encode("utf-8")) for v in values), default=0)
    return min(max(longest + 1, minimum), maximum)


def write_workout(name: str, sport: str, steps: list[dict], sub_sport: str = "generic",
                  created: datetime | None = None, serial: int = 1) -> bytes:
    """
    The bytes of a FIT workout file. `steps` are FIT-level steps (workouts.py builds them), each a dict with
    name, duration_type, duration_value, target_type, target_value, low, high, intensity, notes,
    exercise_category, exercise_weight_kg.
    """
    if not steps:
        raise ValueError("a workout needs at least one step")
    created = created or datetime.now(timezone.utc)
    encoder = _Encoder()
    encoder.message(0, [(0, 1, ENUM), (1, 2, UINT16), (2, 2, UINT16), (3, 4, UINT32Z), (4, 4, UINT32)],
                    [[FILE_TYPE_WORKOUT, MANUFACTURER_DEVELOPMENT, 0, serial,
                      int((created - FIT_EPOCH).total_seconds())]])
    name_size = _string_size([name], 2, 40)
    encoder.message(26, [(4, 1, ENUM), (11, 1, ENUM), (6, 2, UINT16), (8, name_size, STRING)],
                    [[SPORT_CODES.get(sport, 0), SUB_SPORT_CODES.get(sub_sport, 0), len(steps), name]])
    step_name = _string_size([s.get("name") for s in steps], 1, 32)
    notes = _string_size([s.get("notes") for s in steps], 1, 64)
    fields = [(254, 2, UINT16), (0, step_name, STRING), (1, 1, ENUM), (2, 4, UINT32), (3, 1, ENUM), (4, 4, UINT32),
              (5, 4, UINT32), (6, 4, UINT32), (7, 1, ENUM), (8, notes, STRING), (10, 2, UINT16), (12, 2, UINT16)]
    rows = []
    for index, step in enumerate(steps):
        weight = step.get("exercise_weight_kg")
        rows.append([index, step.get("name") or "", DURATION_TYPES[step["duration_type"]], step.get("duration_value"),
                     TARGET_TYPES[step.get("target_type") or "open"], step.get("target_value"), step.get("low"),
                     step.get("high"), INTENSITIES.get(step.get("intensity") or "active", 0), step.get("notes") or "",
                     step.get("exercise_category"), round(weight * 100) if weight is not None else None])
    encoder.message(27, fields, rows)
    return encoder.build()
