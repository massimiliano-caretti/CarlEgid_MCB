"""
The pronunciation dictionary of the voice (UNS-24, engine/assistant/speech/pronunciation.py), from Settings > Voice
personalities > Pronunciation dictionary (interface/js/components/pronunciation_editor.js).

  GET  /api/speech/pronunciation          the shared entries and the reader's own
  PUT  /api/speech/pronunciation          {scope: everyone | mine, entries}: one scope replaced (everyone: the owner)
  POST /api/speech/pronunciation/preview  {text, language, pronunciation?}: the audio text a respelling voice reads

The editor's "listen" is the usual POST /api/speech/synthesize with its unsaved entries in `pronunciation`. The
dictionary module is imported at the first request (text_to_speech.lexicon), not at start.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.pronunciation import PronunciationDictionary, PronunciationPreview
from engine.api.dependencies import current_user_id, get_access, get_services
from engine.api.network_limits import check_tts_text
from engine.assistant.speech.text_to_speech import lexicon, markdown_to_speech_text
from engine.core.i18n import msg
from engine.core.service_views import SpokenAnswer
from engine.security.auth.access_policy import Access

if TYPE_CHECKING:
    from engine.assistant.speech.pronunciation import Book

router = APIRouter(prefix="/api/speech/pronunciation", tags=["speech"])


class PronunciationEdit(BaseModel):
    scope: str                          # everyone (the owner's shared entries) | mine
    entries: list[dict]


class PronunciationPreviewRequest(BaseModel):
    text: str
    language: str | None = None
    pronunciation: dict | None = None   # unsaved entries {scope, entries}: tried in place of that scope's


def _book() -> Book:
    found = lexicon().book()
    if found is None:
        raise HTTPException(status_code=503, detail=msg("The pronunciation dictionary is not available"))
    return found


def _state(book: Book, access: Access, user_id: str | None) -> dict:
    from engine.assistant.speech.pronunciation_entries import EVERYONE, MAX_EVERYONE, MAX_MINE, MINE

    return {"everyone": book.entries(EVERYONE), "mine": book.entries(MINE, user_id), "owner": access.owner,
            "limits": {EVERYONE: MAX_EVERYONE, MINE: MAX_MINE}}


def checked(raw: dict | None, access: Access) -> dict | None:
    """A draft of the editor checked like a save; the HTTP error that says what is wrong."""
    try:
        return lexicon().checked_draft(raw, access.owner)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=msg("Only the owner edits the shared entries")) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0] if exc.args else str(exc)) from exc


@router.get("", **typed(PronunciationDictionary))
async def get_dictionary(user_id: str | None = Depends(current_user_id), access: Access = Depends(get_access)):
    return _state(_book(), access, user_id)


@router.put("", **typed(PronunciationDictionary))
async def put_dictionary(body: PronunciationEdit, user_id: str | None = Depends(current_user_id),
                         access: Access = Depends(get_access)):
    draft = checked({"scope": body.scope, "entries": body.entries}, access)
    book = _book()
    try:
        book.save(draft["scope"], draft["entries"], user_id, owner=access.owner)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=msg("The pronunciation dictionary could not be saved: {error}",
                                                        error=str(exc)[:120])) from exc
    return _state(book, access, user_id)


@router.post("/preview", **typed(PronunciationPreview))
async def preview(body: PronunciationPreviewRequest, user_id: str | None = Depends(current_user_id),
                  access: Access = Depends(get_access), services: SpokenAnswer = Depends(get_services)):
    check_tts_text(services.settings, access, body.text)
    draft = checked(body.pronunciation, access)
    text = markdown_to_speech_text(body.text, body.language)
    words = lexicon()
    with words.reading_for(user_id, draft):
        return {"spoken": words.spoken(text, body.language)}
