"""
Agent review I181 (cameras, low finding): a name the vision model puts as the subject of a sentence ("John is at the
door") never stays in a camera description; ordinary first words and subject words stay.
"""

from __future__ import annotations

import json

import pytest

from engine.domains.everyday.cameras import vision


@pytest.mark.parametrize("text, expected", [
    ("John is at the door", "A person is at the door"),
    ("Marco è alla porta. Then Anna arrives with a parcel.", "A person è alla porta. Then a person arrives with a parcel."),
    ("A car stops and Luca leaves", "A car stops and a person leaves"),
])
def test_a_name_as_subject_becomes_a_person(text, expected):
    assert vision.without_identity(text) == expected


@pytest.mark.parametrize("text", ["A courier is at the door", "The cat walks by", "Someone is at the gate",
                                  "Leaves move in the wind", "Nothing is happening", "Courier arrives",
                                  "Qualcuno è al cancello"])
def test_ordinary_sentences_stay(text):
    assert vision.without_identity(text) == text


def test_parse_verdict_drops_the_name():
    reply = json.dumps({"relevant": True, "subjects": ["person"], "description": "Anna is at the door",
                        "false_alarm": "none"})
    assert "Anna" not in vision.parse_verdict(reply).description
