"""
Artifacts CarlEgid proposes by itself (docs/ARTIFACTS.md §8, "Proactive artifacts"): content that is long and
self-contained (a document, a page, a diagram, a table to edit) belongs in an artifact, not in the chat. Two parts:

  request_kind(text)    a cheap deterministic decision on the REQUEST, before the model runs: a verb that makes
                        something ("write", "scrivi", "prepara"...) + a word of a kind worth keeping (a report, a
                        letter, a diagram, a web page, a table...), no word asking for something short, no "how do I
                        write...?". It never reads a request that already names an artifact (turn_intent.py does), a
                        coding or plan turn, nor any turn while interface.artifact_proactive is off (default: off until
                        the trial gpu-artifact-proactive, scripts/trials/trial_artifact_proactive.py, says it helps).
                        Its intent is turn_intent's ({kind, compute, proactive}): the same short note, the same tools,
                        the same fallback after the turn.
  from_answer(answer)   the safe variant, always the user's own click ("Open as artifact" under a long answer,
                        interface.artifact_answer_offer, on): the answer as an artifact of the chat. One fenced block
                        that is most of the answer becomes its kind (answer_fallback.pick: a diagram, a page, an SVG,
                        code...), a table alone a spreadsheet, anything else the whole answer as a document.

offerable(text) is the length rule the interface also applies (OFFER_MIN_CHARS / OFFER_MIN_LINES).
"""

from __future__ import annotations

import re
import threading
from typing import Any

from engine.assistant.artifacts import answer_fallback
from engine.assistant.artifacts.turn_intent import ARTIFACT_INTENT, KIND_WORDS
from engine.core.service_views import ConversationStorage

OFFER_MIN_CHARS = 1200            # an answer this long (or with this many lines) gets "Open as artifact"
OFFER_MIN_LINES = 30
MOSTLY = 0.6                      # one fenced block this share of the answer: the artifact is that block
TABLE_SHARE = 0.8                 # one table this share of the answer's characters: a spreadsheet
MAX_REQUEST_CHARS = 4000          # a longer message is material to work on, not a request to classify

# The kinds proposed without being named: long, self-contained, worth keeping and editing. Not code (a coding turn),
# not a dashboard (data words alone are weak), not a voice or a tracker.
KINDS = ("document", "mermaid", "page", "spreadsheet", "slides")
_KIND_WORDS = tuple((kind, words) for kind, words in KIND_WORDS if kind in KINDS) + (
    ("document", re.compile(r"\brapport\b|\bessai\b|dissertation|\baufsatz\b|ensayo|ensaio|сочинени|эссе|论文|作文|"
                            r"エッセイ|報告書")),)

# A verb that makes something, in the interface languages (imperative or "can you ...")
MAKE = re.compile(r"\b(scriv|redig|prepar|crea|genera|fammi|fai\b|componi|stendi|disegna|elabora|realizza|"
                  r"write|draft|compose|prepare|create|make|generate|produce|design|build|put together|"
                  r"écri[st]|rédige|prépare|crée|génère|fais|escrib|redact|elabor|haz\b|hazme|escrev|redij|"
                  r"faça|crie|gere\b|schreib|verfass|erstell|entwirf|mach\b|mache\b|напиш|состав|подготов|созда|сдела|"
                  r"нарисуй)|写|撰写|起草|创建|制作|做一个|書いて|作成|作って|描いて", re.I)
# Something short asked for: it stays in the chat
SHORT = re.compile(r"\b(brev[ei]|breve|corto|corta|sintetic|riassunt|una riga|due righe|poche righe|una frase|"
                   r"short|brief|quick|one[- ]line|two lines|a few lines|a sentence|one sentence|summary|tl;?dr|"
                   r"court|courte|une ligne|deux lignes|une phrase|résumé|corto|una línea|dos líneas|resumen|"
                   r"curto|uma linha|duas linhas|resumo|kurz|eine zeile|zwei zeilen|einen satz|zusammenfassung|"
                   r"кратк|коротк|одн[уа] строк|две строки|одно предложение|"
                   r"messaggio|message|sms|tweet|caption|didascalia|slogan|"
                   r"mensaje|mensagem|nachricht|сообщени)|简短|一句|一行|摘要|短い|一文|要約", re.I)
# A question about how to write something: an explanation, not the thing
HOW_TO = re.compile(r"\b(come si|come faccio|come posso|come scrivere|come fare|how (do|to|can|should|would)|"
                    r"what is|what's|cos'è|cosa è|che cos|comment (on |faire|écrire)|qu'est-ce|cómo|qué es|"
                    r"como (se|fazer|escrever)|o que é|wie (schreibe|macht|kann|man)|was ist|как (написать|"
                    r"сделать|составить)|что такое)|如何|怎么|什么是|どうやって|とは", re.I)

# Words of these kinds that are ambiguous in a request that does not name an artifact: "due pagine" is a length, a
# "presentazione" an introduction. A page needs a web word (else it is a document), a deck a slide word.
STRONG = {"page": re.compile(r"\bhtml\b|sito|website|web ?site|site web|sitio|web ?page|pagina web|page web|"
                             r"página web|webseite|landing|веб|网页|ウェブ"),
          "slides": re.compile(r"\bslides?\b|diapositiv|\bdeck\b|\bfolien\b|слайд|幻灯片|スライド")}


def _enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "interface", None), "artifact_proactive", False))


def request_kind(user_text: str) -> str | None:
    """The kind of artifact this request is worth (KINDS), or None when it should stay in the chat (module doc)."""
    text = " ".join(str(user_text or "").split())
    lowered = text.lower()
    if not text or len(text) > MAX_REQUEST_CHARS or ARTIFACT_INTENT.search(lowered):
        return None
    if not MAKE.search(lowered) or SHORT.search(lowered) or HOW_TO.search(lowered):
        return None
    for kind, words in _KIND_WORDS:
        if not words.search(lowered):
            continue
        if kind in STRONG and not STRONG[kind].search(lowered):
            if kind == "page":
                return "document"
            continue
        return kind
    return None


def for_turn(settings: Any, user_text: str, coding: bool, attachments: int = 0) -> dict[str, Any] | None:
    """turn_intent's intent for a request worth an artifact, with interface.artifact_proactive on; else None."""
    if coding or not _enabled(settings):
        return None
    kind = request_kind(user_text)
    return {"kind": kind, "compute": bool(attachments), "proactive": True} if kind else None


def offerable(text: str) -> bool:
    """True for an answer long enough for "Open as artifact"."""
    body = str(text or "").strip()
    return len(body) >= OFFER_MIN_CHARS or body.count("\n") + 1 >= OFFER_MIN_LINES


def _table(text: str) -> str | None:
    """The answer's one Markdown table when it is (nearly) all of the answer."""
    tables = [found.group(0) for found in answer_fallback._MD_TABLE.finditer(text)
              if answer_fallback._MD_RULE.search(found.group(0))]
    if len(tables) != 1 or not text.strip():
        return None
    return tables[0] if len(tables[0].strip()) >= TABLE_SHARE * len(text.strip()) else None


def from_answer(answer: str, user_text: str = "") -> tuple[str, dict[str, str], str] | None:
    """(kind, its file, title) of the artifact made from this answer; None for an empty answer."""
    text = str(answer or "").strip()
    if not text:
        return None
    blocks = answer_fallback._FENCE.findall(text)
    if len(blocks) == 1 and len(blocks[0][2]) >= MOSTLY * len(text):
        found = answer_fallback.pick(text, None)
        if found is not None:
            kind, source = found
            return kind, source, answer_fallback.title_of(source["content"], user_text, text, kind)
    table = _table(text)
    if table is not None:
        source = {"path": answer_fallback.PATHS["spreadsheet"], "content": table}
        return "spreadsheet", source, answer_fallback.title_of("", user_text, text, "spreadsheet")
    source = {"path": answer_fallback.PATHS["document"], "content": text}
    return "document", source, answer_fallback.title_of(text, user_text, text, "document")


def offer_on(settings: Any) -> bool:
    """interface.artifact_answer_offer (on by default): "Open as artifact" under a long answer."""
    return getattr(getattr(settings, "interface", None), "artifact_answer_offer", True) is not False


_MAKING = threading.Lock()          # a double click makes one artifact


def _made_before(service: Any, viewer: Any, message: dict[str, Any]) -> dict[str, Any] | None:
    """The artifact an earlier click made from this answer, while it still exists."""
    from engine.assistant.artifacts.store import ArtifactError

    for attachment in message.get("attachments") or []:
        if isinstance(attachment, dict) and attachment.get("kind") == "artifact" and attachment.get("from_answer"):
            try:
                return service.get(str(attachment.get("id") or ""), viewer)
            except ArtifactError:
                continue
    return None


def _request_of(services: ConversationStorage, conversation_id: str, message_id: str) -> str:
    """The user's message the answer replied to ("" when none): a title may come from its words."""
    messages = services.conversations.list_messages(conversation_id)
    at = next((index for index, message in enumerate(messages) if message["id"] == message_id), None)
    before = messages[:at] if at is not None else []
    return next((str(message.get("content") or "") for message in reversed(before) if message["role"] == "user"), "")


def make_from_message(services: ConversationStorage, viewer: Any, conversation_id: str,
                      message_id: str) -> tuple[dict[str, Any], bool] | None:
    """(the artifact, made now) from an answer of this chat; None when the message is not an answer of it. The
    artifact belongs to the chat (conversation_id), its card is saved on the answer (marked from_answer), and a
    second call answers the same artifact. ArtifactError passes up (the route answers it)."""
    from engine.assistant.artifacts.service import artifact_service
    from engine.tools.artifacts.common import card

    message = services.conversations.get_message(message_id)
    if not message or message.get("conversation_id") != conversation_id or message.get("role") != "assistant":
        return None
    service = artifact_service(services)
    with _MAKING:
        message = services.conversations.get_message(message_id) or message
        earlier = _made_before(service, viewer, message)
        if earlier is not None:
            return earlier, False
        made = from_answer(str(message.get("content") or ""), _request_of(services, conversation_id, message_id))
        if made is None:
            return None
        kind, source, title = made
        record = service.create(viewer, title or "Artifact", [source], kind, "", "", None, conversation_id, "assistant",
                                "From the answer")
        services.conversations.append_attachment(message_id, {**card(record), "from_answer": True})
    return record, True


__all__ = ["KINDS", "OFFER_MIN_CHARS", "OFFER_MIN_LINES", "for_turn", "from_answer", "make_from_message", "offer_on",
           "offerable", "request_kind"]
