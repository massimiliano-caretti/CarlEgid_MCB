"""
Artifacts CarlEgid proposes by itself (docs/ARTIFACTS.md §8, "Proactive artifacts"): content that is long and
self-contained (a document, a page, a diagram, a table to edit) belongs in an artifact, not in the chat. Two parts:

  request_kind(text)    a cheap deterministic decision on the REQUEST, before the model runs: a verb that makes
                        something ("write", "scrivi", "prepara"...) + a word of a kind worth keeping (a report, a
                        letter, a diagram, a web page, a table...), no word asking for something short, no "how do I
                        write...?". It never reads a request that already names an artifact (turn_intent.py does), a
                        coding or plan turn, nor any turn while interface.artifact_proactive is off (default: off until
                        the trial gpu-artifact-proactive, scripts/trials/trial_artifact_proactive.py, says it helps).
                        With interface.artifact_proactive_more_kinds (off until gpu-artifact-proactive-more) it also
                        proposes the concept map, timeline, form and board kinds (MORE_KINDS, checked first); off, the
                        routing is exactly the one before they existed.
                        Never for a request about a live fact (LIVE_REQUEST: timetables, fares, tickets; not prices
                        or opening hours, which a page of one's own also holds): its values come from a tool or not at all, never from a draft with
                        placeholders pushed into an artifact (2026-12-14, "a table of the trains from Pisa to Bologna").
                        Nor for a request that also asks for a picture, a song, a video or a voice (MEDIA_REQUEST):
                        an artifact turn would leave its media tools out.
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

import engine.agents.loop.live_data_check as live_data_check
from engine.assistant.artifacts import answer_fallback
from engine.assistant.artifacts.turn_intent import ARTIFACT_INTENT, KIND_WORDS
from engine.core.service_views import ConversationStorage

OFFER_MIN_CHARS = 1200            # an answer this long (or with this many lines) gets "Open as artifact"
OFFER_MIN_LINES = 30
MOSTLY = 0.6                      # one fenced block this share of the answer: the artifact is that block
TABLE_SHARE = 0.8                 # one table this share of the answer's characters: a spreadsheet
MAX_REQUEST_CHARS = 4000          # a longer message is material to work on, not a request to classify

# A request about a live fact (module doc): live_data_check.TIMETABLE plus fares and tickets.
# Not live_data_check.LIVE_FACT as it is: its "fare" also matches the Italian verb ("fare trekking").
LIVE_REQUEST = re.compile(live_data_check.TIMETABLE.pattern[:-len(r")(?!\w)")] + r"|fares|tariff\w*|bigliett\w*|"
                          r"tickets?)(?!\w)",
                          re.IGNORECASE)

# A request that also asks for a picture, a song, a video or a voice: its media tools come first, and an artifact turn
# would leave them out (2026-12-14, "make a picture, a song and a report" lost generate_image).
# Whole words only: "fotosintesi", "immaginare", "track my expenses" and "voci di spesa" are not media.
MEDIA_REQUEST = re.compile(r"(?<!\w)(?:images?|pictures?|photos?|photographs?|illustrations?|immagine|immagini|foto|"
                           r"fotografi[ae]|illustrazion[ei]|songs?|music|canzon[ei]|musica|brano|video|videos|audio|"
                           r"voice|podcasts?|vocale)(?!\w)", re.IGNORECASE)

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


# The four kinds of 2026-12-14, only with interface.artifact_proactive_more_kinds (off until its trial,
# gpu-artifact-proactive-more): (kind, named, trigger, own verb). A request takes the kind when it names it with a
# verb that makes something (MAKE), or when it says the thing the kind is for: a topic to schematise or organise (a
# concept map), a history with its stages (a timeline), a calculation to repeat with other numbers (a form), tasks
# to plan or organise (a board); the trigger's own verb ("schematizza", "calcola", "organizza") counts as MAKE.
_NAMED = {kind: words for kind, words in KIND_WORDS if kind in ("conceptmap", "timeline", "form", "board")}
_SCHEMA = re.compile(r"\bschema (di|del|della|dello|dei|degli|delle|sul|sulla|sui|sugli|sulle)\b(?!.*\b(database|"
                     r"sql|json|xml|db|elettric|circuit))|\bmapp[ae] (dei|delle|degli) (concetti|idee|argomenti)|"
                     r"\bmap of (the |my )?(ideas|concepts|topics)|\bschéma (de|du|des)\b|\besquema (de|del|da|do)\b|"
                     r"схем\w* (понятий|идей)")
_SCHEMATISE = re.compile(r"schematizz|schematis|schématis|esquematiz|organizza (le idee|i concetti|gli argomenti|"
                         r"l'argomento)|organi[sz]e (my |the |these )?(ideas|thoughts|concepts|notes)|organise[rz]? "
                         r"(mes |les )?idées|organiza(r)? (las |mis )?ideas|organizar (as |minhas )?ideias|ordne "
                         r"(meine |die )?(gedanken|ideen)|упорядоч\w* (мысли|идеи)|整理(思路|想法)|考えを整理")
_HISTORY = re.compile(r"\bstoria (di|del|della|dello|dell'|dei|degli|delle)\b|\bhistory of\b|\bhistoire (de|du|des)\b|"
                      r"\bhistoria (de|del)\b|\bhistória (de|do|da|dos|das)\b|\bgeschichte (de[rs]|von)\b|истори[яюи]\s|"
                      r"evoluzion|\bevolution\b|évolution|evolución|evolução|entwicklung (de[rs]|von)|эволюци|历史|歴史")
_STAGES = re.compile(r"\btapp[ae]\b|\bfasi\b|\bdate\b|\banni\b|secol|epoch|dalle origini|fino a oggi|stages|"
                     r"milestones|\bdates\b|\byears\b|centur|\beras?\b|étapes|siècle|époque|etapas|fechas|siglos|épocas|"
                     r"\bfases\b|\bdatas\b|séculos|etappen|meilensteine|jahrhundert|epochen|этап|\bвек|эпох|阶段|时期|"
                     r"年代|段階|時代")
_MILESTONES = re.compile(r"\btapp[ae] (principali|fondamentali|della|del|dello|dei|delle)|milestones|étapes clés|"
                         r"etapas (principales|clave)|meilensteine|ключев\w* этап|里程碑|マイルストーン")
_CALC = re.compile(r"calcol|calcul|\bcomput(e|es|ing)\b|work out|rechne|berechn|посчит|рассчит|вычисл|计算|算一下|計算")
_REPEAT = re.compile(r"altri (numeri|valori|importi|dati)|valori diversi|importi diversi|numeri diversi|ogni volta|"
                     r"qualsiasi (importo|valore|cifra|numero)|cambiando|variando|other (numbers|values|amounts|figures)|"
                     r"different (numbers|values|amounts)|any (amount|value|number)|each time|every time|whatever "
                     r"(amount|value)|autres (valeurs|montants|nombres|chiffres)|n'importe quel|otros (valores|números|"
                     r"importes)|cualquier (importe|valor|cantidad|número)|outros (valores|números)|qualquer (valor|"
                     r"quantia|número)|andere(n)? (werte|zahlen|beträge)|beliebige|други\w* (числа|значени)|"
                     r"любо\w* (сумм|значени|числ)|разны\w* (числа|значени|сумм)|不同的数|其他数字|任意|ほかの数|別の数")
_PLAN = re.compile(r"organizz(?!azion)|pianific|\bplan\b|\bplanning\b|organi[sz]e[rz]?\b|planifi|organiz(a|ar|e)\b|"
                   r"planear|planejar|planen|organisier|планир|спланир|организ|规划|计划|安排|計画|段取り")
_TASKS = re.compile(r"attività|compiti|cose da fare|\btasks?\b|to-?dos?\b|faccende|incombenze|tâches|choses à faire|"
                    r"tareas|pendientes|tarefas|afazeres|aufgaben|todos\b|задач|任务|待办|タスク|やること")
MORE_KINDS = ("conceptmap", "timeline", "form", "board")


# An older kind the request names keeps it against a trigger ("a report on the history of X with its dates" stays a
# document), except a page: in "plan the tasks for launching our website" the web word is the topic, not the format.
_YIELDS = ("page",)


def _more_kind(lowered: str, made: bool, older: str | None) -> str | None:
    """The first of MORE_KINDS this request names, else the first it asks for (the comments above), else None."""
    if made:
        for kind in MORE_KINDS:
            if _NAMED[kind].search(lowered):
                return kind
    if older is not None and older not in _YIELDS:
        return None
    if _SCHEMATISE.search(lowered) or (made and _SCHEMA.search(lowered)):
        return "conceptmap"
    if made and (_MILESTONES.search(lowered) or (_HISTORY.search(lowered) and _STAGES.search(lowered))):
        return "timeline"
    if _CALC.search(lowered) and _REPEAT.search(lowered):
        return "form"
    if _PLAN.search(lowered) and _TASKS.search(lowered):
        return "board"
    return None


def _older_kind(lowered: str) -> str | None:
    """The first of KINDS a request with a making verb is worth, else None."""
    for kind, words in _KIND_WORDS:
        if not words.search(lowered):
            continue
        if kind in STRONG and not STRONG[kind].search(lowered):
            if kind == "page":
                return "document"
            continue
        return kind
    return None


def _enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "interface", None), "artifact_proactive", False))


def _more(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "interface", None), "artifact_proactive_more_kinds", False))


def request_kind(user_text: str, more: bool = False) -> str | None:
    """The kind of artifact this request is worth (KINDS, and MORE_KINDS first when `more`), or None when it should
    stay in the chat (module doc). With more=False it is exactly the routing before MORE_KINDS existed."""
    text = " ".join(str(user_text or "").split())
    lowered = text.lower()
    if not text or len(text) > MAX_REQUEST_CHARS or ARTIFACT_INTENT.search(lowered):
        return None
    if any(rule.search(lowered) for rule in (SHORT, HOW_TO, LIVE_REQUEST, MEDIA_REQUEST)):
        return None
    made = bool(MAKE.search(lowered))
    older = _older_kind(lowered) if made else None
    if more:
        return _more_kind(lowered, made, older) or older
    return older


def for_turn(settings: Any, user_text: str, coding: bool, attachments: int = 0) -> dict[str, Any] | None:
    """turn_intent's intent for a request worth an artifact, with interface.artifact_proactive on; else None."""
    if coding or not _enabled(settings):
        return None
    kind = request_kind(user_text, _more(settings))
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


__all__ = ["KINDS", "MORE_KINDS", "OFFER_MIN_CHARS", "OFFER_MIN_LINES", "for_turn", "from_answer",
           "make_from_message", "offer_on", "offerable", "request_kind"]
