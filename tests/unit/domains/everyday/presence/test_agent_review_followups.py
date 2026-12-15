"""
Agent review I181 (presence, medium findings): two events close together are announced in one notification (the
second was lost behind the minimum gap); a failed or stuck FFmpeg conversion of a voice recording is a clear error.
"""

from __future__ import annotations

import subprocess
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest


def test_two_nearby_events_are_announced_together(services):
    from engine.core.awareness.time_awareness import local_now
    from engine.domains.everyday.presence import proactive

    services.settings.presence.proactive = True
    now = local_now().replace(second=0, microsecond=0)
    services.calendar.add_event(None, "Riunione", (now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M"))
    services.calendar.add_event(None, "Telefonata", (now + timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M"))
    idle = SimpleNamespace(active_conversations=lambda user_id=None, all_users=True: [])
    later = time.time() + 600
    nudges = proactive.due(services, None, now, idle, now_ts=later)
    assert len(nudges) == 1 and "Riunione" in nudges[0].body and "Telefonata" in nudges[0].body
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(notify=lambda *a, **k: None, list=lambda user: []))
    proactive.send(services, None, nudges, now_ts=later)
    assert proactive.due(services, None, now, idle, now_ts=later + 3 * 3600) == []    # both announced


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired(["ffmpeg"], 120),
                                   subprocess.CalledProcessError(1, ["ffmpeg"]), OSError("broken")])
def test_voice_conversion_failure_is_a_clear_error(tmp_path, monkeypatch, error):
    from engine.core.platform import processes, program_paths
    from engine.domains.everyday.presence import tone

    clip = tmp_path / "clip.webm"
    clip.write_bytes(b"\x1aE")
    monkeypatch.setattr(program_paths, "which", lambda name: "/usr/bin/ffmpeg")

    def fail(argv, **kwargs):
        raise error

    monkeypatch.setattr(processes, "run", fail)
    with pytest.raises(ValueError, match="FFmpeg"):
        tone._wav_for(clip, tmp_path)
