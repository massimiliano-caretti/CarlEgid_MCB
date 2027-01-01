"""
The tracks of an MLT document (Shotcut, Kdenlive, melt), in the main tractor's order.

Shotcut has one tractor whose tracks are playlists. Kdenlive nests one tractor per track (two playlists each, the
second for same-track mixes) and puts the main tractor last, after them: the main tractor is the one no track
references, and a nested tractor's playlists are lanes of a single track (review 2026-10-29).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET


def mlt_tracks(root: ET.Element, playlists: dict) -> list[tuple[list[ET.Element], list[ET.Element]]]:
    """(lanes, properties) per track: the playlists of the track and the properties of the track and its lanes."""
    tractors = {t.get("id"): t for t in root.iter("tractor")}
    referenced = {track.get("producer") for t in tractors.values() for track in t.iter("track")}
    main = next((t for t in reversed(tractors.values()) if t.get("id") not in referenced), None)
    order = [t.get("producer") for t in main.iter("track")] if main is not None else list(playlists)
    tracks = []
    for track_id in order:
        nested = tractors.get(track_id)
        lanes = [playlists.get(t.get("producer")) for t in nested.iter("track")] if nested is not None \
            else [playlists.get(track_id)]
        lanes = [lane for lane in lanes if lane is not None and lane.get("id") != "main_bin"]
        if lanes:
            owners = [nested, *lanes] if nested is not None else lanes
            tracks.append((lanes, [p for owner in owners for p in owner.findall("property")]))
    return tracks
