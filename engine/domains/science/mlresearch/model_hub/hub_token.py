"""
The owner's Hugging Face token (UNS-D1: "lo prevedi ma per ora non lo attivi"): built, OFF by default.

  integrations.huggingface.token_enabled   false (the default) = no token is accepted, read or sent: the Model Hub
                                           asks huggingface.co exactly as before (no Authorization header anywhere)
  the secret                               data/secrets/huggingface_token (mode 600 / an owner-only ACL), written only
                                           by the owner's PUT /api/model-hub/token; never logged, never sent back to
                                           the interface (it only learns whether one is stored); no environment
                                           variable is read (an HF_TOKEN set for other programs is not taken)
  gated_headers(settings, gated)           {"Authorization": "Bearer ..."} only when the switch is on, a token is
                                           stored AND the file being downloaded belongs to a gated repository; {} in
                                           every other case. The Model Hub's download of one file (downloads.py) is
                                           the only caller: searches, cards, headers and every other request carry
                                           no token. httpx drops the header when the Hub redirects to its storage
                                           on another host, so it reaches huggingface.co only.
  upload_token(settings)                   the token for a publish the owner confirmed (FEAT-4, publish.py): the only
                                           write to huggingface.co, owner only, never without the switch on
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

FILE_NAME = "huggingface_token"
SHAPE = re.compile(r"^[A-Za-z0-9_\-]{8,256}$")          # an hf_... user access token (no spaces, no line breaks)


class TokenOff(Exception):
    """The switch is off: no token is stored or sent."""


def enabled(settings: Any) -> bool:
    from engine.core.settings.loading import integration_options

    return integration_options(settings, "huggingface").get("token_enabled") is True


def _store(settings: Any):
    from engine.integrations.channels.common import SecretStore
    from engine.core.i18n import msg

    return SecretStore(Path(settings.paths.data_dir) / "secrets", FILE_NAME, "", SHAPE,
                       lambda: msg("This does not look like a Hugging Face access token"))


def stored(settings: Any) -> bool:
    return _store(settings).path.is_file()


def state(settings: Any) -> dict[str, bool]:
    """What the Settings field shows: the switch and whether a token is stored (never the token)."""
    return {"enabled": enabled(settings), "stored": stored(settings)}


def save(settings: Any, token: str) -> None:
    """Stores the owner's token (ValueError: not a token's shape; TokenOff: the switch is off)."""
    if not enabled(settings):
        raise TokenOff("the Hugging Face token is switched off (integrations.huggingface.token_enabled: false)")
    _store(settings).save(token)


def delete(settings: Any) -> None:
    """Removes the stored token (allowed with the switch off too: it only takes away)."""
    _store(settings).delete()


def upload_token(settings: Any) -> str:
    """The token for a publish the owner confirmed (FEAT-4, publish.py); TokenOff when the switch is off or none is
    stored. The only other reader besides gated_headers."""
    if not enabled(settings):
        raise TokenOff("the Hugging Face token is switched off (integrations.huggingface.token_enabled: false)")
    token = _store(settings).token()
    if not token or not SHAPE.match(token):
        raise TokenOff("no Hugging Face token is stored: save one in the Model Hub settings")
    return token


def gated_headers(settings: Any, gated: bool) -> dict[str, str]:
    if not gated or not enabled(settings):
        return {}
    token = _store(settings).token()
    return {"Authorization": f"Bearer {token}"} if token and SHAPE.match(token) else {}


__all__ = ["TokenOff", "delete", "enabled", "gated_headers", "save", "state", "stored", "upload_token"]
