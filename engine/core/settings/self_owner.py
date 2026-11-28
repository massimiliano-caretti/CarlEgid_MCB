"""
The settings of whom the self recognises and of its single instance (personality.owner; TODO_PERSONALITY TM1, TM2,
TM4, the owner's decisions of 2026-10-14). They concern only the self: no tool permission, no access rule of a
remote channel or of a network user changes with them.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OwnerSettings:
    """
      paired_channels       a turn from a remote chat channel (Telegram...) PAIRED to the owner is the owner's for
                            the self (its note, the contact time, corrections, "said"); the turn stays restricted for
                            everything else (tools, files, permissions). false = such turns count as a network user's
      coding_evidence_only  only the owner's coding turns are verified evidence of the self's own work (a network
                            user's are skipped, like autonomous ones). false = every non-autonomous coding turn counts
      store_lock            one self per store: the runtime that wakes it holds a lock on its store, so a second
                            engine (or a second services object, a read-only services view) on the same data folder
                            never wakes another self (logged). false = no lock, as before
    """
    paired_channels: bool = True
    coding_evidence_only: bool = True
    store_lock: bool = True


def owner_settings(value) -> OwnerSettings:
    """The YAML sub-section personality.owner (a dict) as its settings object; unknown keys raise."""
    if value is None:
        return OwnerSettings()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(OwnerSettings.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.owner: {', '.join(map(str, unknown))}")
        return OwnerSettings(**value)
    return value


__all__ = ["OwnerSettings", "owner_settings"]
