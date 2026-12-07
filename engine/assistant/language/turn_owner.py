"""
Whose turn it is (the owner's decisions of 2026-10-14).

A turn is the OWNER's when it is not restricted (the local guest, an admin account, the master API key) or when it
comes from a remote chat channel PAIRED to the owner (`request.self_owner`, set by the channel bridge for a channel
paired to the owner). That turn stays restricted for everything else: tools, files, permissions and the network
limits read `request.restricted`, never this module.
"""

from __future__ import annotations

from typing import Any


def network_turn(request: Any) -> bool:
    """A network user's turn: restricted, and not a channel paired to the owner."""
    return bool(getattr(request, "restricted", False)) and not getattr(request, "self_owner", False)


def remote_turn(request: Any) -> bool:
    """The person writes from away from this computer: a remote chat channel, or a client on another host (the
    server's `request.remote`, never the client's word)."""
    return bool(getattr(request, "channel", None) or getattr(request, "remote", False))
