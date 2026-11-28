"""
The settings of the self's perception robustness (personality.perception: engine/assistant/personality/senses.py,
sense_devices.py, sensing.py, engine/domains/everyday/cameras/lease.py; TODO_PERSONALITY R11.14): which device each
sense uses, the device lease shared with the user's camera / microphone features, and a jittered sampling time.
Every default keeps the senses exactly as before (automatic device, no lease, a fixed period). NO new sensing: the
senses stay the measures of senses.py (the sound classes are hearing.py's: PD31, personality.hearing_classes).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PerceptionSettings:
    """
      camera_device       "" = automatic (every webcam tried, the one that worked last first); else ONLY this one:
                          a Linux /dev/video* path, a macOS AVFoundation index, a Windows DirectShow device name
      microphone_device   "" = the default microphone (Pulse, then ALSA); else ONLY this one (a Pulse / ALSA source
                          name, a macOS index such as ":1", a Windows DirectShow audio device name)
      device_lease        the self gives way to your features: it skips a reading while your webcam photo or a
                          meeting recording uses the device, a reading in progress is stopped when one of them starts,
                          and a device that says "busy" is not tried again on its other sources in the same reading
      jitter              each reading comes up to 10% earlier or later than senses_period_s (periodic events in the
                          room are not always missed or always caught)
    """
    camera_device: str = ""
    microphone_device: str = ""
    device_lease: bool = False
    jitter: bool = False

    def __post_init__(self) -> None:
        for name in ("camera_device", "microphone_device"):
            value = str(getattr(self, name) or "").strip()
            if len(value) > 200 or any(ord(char) < 32 for char in value):
                raise ValueError(f"personality.perception.{name} must be a device name or path (one line)")
            setattr(self, name, value)


def perception_settings(value) -> PerceptionSettings:
    """The YAML sub-section personality.perception (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return PerceptionSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(PerceptionSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.perception: {', '.join(map(str, unknown))}")
        return PerceptionSettings(**value)
    return value


__all__ = ["PerceptionSettings", "perception_settings"]
