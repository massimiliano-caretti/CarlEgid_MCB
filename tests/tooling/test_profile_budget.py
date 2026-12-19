"""
scripts/dev/profile_budget.py (T57 / T58, I217): the summary helpers on fabricated values, and each profile for real
in a fresh process (a scripted model, isolated settings, no network): it starts, serves a multi-turn chat on a short
and a longer chat, GET /api/features agrees with the routers mounted, the tools registered and the features the
interface is sent, and the start / first request / per-turn numbers stay inside a GENEROUS budget (a regression of
several times, not noise: the measured values of 2026-11-16 are in docs/DEVELOPMENT_RULES.md, "Profile budget").

The full profile byte-identical to before is held by the goldens that run on it: the turn characterisation
(tests/unit/agents/chat/test_turn_characterisation.py: system-prompt digests, the stable prefix of a second turn),
the OpenAPI contract and the catalogue order (tests/unit/app/test_features.py); the last test here checks that those
goldens do run on the full profile.
"""

from __future__ import annotations

import pytest

from engine.core.features import FEATURES
from scripts.dev import profile_budget as pb

# TEST-PORT-1: a core test never skips (scripts/ci/verify.py fails the suite stage when one does)
pytestmark = pytest.mark.core

# Budgets: several times the values measured on a machine at load 50 (2026-11-16), so only a real regression fails
BUDGET = {
    "start_s": 90.0, "first_request_s": 180.0, "config_request_s": 10.0,
    "turn_median_ms": {10: 4000.0, 100: 6000.0}, "loop_lag_ms": 5000.0, "commits_per_turn": 80,
    "modules": {"minimal": 1000, "custom": 1350, "coding": 1600, "full": 2100},   # 826 / 1306 (26/11) / - / 1722 measured
}


def test_percentile_and_spread():
    values = [5.0, 1.0, 4.0, 2.0, 3.0, 10.0, 6.0, 7.0, 8.0, 9.0]
    assert pb.percentile(values, 0.9) == 9.0 and pb.percentile(values, 1.0) == 10.0 and pb.percentile([], 0.5) == 0
    assert pb.spread(values) == {"median": 5.5, "p90": 9.0, "max": 10.0}
    assert pb.spread([]) == {"median": 0.0, "p90": 0.0, "max": 0.0}


def test_texts_are_deterministic_and_of_the_asked_length():
    assert pb.text_of(3, 200) == pb.text_of(3, 200) != pb.text_of(4, 200)
    assert 200 <= len(pb.text_of(7, 200)) < 220 and len(pb.text_of(9, 6000)) >= 6000


def test_mismatches_name_every_disagreement():
    routers = [("core", "a:router"), ("voice", "b:router"), ("media", "c:router")]
    by_feature = {"core": {"t:Core"}, "voice": {"t:Voice"}}
    assert pb.mismatches({"core", "voice"}, routers, {"a:router", "b:router"}, {"t:Core", "t:Voice"}, by_feature,
                         ["voice", "core"]) == []
    found = pb.mismatches({"core"}, routers, {"b:router"}, {"t:Core", "t:Voice"}, by_feature, ["core", "voice"])
    assert found == ["routers of active features not mounted: ['a:router']",
                     "routers of inactive features mounted: ['b:router']",
                     "tools of the inactive feature voice: ['t:Voice']",
                     "/api/config features ['core', 'voice'] != active ['core']"]


def test_the_table_lists_every_profile_and_size():
    row = {"profile": "minimal", "start_s": 2.4, "first_request_s": 8.2, "modules": 826, "rss_mb": 125.4,
           "features": {"routers": 47, "tools": 40, "jobs": 6, "mismatches": []},
           "turns": {"10": {"ms": {"median": 119.0, "p90": 120.8, "max": 120.8}, "loop_lag_ms": 20.0,
                            "commits_per_turn": 22}}}
    text = pb.table([row])
    assert "minimal      2.40     8.20      826" in text and "minimal         10      119.0" in text


@pytest.mark.parametrize("profile", [
    "minimal", "custom", "full", pytest.param("coding", marks=pytest.mark.slow),   # coding: also test_profile_packages
])
def test_each_profile_starts_chats_and_stays_in_budget(profile):
    result = pb.run_profile(profile, [10, 100], turns=2, timeout=900)
    features = result["features"]
    assert features["problems"] == [] and features["mismatches"] == [], features
    expected = {"minimal": ["core"], "custom": ["core", "memory", "voice"],
                "coding": ["coding", "core", "knowledge", "memory"]}
    assert features["active"] == expected.get(profile, sorted(FEATURES))
    assert result["start_s"] < BUDGET["start_s"] and result["first_request_s"] < BUDGET["first_request_s"]
    assert result["config_request_s"] < BUDGET["config_request_s"]
    assert result["modules"] <= BUDGET["modules"][profile]
    for size, limit in BUDGET["turn_median_ms"].items():
        turn = result["turns"][str(size)]
        assert 0 < turn["ms"]["median"] < limit, (size, turn)
        assert turn["loop_lag_ms"] < BUDGET["loop_lag_ms"] and 0 < turn["commits_per_turn"] <= BUDGET["commits_per_turn"]


def test_the_goldens_run_on_the_full_profile():
    from engine.core.features import active, profile
    from engine.core.settings import get_settings

    settings = get_settings()                          # the suite's isolated settings, those of the goldens
    assert profile(settings) == "full" and active(settings) == set(FEATURES)


def test_a_profile_without_voice_never_probes_the_voices(isolated_settings, monkeypatch):
    """GET /api/config probed Kokoro (`import kokoro` in the voice environment: 12-50 s on a busy machine) also in a
    profile with no voice; now only when the voice feature runs (found by the first-request measurement, T58)."""
    from fastapi.testclient import TestClient

    from engine.assistant.speech.text_to_speech import TextToSpeech
    from engine.main import create_app

    asked = []
    monkeypatch.setattr(TextToSpeech, "available_voices", lambda self: asked.append(1) or ["it_riccardo"])
    isolated_settings.features.profile = "minimal"
    try:
        with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
            minimal = client.get("/api/config").json()
    finally:
        isolated_settings.features.profile = "full"
    assert minimal["voices"] == [] and asked == []
    assert minimal["default_voice"] == isolated_settings.speech.tts_default_voice
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        full = client.get("/api/config").json()
    assert full["voices"] == ["it_riccardo"] and asked
