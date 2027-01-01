"""
3D assets found and downloaded online for the 3D scenes (find_3d_asset / fetch_3d_asset, docs/SCENE3D.md "Assets
from the web"). The two tools exist only while scene3d.enabled and this section's `enabled` are both on. Nothing is
ever searched or downloaded on its own: create_3d_scene says what its libraries lacked, the model offers a search, and
every download waits for the person's OK in the permission dialog (licence, author, size, source shown).

Sketchfab (CC-BY and CC0 models) is off by default: its downloads need the person's own API token, read from the
environment variable CARLEGID_SKETCHFAB_TOKEN or the protected file data/secrets/sketchfab_api_token.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Assets3DSettings:
    enabled: bool = True                     # with scene3d.enabled: the two tools exist (off: neither is registered)
    sketchfab: bool = False                  # search (and, with the token, download) Sketchfab's CC0 and CC-BY models
    max_download_mb: float = 150             # one asset larger than this is never downloaded (shown, refused)
    library_dir: str = ""                    # where downloaded assets are kept; "" = <data_dir>/assets3d_library
    credits_card: bool = True                # a video with an asset that needs attribution ends with a credits card
    credits_seconds: float = 4               # how long the credits card stays on screen
    cache_minutes: float = 30                # search results kept this long (the same search asks nobody again)
