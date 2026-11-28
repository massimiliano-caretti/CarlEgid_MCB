"""
The JSON score of create_midi and create_score (engine/formats/midi/score.py parse_score; create_score's extras:
engine/formats/notation/convert.py from_json), as JSON Schema for the tools' input schemas.

Minimal on purpose: the schema travels in every request that offers the tool, and a small model's 8k window must
still hold the conversation (tests/unit/formats/midi/test_midi_create_tool.py, the chat-turn tests). So only the main
keys are declared, and the values parse_score reads in several forms (tempo: a number or a list of changes; time
signature: "3/4" or [3, 4]; pitch: "C4", 60 or a list; instrument: a name or a program number) carry no "type": the
parser checks them and reports every problem in one readable error. It also reads aliases (meter, bpm, program...)
and more keys (velocity, octave, every, transpose, channel, sequence_start...), so no object sets
additionalProperties false. The score itself may arrive as a JSON string (some models send it so): the tools
json.loads it.
"""

from __future__ import annotations

from typing import Any

TRACK_PROPERTIES: dict[str, Any] = {
    "instrument": {"description": "GM name, 0-127 or drums"},
    "notes": {"type": "array", "description": "{pitch, start, duration}, {chord, ...} or {pattern, start, repeat}",
              "items": {"type": "object", "properties": {"pitch": {"description": "\"C4\", 60 or a list"}}}},
    "sequence": {"type": "string", "description": "\"E4:1 r:1 C4+E4:2\" (pitch:beats)"},
}

SCORE_PROPERTIES: dict[str, Any] = {
    "tempo": {"description": "BPM or [{bpm, beat}]", "default": 120},
    "time_signature": {"description": "e.g. 3/4", "default": "4/4"},
    "key": {"type": "string", "description": "e.g. A minor"},
    "patterns": {"type": "object", "description": "Named note lists", "additionalProperties": {}},
    "tracks": {"type": "array", "description": "1-16 {name, instrument, notes, sequence, repeat}",
               "items": {"type": "object", "properties": TRACK_PROPERTIES}},
    "length_s": {"description": "Seconds the tracks loop to"},
}


def score_schema(description: str, track_extra: dict[str, Any] | None = None,
                 keys: tuple[str, ...] = tuple(SCORE_PROPERTIES)) -> dict[str, Any]:
    """
    The score property: an object (or its JSON text) with the properties above (only `keys`: the others named in the
    description instead, to keep the schema small) plus the tool's own track keys.
    """
    properties = {key: SCORE_PROPERTIES[key] for key in keys}
    if track_extra:
        properties["tracks"] = {**properties["tracks"],
                                "items": {"type": "object", "properties": {**TRACK_PROPERTIES, **track_extra}}}
    return {"type": ["object", "string"], "description": description, "properties": properties,
            "required": ["tracks"]}


NOTATION_TRACK_EXTRA: dict[str, Any] = {
    "lyrics": {"description": "\"Hap-py birth-day\" (a syllable per note) or verses"},
    "staff": {"type": "string", "description": "Shared by same-staff tracks"},
    "chord_symbols": {"description": "\"C | G | Am F\" or [[beat, \"Am\"]]"},
}
