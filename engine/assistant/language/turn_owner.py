"""
Whose turn it is, for the self only (TODO_PERSONALITY TM1 / TM2, the owner's decisions of 2026-10-14).

A turn is the OWNER's for the self when it is not restricted (the local guest, an admin account, the master API key)
or when it comes from a remote chat channel PAIRED to the owner (`request.self_owner`, set by the channel bridge
only when personality.owner.paired_channels is on). That turn stays restricted for everything that is not the self:
tools, files, permissions and the network limits read `request.restricted`, never this module.
"""

from __future__ import annotations

from typing import Any

from engine.core.service_views import SettingsView


def network_turn(request: Any) -> bool:
    """A network user's turn for the self: restricted, and not a channel paired to the owner."""
    return bool(getattr(request, "restricted", False)) and not getattr(request, "self_owner", False)


def remote_turn(request: Any) -> bool:
    """The person writes from away from this computer: a remote chat channel, or a client on another host (the
    server's `request.remote`, never the client's word). personality.presence_awareness reads it (grounded_self.py)."""
    return bool(getattr(request, "channel", None) or getattr(request, "remote", False))


def coding_evidence(services: SettingsView, request: Any) -> bool:
    """
    A finished coding turn may be verified evidence of the self's own work: never an autonomous one, and (with
    personality.owner.coding_evidence_only, the default) only the owner's.
    """
    if getattr(request, "autonomous", False):
        return False
    owner = getattr(getattr(getattr(services, "settings", None), "personality", None), "owner", None)
    return not (getattr(owner, "coding_evidence_only", True) and network_turn(request))
