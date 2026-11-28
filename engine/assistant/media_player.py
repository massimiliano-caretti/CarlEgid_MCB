"""
Media player of the web interface, engine side: what the model knows about it and the instant commands.

The interface has a persistent player panel next to the chat (interface/js/components/media_player.js). With every
message it sends the player state (ChatTurnRequest.media_state): title, source, position, duration, playing or
paused, volume, queue. Here:

  - normalize_state()   validates that untrusted snapshot (types, lengths), None when no player is open
  - state_note()        one short line the model receives as a step note (AgentLoop.add_note: appended after the
                        user message, so the prompt prefix of the turn stays byte-identical)
  - match_command()     very short commands ("pausa", "stop", "louder", "dall'inizio"...) recognised WITHOUT a
                        model turn when a player is open: the chat runner answers them instantly (fast path)
  - media_event()       the "media" stream event that tells the interface to execute a command

Voice input and the wake word produce normal chat messages, so they reach the fast path too.
"""

from __future__ import annotations

import re
import unicodedata

from engine.core import legacy_ids, stream_events
from engine.core.ids import new_id
from engine.core.service_views import ConversationStorage, ToolCatalogue

# Actions understood by the interface player (media_control tool, fast path, "media" stream events)
ACTIONS = ("play", "pause", "resume", "restart", "seek", "volume", "mute", "unmute", "next", "previous", "close",
           "show_queue", "clear_queue", "status")
PROVIDERS = ("youtube", "vimeo", "dailymotion", "soundcloud", "audio", "video")
VOLUME_STEP = 15                    # "louder" / "quieter": percentage points
SEEK_STEP_S = 10                    # "back a bit" without a number
MAX_COMMAND_WORDS = 6               # longer messages always go to the model
MAX_TITLE_CHARS = 160
MAX_QUEUE_TITLES = 5

# Multilingual user-input data (like KEYWORD_TOOLS in engine/agents/tool_choice/tool_selector/): whole short messages,
# matched after lower-casing, removing accents, punctuation, a leading wake word / "ok" and a trailing "please".
# (pattern, action, value): value None = no argument; "{n}" = the number captured by the pattern.
# Order matters: the first full match wins.
FAST_COMMANDS: list[tuple[str, str, str | None]] = [
    # seek with a number of seconds: "avanti di 30 secondi", "skip 30 seconds", "indietro 10", "back 15"
    (r"(vai )?(avanti|forward|skip( ahead)?|salta|avance|adelanta|vorspulen|vor|avancar)( di| by| de| um)? (\d{1,4})"
     r"( ?(s|sec|secondi|secondo|seconds?|secondes?|segundos?|sekunden))?", "seek", "+{n}"),
    (r"(torna |vai )?(indietro|back|rewind|recule|retrocede|atras|zuruck|zurückspulen|volta)( di| by| de| um)? (\d{1,4})"
     r"( ?(s|sec|secondi|secondo|seconds?|secondes?|segundos?|sekunden))?", "seek", "-{n}"),
    # restart: "rimettilo dall'inizio", "da capo", "from the beginning"
    (r"(rimetti(lo|la)? |riparti |ricomincia |torna |metti(lo|la)? |play (it )?|start (it )?|reprends |vuelve |"
     r"empieza )?(dall ?inizio|da capo|dal principio|from the (beginning|start|top)|du debut|desde el principio|"
     r"de nuevo|do inicio|do comeco)", "restart", None),
    (r"ricomincia|riavvia|restart|start over|recommence|reinicia|neu starten|von vorne|recomeca", "restart", None),
    # pause / stop (stop keeps the player: it can be resumed)
    (r"(metti )?(in )?pausa|pause|ferma(lo|la|ti)?|fermati|stop|basta|halt|stopp|anhalten|arrete|arretez|para|pare|"
     r"pausa(lo|la)?|pause it|stop it|hold on|pausieren|一時停止|暂停|停止|пауза|стоп", "pause", None),
    # resume / play
    (r"riprendi|continua|riparti|vai|play|resume|unpause|continue|go on|keep playing|reprends|reprendre|lecture|"
     r"reanuda|continua|sigue|weiter|fortsetzen|abspielen|retoma|retomar|continuar|продолжи|继续|再生|続けて",
     "resume", None),
    # volume
    (r"(alza( il volume| l ?audio)?|piu forte|volume su|su il volume|aumenta( il volume)?|louder|volume up|"
     r"turn it up|turn up( the volume)?|plus fort|monte le son|mas alto|sube( el volumen)?|lauter|mais alto|"
     r"aumenta o volume|громче|大声点|大きく)", "volume", f"+{VOLUME_STEP}"),
    (r"(abbassa( il volume| l ?audio)?|piu piano|volume giu|giu il volume|diminuisci( il volume)?|quieter|softer|"
     r"volume down|turn it down|turn down( the volume)?|moins fort|baisse le son|mas bajo|baja( el volumen)?|leiser|"
     r"mais baixo|abaixa o volume|тише|小声点|小さく)", "volume", f"-{VOLUME_STEP}"),
    (r"(volume|vol) (al )?(\d{1,3})( ?%| percento| percent)?", "volume", "{n}"),
    (r"muto|silenzio|togli (l ?audio|il suono)|mute|silence|coupe le son|silencio|stumm|mudo|без звука|静音|ミュート",
     "mute", None),
    (r"(riattiva|rimetti) (l ?audio|il suono)|togli (il )?muto|unmute|remets le son|activa el sonido|ton an|"
     r"ativa o som", "unmute", None),
    # queue
    (r"(il |la )?(prossim[oa]|successiv[oa])( brano| canzone| video| episodio)?|avanti|salta|next( one| song| track| video)?|"
     r"skip( it| this)?|suivant|siguiente|nachster|nächster|proximo|下一首|次", "next", None),
    (r"(il |la )?precedente( brano| canzone| video| episodio)?|previous( one| song| track| video)?|go back|"
     r"precedent|anterior|vorheriger|zuruck|上一首|前", "previous", None),
    (r"chiudi (il )?(player|lettore|video|la musica)|spegni (il player|la musica)|close (the )?(player|video|music)|"
     r"ferme le lecteur|cierra el reproductor|player schliessen|fecha o player", "close", None),
]
_COMPILED = [(re.compile(rf"(?:{pattern})"), action, value) for pattern, action, value in FAST_COMMANDS]
# the words a command may open with: a call, the default main person's name (legacy_ids), a softener
_LEADING = re.compile(r"^(?:(?:hey|ehi|ok|okay|" + re.escape(legacy_ids.MAIN_NAME.lower()) + r"|carlegid|dai|allora|please|per favore|perfavore|"
                      r"s'il te plait|por favor|bitte)\s+)+")
_TRAILING = re.compile(r"(?:\s+(?:please|per favore|perfavore|grazie|thanks|thank you|s'il te plait|por favor|bitte|"
                       r"subito|now|ora|adesso))+$")


def _fold(text: str) -> str:
    """Lower case, accents removed (Latin scripts only: CJK/Cyrillic are kept), punctuation -> spaces."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[’'`]", " ", text)
    text = re.sub(r"[^\w\s%+-]", " ", text)
    return " ".join(text.split())


def match_command(text: str) -> dict | None:
    """
    {"action", "value"} when the WHOLE message is a short player command ("pausa", "più forte", "skip 30 seconds"),
    otherwise None (the message goes to the model). Only meaningful while a player is open.
    """
    folded = _fold(text or "")
    if not folded or len(folded.split()) > MAX_COMMAND_WORDS:
        return None
    folded = _TRAILING.sub("", _LEADING.sub("", folded)).strip()
    if not folded:
        return None
    for pattern, action, value in _COMPILED:
        match = pattern.fullmatch(folded)
        if not match:
            continue
        if value and "{n}" in value:
            number = next((group for group in reversed(match.groups()) if group and group.isdigit()), None)
            if number is None:
                continue
            value = value.replace("{n}", str(int(number)))
        return {"action": action, "value": value}
    return None


# ---------------------------------------------------------------------------
# State reported by the interface
# ---------------------------------------------------------------------------

def _number(value, low: float = 0.0, high: float = 10 ** 7) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:                                  # NaN
        return None
    return max(low, min(high, number))


def _text(value, limit: int = MAX_TITLE_CHARS) -> str:
    return " ".join(str(value or "").split())[:limit]


def normalize_state(raw) -> dict | None:
    """The player snapshot sent by the browser (untrusted), cleaned; None when no player is open."""
    if not isinstance(raw, dict) or not raw.get("title") and not raw.get("source_url"):
        return None
    provider = raw.get("provider") if raw.get("provider") in PROVIDERS else "video"
    queue = raw.get("queue") if isinstance(raw.get("queue"), list) else []
    state = {
        "title": _text(raw.get("title")) or "untitled",
        "provider": provider,
        "source_url": _text(raw.get("source_url"), 500),
        "position": _number(raw.get("position")),
        "duration": _number(raw.get("duration")),
        "playing": bool(raw.get("playing")),
        "volume": _number(raw.get("volume"), 0, 100),
        "muted": bool(raw.get("muted")),
        "queue": [_text(item, 80) for item in queue[:MAX_QUEUE_TITLES] if isinstance(item, str)],
        "queue_index": int(_number(raw.get("queue_index"), 0, 10 ** 4) or 0),
        "queue_length": int(_number(raw.get("queue_length"), 0, 10 ** 4) or 0),
    }
    return state


def clock(seconds: float | None) -> str:
    """Seconds -> m:ss or h:mm:ss ("?" when unknown)."""
    if seconds is None:
        return "?"
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def describe_state(state: dict | None) -> str:
    """One line: what is open in the player and where it is."""
    if not state:
        return "No media player is open."
    status = "playing" if state["playing"] else "paused"
    volume = "muted" if state["muted"] else (f"volume {int(state['volume'])}%" if state["volume"] is not None else "")
    parts = [f"'{state['title']}' ({state['provider']})", status,
             f"{clock(state['position'])} / {clock(state['duration'])}", volume]
    line = "Media player: " + ", ".join(part for part in parts if part)
    if state["queue_length"] > 1:
        line += f"; queue item {state['queue_index'] + 1} of {state['queue_length']}"
    return line + "."


def state_note(state: dict | None) -> str:
    """Step note for the model when a player is open ("" otherwise)."""
    if not state:
        return ""
    return describe_state(state) + " Control it with media_control (pause, resume, restart, seek, volume, next...)."


def media_event(action: str, value: str | None = None, **extra) -> stream_events.StreamEvent:
    """Command for the interface player. The id lets the interface ignore a replayed event (reconnection)."""
    return stream_events.StreamEvent("media", {"id": new_id(), "action": action, "value": value, **extra})


def command_card(command: dict) -> dict:
    """File-less chat attachment recording an instant player command (the interface shows a translated label)."""
    return {"id": new_id(), "kind": "media_command", "name": "media", "action": command["action"],
            "value": command.get("value")}


def instant_command(request) -> dict | None:
    """The player command of a plain short message while a player is open (fast path), otherwise None."""
    if (normalize_state(getattr(request, "media_state", None)) is None or request.regenerate or request.edit_message_id
            or request.resume or request.plan_approved or request.attachment_ids):
        return None
    return match_command(request.message)


async def answer_instantly(services: ConversationStorage, request, conversation_id: str, record_user_message, emit) -> bool:
    """
    Fast path of the chat runner: a short player command ("pausa", "louder"...) is executed by the interface
    WITHOUT a model turn. The user message and a file-less answer card are saved, so the chat (and the model, at the
    next turn) see what happened. Returns False when the message is not such a command.
    """
    command = instant_command(request)
    if command is None:
        return False
    record_user_message(request, conversation_id)
    await emit(stream_events.history(services.conversations.list_messages(conversation_id), full=False))
    await emit(media_event(command["action"], command["value"]))
    card = command_card(command)
    message = services.conversations.add_message(conversation_id, "assistant", "", attachments=[card])
    await emit(stream_events.attachment(card))
    await emit(stream_events.message_end(message))
    return True


def with_media_tools(services: ToolCatalogue, tools: list, state: dict | None) -> list:
    """With a player open, media_control is offered even when the request did not name it ("rimettilo dall'inizio")."""
    if not state or any(tool.name == "media_control" for tool in tools):
        return tools
    control = services.tools.get("media_control")
    return tools + [control] if control is not None else tools
