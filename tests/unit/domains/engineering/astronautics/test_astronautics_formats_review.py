"""
Astronautics format defects found in the review of 2026-10-29: OMM KVN values cut to their first word, a GMAT epoch
keeping its ISO offset instead of being converted to UTC.
"""

from __future__ import annotations

import pytest

from engine.domains.engineering.astronautics.formats import _gmat_epoch, parse_omm


def test_omm_kvn_keeps_the_whole_value_and_drops_the_unit():
    kvn = ("CCSDS_OMM_VERS = 2.0\nOBJECT_NAME = ISS (ZARYA)\nOBJECT_ID = 1998-067A\nNORAD_CAT_ID = 25544\n"
           "EPOCH = 2024-01-01T00:00:00.000\nMEAN_MOTION = 15.5 [rev/day]\nECCENTRICITY = .0005\n"
           "INCLINATION = 51.64 [deg]\nRA_OF_ASC_NODE = 10 [deg]\nARG_OF_PERICENTER = 20\nMEAN_ANOMALY = 30\n")
    sat = parse_omm(kvn)[0]
    assert sat["name"] == "ISS (ZARYA)" and sat["international_designator"] == "1998-067A"
    assert sat["mean_motion_rev_day"] == 15.5 and sat["i_deg"] == 51.64


@pytest.mark.parametrize("epoch, gmat", [
    ("2026-01-01T12:00:00+02:00", "01 Jan 2026 10:00:00.000"),
    ("2026-01-01T00:30:00-01:00", "01 Jan 2026 01:30:00.000"),
    ("2026-01-01T12:00:00Z", "01 Jan 2026 12:00:00.000"),
    ("2026-01-01T12:00:00.250", "01 Jan 2026 12:00:00.250"),
    ("01 Jan 2026 12:00:00.000", "01 Jan 2026 12:00:00.000"),
])
def test_gmat_epoch_is_utc(epoch, gmat):
    assert _gmat_epoch(epoch) == gmat
