"""
The diagnosis of one past turn as a compact digest for the model (read-only, bounded, secrets masked).

  diagnose(sources, user_id, current_chat, about=, turns_back=, chat=, max_tokens=)
    1. the chat: the current one, or another of the SAME user's chats by name or id (the chat history's rule:
       ConversationStore.belongs_to; anything else is "not found", never "not yours"); the current chat with no
       earlier turn falls back to the user's most recent other chat (said in the header);
    2. the turn: n turns back, else the one whose request, tools and files share the most words with `about` (the
       user's words; the kind words of 9 languages map "video" / "filmato" / "视频" to the same kind), else the latest
       that made a file or had a failure, else the latest. In the current chat the running turn is never a candidate;
    3. its record (turn_record.py), evidence (evidence.py) and findings (divergence.py);
    4. the digest: a header, the METHOD, what was asked, the FINDINGS, then the tool calls, model calls, files made,
       work files, events, notes, log lines and the answer, each section cut to fit max_tokens (in that priority),
       masked with the coding scanner's mask_secrets.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from engine.agents.runs.diagnosis import evidence
from engine.agents.runs.diagnosis.cause import CauseClass, classify
from engine.agents.runs.diagnosis.divergence import MARKERS, Finding, findings, first_line
from engine.agents.runs.diagnosis.turn_record import Call, Turn, chat_turns, turn_record

DEFAULT_MAX_TOKENS = 1800
HARD_MAX_TOKENS = 4000
MIN_TOKENS = 400
REQUEST_CHARS, ARGS_CHARS, RESULT_CHARS, ANSWER_CHARS, NOTE_CHARS = 700, 480, 420, 500, 300
MAX_CALLS = 12
METHOD = ("Method: compare (1) what was asked, (2) what each tool was told, (3) what it reported and made. The cause "
          "is the FIRST point where they diverge: name it and quote its evidence line from below. Propose a general "
          "fix (a rule that holds for every request of this kind), never a special case for this one. If this "
          "evidence is not enough, say so and say what is missing (a work file can be read whole with read_file).")

# Multilingual user-input data (it, en, fr, es, pt, de, ru, zh, ja): the words of a kind of output, mapped to one
# token so "il filmato" finds the turn of generate_video and "the picture" the turn of generate_image
KINDS = {
    "video": "video videos filmato filmati clip animazione animation animated film movie scene scena render vidéo "
             "vídeo animación animação видео анимация 视频 动画 動画 アニメ mp4 webm mov",
    "image": "image images immagine immagini foto photo photos picture pictures disegno drawing illustrazione "
             "illustration ritratto portrait logo poster bild bilder imagen imagem изображение картинка фото 图片 "
             "图像 照片 画像 写真 png jpg jpeg webp",
    "audio": "audio musica music canzone song brano voce voice suono sound podcast musique música musik музыка "
             "голос 音乐 音频 音楽 音声 mp3 wav flac ogg",
    "document": "documento document documents pdf slide slides presentazione presentation docx xlsx pptx foglio "
                "spreadsheet report rapport informe relatório bericht документ 文档 文書",
    "page": "pagina page pages sito website applice artifact html app dashboard seite página страница 网页 ページ",
    "code": "codice code script scripts programma program python test tests funzione function código programm "
            "код 代码 コード",
}
KIND_OF = {word: kind for kind, words in KINDS.items() for word in words.split()}
WORD = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass
class Sources:
    """What a diagnosis reads (the engine's services, or fakes in the tests)."""
    conversations: Any
    settings: Any = None
    database: Any = None
    task_store: Any = None
    tool_lookup: Callable[[str], Any] | None = None
    measure: Callable[[Path], float | None] | None = None      # a media file's length (None: ffprobe)
    log_path: Path | None = None                               # None: <data_dir>/logs/engine.log
    workspace_of: Callable[[str], Path | None] | None = None   # None: the chat's working folder


@dataclass
class Diagnosis:
    text: str
    ok: bool = True
    chat_id: str = ""
    turn: int = 0
    tokens: int = 0
    findings: list[Finding] = field(default_factory=list)
    elapsed_ms: float = 0.0
    cause: CauseClass | None = None              # EV-2: the cause class named by code (cause.py)
    message_id: str = ""                         # the diagnosed turn's request: what a pin names
    request: str = ""


# ---------------------------------------------------------------- which chat, which turn

def _own_chat(sources: Sources, user_id: str | None, wanted: str, current: dict | None) -> dict | None:
    """Another chat of the same user, by id or by name (exact, then part of it); None when there is none."""
    store = sources.conversations
    found = store.get_conversation(wanted) if re.fullmatch(r"[\w-]{6,64}", wanted) else None
    if found is not None:
        return found if store.belongs_to(found, user_id) else None
    chats = list(store.list_conversations(user_id=user_id))
    project = (current or {}).get("project_id")
    if project:
        chats += list(store.list_conversations(user_id=user_id, project_id=project))
    name = wanted.strip().strip("\"'“”«»").lower()
    for match in ([c for c in chats if str(c.get("title") or "").lower() == name],
                  [c for c in chats if name and name in str(c.get("title") or "").lower()]):
        mine = [c for c in match if store.belongs_to(c, user_id)]
        if mine:
            return mine[0]
    return None


def _latest_other_chat(sources: Sources, user_id: str | None, current_id: str) -> dict | None:
    chats = [c for c in sources.conversations.list_conversations(user_id=user_id) if c.get("id") != current_id
             and sources.conversations.belongs_to(c, user_id)]
    return max(chats, key=lambda c: str(c.get("updated_at") or ""), default=None)


def words(text: str) -> set[str]:
    """The words of a text (lower case, 3+ letters or with a digit), each kind word also as its kind."""
    found = {w for w in WORD.findall(str(text or "").lower()) if len(w) >= 3 or any(ch.isdigit() for ch in w)
             or not w.isascii()}
    return found | {KIND_OF[w] for w in found if w in KIND_OF}


def _turn_words(part: list[dict]) -> set[str]:
    texts = [str(part[0].get("content") or "")]
    for message in part:
        for call in message.get("tool_calls") or []:
            texts.append(str(call.get("name") or "").replace("_", " "))
        for item in message.get("attachments") or []:
            if isinstance(item, dict):
                texts.append(f"{Path(str(item.get('name') or '')).stem} {Path(str(item.get('name') or '')).suffix[1:]} "
                             f"{item.get('kind') or ''}")
    return words(" ".join(texts))


def _made_or_failed(part: list[dict]) -> bool:
    return any(m.get("role") == "tool" and (m.get("tool_ok") is False or m.get("attachments")) for m in part)


def choose(turns: list[tuple[dict, list[dict]]], about: str = "", turns_back: int | None = None) -> int | None:
    """The position of the turn the user means among `turns` (oldest first); None when there is none."""
    if not turns:
        return None
    if turns_back:
        return len(turns) - turns_back if 1 <= turns_back <= len(turns) else None
    wanted = words(about)
    if wanted:
        scores = [len(wanted & _turn_words(part)) for _, part in turns]
        best = max(scores)
        if best > 0:
            return max(i for i, score in enumerate(scores) if score == best)        # the latest of the best
    made = [i for i, (_, part) in enumerate(turns) if _made_or_failed(part)]
    if made:
        return made[-1]
    with_tools = [i for i, (_, part) in enumerate(turns) if any(m.get("tool_calls") for m in part)]
    return with_tools[-1] if with_tools else len(turns) - 1


# ---------------------------------------------------------------- the digest

def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def important(output: str, limit: int = RESULT_CHARS) -> str:
    """A result's head, its lines that say something went wrong or was changed, and its last line."""
    lines = [line.strip() for line in str(output or "").splitlines() if line.strip()]
    if len(" / ".join(lines)) <= limit:
        return " / ".join(lines)
    flagged = [line for line in lines[2:-1] if any(p.search(line) for _, p in MARKERS)
               or re.search(r"error|warn|fail", line, re.IGNORECASE)]
    picked = list(dict.fromkeys([*lines[:2], *flagged, lines[-1]]))
    return _clip(" / ".join(picked), limit)


def _state(call: Call) -> str:
    if call.denied:
        return "DENIED"
    return {True: "ok", False: "FAILED", None: "NO RESULT"}[call.ok]


def _calls_section(turn: Turn) -> list[str]:
    calls = turn.calls
    if len(calls) > MAX_CALLS:                      # the first ones, every failure, then the latest
        failed = [c.number for c in calls if c.ok is not True or c.denied]
        first, latest = [c.number for c in calls[:3]], [c.number for c in calls[-(MAX_CALLS - 3):]]
        keep = set(list(dict.fromkeys([*first, *failed[:MAX_CALLS - 6], *reversed(latest)]))[:MAX_CALLS])
        calls = [c for c in calls if c.number in keep]
    lines = [f"TOOL CALLS ({len(turn.calls)}):"]
    for call in calls:
        took = f" {call.duration_s:.1f} s" if isinstance(call.duration_s, (int, float)) else ""
        lines.append(f"{call.number}. {call.name} {_state(call)}{took}")
        lines.append(f"   args: {_clip(json.dumps(call.arguments, ensure_ascii=False, default=str), ARGS_CHARS)}")
        if call.output:
            lines.append(f"   result: {important(call.output)}")
    if len(calls) < len(turn.calls):
        lines.append(f"({len(turn.calls) - len(calls)} more calls not shown)")
    return lines if turn.calls else ["TOOL CALLS: none"]


def _model_section(turn: Turn) -> list[str]:
    calls = turn.model_calls
    if not calls:
        return [f"MODEL CALLS: not recorded{f' (model {turn.model})' if turn.model else ''}"]
    models = sorted({str(c.get("model")) for c in calls if c.get("model")})
    prompt = max((c.get("prompt_tokens") or 0 for c in calls), default=0)
    window = max((c.get("num_ctx") or 0 for c in calls), default=0)
    output = sum(c.get("eval_tokens") or 0 for c in calls)
    seconds = sum(c.get("duration_s") or 0 for c in calls)
    of = f" of a {window}-token window" if window else ""
    return [f"MODEL CALLS: {len(calls)} ({', '.join(models) or '?'}), largest prompt {prompt} tokens{of}, output "
            f"{output} tokens, {seconds:.1f} s"]


def _size(size: int | None) -> str:
    if size is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return "?"


def _files_section(facts: list[dict]) -> list[str]:
    if not facts:
        return ["FILES MADE: none"]
    lines = ["FILES MADE:"]
    for fact in facts[:8]:
        length = f", {fact['seconds']:.1f} s" if fact.get("seconds") else ""
        where = "" if fact["exists"] else ", NOT on disk any more"
        lines.append(f"- {fact['name']} ({fact['kind'] or 'file'}, {_size(fact['size'])}{length}{where})")
    return lines


def _work_section(work: list[dict]) -> list[str]:
    if not work:
        return []
    lines = ["WORK FILES (declared by the tools as diagnostic; changed during the turn):"]
    for item in work:
        stamp = time.strftime("%H:%M:%S", time.localtime(item["modified"]))
        lines.append(f"- {item['path']} ({item['tool']}, {_size(item['size'])}, {stamp}):")
        lines += [f"  {line}" for line in item["text"].splitlines()]
    return lines


def _events_section(turn: Turn) -> list[str]:
    shown = [e for e in turn.events if e["kind"] not in ("visual_check", "error")]
    shown.sort(key=lambda e: e.get("problem") is not True)
    return (["EVENTS (the loop's decisions):"] + [f"- {e['kind']}: {_clip(first_line(e['text']), 200)}"
                                                  for e in shown[:8]]) if shown else []


def _header(turn: Turn, title: str, where: str) -> list[str]:
    started = datetime.fromtimestamp(turn.started).strftime("%Y-%m-%d %H:%M:%S") if turn.started else "?"
    took = f", {turn.ended - turn.started:.0f} s" if turn.started and turn.ended else ""
    status = turn.status or "unknown"
    return [f"[Diagnosis of a past turn, read-only: chat \"{title}\" ({where}), turn {turn.index} of {turn.total}, "
            f"started {started}{took}, status {status}, model {turn.model or '?'}; from: {', '.join(turn.sources)}]",
            METHOD]


def fit(sections: list[list[str]], max_tokens: int) -> tuple[str, int]:
    """The sections in priority order within max_tokens: a section that does not fit is cut, and says so."""
    from engine.llm.context.context_builder import estimate_text_tokens

    out: list[str] = []
    used = 0
    for lines in sections:
        for position, line in enumerate(lines):
            cost = estimate_text_tokens(line) + 1
            if used + cost > max_tokens:
                if position and used + 12 <= max_tokens:
                    out.append(f"(... {len(lines) - position} more lines of this part left out: size bound)")
                    used += 12
                break
            out.append(line)
            used += cost
    return "\n".join(out), used


def render(turn: Turn, title: str, where: str, found: list[Finding], facts: list[dict], work: list[dict],
           log: list[str], max_tokens: int) -> tuple[str, int]:
    sections = [
        _header(turn, title, where),
        [f"ASKED: {_clip(turn.request, REQUEST_CHARS)}"],
        ["FINDINGS (checked by code, no model):", *[f.line() for f in found]] if found else
        ["FINDINGS: none by code. Compare the request with the calls yourself."],
        _calls_section(turn),
        _model_section(turn),
        _files_section(facts),
        _work_section(work),
        _events_section(turn),
        ["NOTES CarlEgid gave the model:", *[f"- {_clip(note, NOTE_CHARS)}" for note in turn.notes[:4]]]
        if turn.notes else [],
        ["LOG (engine.log, this chat, that turn):", *log] if log else [],
        [f"ANSWER GIVEN: {_clip(turn.answer, ANSWER_CHARS)}" if turn.answer else "ANSWER GIVEN: none"],
    ]
    return fit([s for s in sections if s], max_tokens)


def _workspace(settings: Any, chat_id: str) -> Path | None:
    try:
        from engine.storage.temporary_chat import chat_folder

        return chat_folder(Path(settings.paths.workspace_dir), chat_id, "workspace")
    except Exception:
        return None


def diagnose(sources: Sources, user_id: str | None, current_chat: str, *, about: str = "",
             turns_back: int | None = None, chat: str = "", max_tokens: int = DEFAULT_MAX_TOKENS) -> Diagnosis:
    """The digest of the turn the user means (module docstring). Never writes anything."""
    from engine.coding.verification.security.secret_scan import mask_secrets

    began = time.perf_counter()
    store = sources.conversations
    current = store.get_conversation(current_chat) if current_chat else None
    if chat.strip():
        target = _own_chat(sources, user_id, chat, current)
        if target is None:
            return Diagnosis(f"No chat of yours is called \"{chat.strip()[:80]}\".", ok=False)
    else:
        if current is not None and not store.belongs_to(current, user_id):
            return Diagnosis("This chat's record is not available.", ok=False)
        target = current
    turns = chat_turns(store, target["id"]) if target is not None else []
    candidates = turns[:-1] if target is not None and target["id"] == current_chat else turns
    where = "this chat" if target is not None and target["id"] == current_chat else "another of your chats"
    if not candidates and not chat.strip():
        other = _latest_other_chat(sources, user_id, current_chat)
        if other is not None:
            target, where = other, "your most recent other chat: this one has no earlier turn"
            turns = candidates = chat_turns(store, other["id"])
    if not about and current_chat and target is not None:
        about = store.last_user_text(current_chat) if hasattr(store, "last_user_text") else ""
    position = choose(candidates, about, turns_back)
    if target is None or position is None:
        return Diagnosis("No earlier turn to diagnose" + (f" ({turns_back} turns back)" if turns_back else "") + ".",
                         ok=False)
    settings = sources.settings
    traces = None
    if settings is not None:
        from engine.agents.runs.turn_trace import traces_root
        traces = traces_root(settings)
    turn = turn_record(target["id"], turns, position, task_store=sources.task_store, database=sources.database,
                       traces_root=traces)
    facts = evidence.file_facts(turn.files, sources.measure)
    log_path = sources.log_path or (Path(settings.paths.data_dir) / "logs" / "engine.log" if settings else None)
    span = evidence.window(turn.started, turn.ended, turn.next_started)
    log = evidence.log_lines(log_path, turn.chat_id, span)
    workspace = (sources.workspace_of or (lambda chat_id: _workspace(settings, chat_id)))(turn.chat_id)
    work = evidence.work_files(workspace, [c.name for c in turn.calls], sources.tool_lookup, span)
    found = findings(turn, facts, log, sources.tool_lookup)
    found += [Finding("not loaded / missing", f"{f['name']} is not on disk any more") for f in facts if not f["exists"]]
    limit = max(MIN_TOKENS, min(int(max_tokens or DEFAULT_MAX_TOKENS), HARD_MAX_TOKENS))
    text, tokens = render(turn, str(target.get("title") or "untitled"), where, found, facts, work, log, limit)
    masked, _ = mask_secrets(text)
    return Diagnosis(masked, chat_id=turn.chat_id, turn=turn.index, tokens=tokens, findings=found,
                     elapsed_ms=round((time.perf_counter() - began) * 1000, 1), cause=classify(found),
                     message_id=turn.message_ids[0] if turn.message_ids else "", request=turn.request)
