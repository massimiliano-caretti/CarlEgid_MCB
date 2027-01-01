"""
The one-time download of the fast speech recognition model, only after the user's OK (decision D80).

The fast faster-whisper model (speech.stt_model_fast) is loaded from the local files only (speech_to_text.py). When it
is not on this computer yet:
  - in a chat turn, ensure_speech_model() asks the user ONCE through the online consent dialog (engine/domains/framework/
    online.py: service SPEECH_MODEL, always shown, with the usual once / chat / time window / always choices, the
    grant remembered), then downloads the model in a worker thread: from then on it is offline and nothing is asked;
  - where nobody can answer (automations, schedules, remote channels) and for users connected from the network,
    nothing is downloaded: the call is refused with INSTALL_HINT;
  - the microphone button (POST /api/speech/transcribe) answers 409 with the X-Speech-Model: missing header; the
    interface asks the owner and calls POST /api/speech/model/download (owner only), which records the consent
    (grant_download) and downloads it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from engine.domains.framework.online import SCOPE_ALWAYS, ensure_online, store_of
from engine.domains.framework.spec import OnlineService
from engine.core.i18n import msg
from engine.assistant.speech.speech_to_text import FAST
from engine.core.service_views import MediaBackends, PermissionsSandbox

logger = logging.getLogger(__name__)

SPEECH_MODEL = OnlineService(
    key="speech_model", label="Hugging Face (speech recognition model)",
    purpose="download the speech recognition model once; afterwards it works offline")
INSTALL_HINT = ("The speech recognition model {model} is not on this computer and CarlEgid downloads it only after the "
                "user's OK. Tell the user: allow the one-time download when CarlEgid asks in a chat (or with the "
                "microphone button), or put a faster-whisper model folder on this computer and set "
                "speech.stt_model_fast to its path. Nothing was downloaded.")


def install_hint(stt: Any) -> str:
    return INSTALL_HINT.format(model=stt.model_name(FAST))


def grant_download(services: PermissionsSandbox, user_id: str | None) -> None:
    """Records the owner's OK to the download (given by the microphone button's confirmation): never asked again."""
    store_of(services).grant(user_id, "", SPEECH_MODEL, SCOPE_ALWAYS)


async def ensure_speech_model(context: Any, quality: str = FAST) -> str:
    """
    "" when the model a transcription of this quality needs is on this computer (downloaded now after the user's OK
    when it was missing); otherwise the refusal for the model, with the install hint.
    """
    services: MediaBackends = context.services
    stt = services.stt
    on_disk = getattr(stt, "fast_model_on_disk", None)
    if not callable(on_disk):
        return ""                                   # another transcriber (tests, a stand-in): nothing to download
    if not stt.uses_fast_model(quality) or on_disk():
        return ""
    if getattr(context, "restricted", False):
        return install_hint(stt)                    # a network user never makes CarlEgid download anything
    name = stt.model_name(FAST)
    refusal = await ensure_online(context, SPEECH_MODEL,
                                  f"download the speech recognition model {name} once (then it works offline)")
    if refusal:
        return f"{refusal} {install_hint(stt)}"
    await context.status(msg("Downloading the speech recognition model {model} (only this once)", model=name))
    try:
        await asyncio.to_thread(stt.download_fast_model)
    except Exception as exc:
        logger.warning("Speech model %s not downloaded: %s", name, exc)
        return f"the download of the speech recognition model {name} failed ({type(exc).__name__}: {exc})"
    return ""
