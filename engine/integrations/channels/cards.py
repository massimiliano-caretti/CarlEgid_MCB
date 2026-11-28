"""
Answer cards rendered for a remote channel.

The answers of CarlEgid carry file-less "cards" (sources, follow-up suggestions, todo lists, to-do items, a shared
location...) and real files (generated images, documents). A channel shows what it can:
  - files: sent as files when the channel supports attachments (and they are small enough), otherwise one line
    "name (open CarlEgid to see it)";
  - cards with a text form: a short text block (numbered sources with their links, suggestions, checklist...);
  - cards that only make sense in CarlEgid (verification, arena, git, plan...): left out.
Attachments never need a `path` (cards have none).
"""

from __future__ import annotations

import math
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.core.i18n import msg

MAX_SOURCES = 8
MAX_LABEL_CHARS = 120
LOCATION_KIND = "location"
CHANNEL_KIND = "channel"
# Editor context attached with @ mentions (VS Code extension: @file, @folder, @problems, @terminal, @git-diff, @symbol)
CONTEXT_KIND = "context"
CONTEXT_MENTIONS = ("file", "folder", "problems", "terminal", "git-diff", "symbol", "selection")
MAX_CONTEXT_CARDS = 8
MAX_CONTEXT_CHARS = 16_000                # one attached block
MAX_CONTEXT_TOTAL_CHARS = 40_000          # all the blocks of one message
# Inline comments the user wrote on a diff (interface/js/components/review_comments.js), sent with the next message
REVIEW_COMMENTS_KIND = "review_comments"
REVIEW_COMMENTS_HEADER = "[Review comments]"
MAX_REVIEW_COMMENTS = 30
MAX_REVIEW_COMMENT_CHARS = 1000
MAX_REVIEW_PATH_CHARS = 400


@dataclass
class OutgoingFile:
    path: Path
    name: str
    mime: str
    size: int

    @property
    def is_image(self) -> bool:
        return self.mime.startswith("image/")


def location_link(lat: float, lon: float) -> str:
    return f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=16/{lat:.6f}/{lon:.6f}"


def location_card(lat: Any, lon: Any, accuracy: Any = None, label: Any = "") -> dict | None:
    """A validated location card (None when the coordinates are not valid)."""
    from engine.core.ids import new_id

    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    card = {"id": new_id(), "kind": LOCATION_KIND, "name": "location", "lat": round(lat, 6), "lon": round(lon, 6)}
    try:
        accuracy = float(accuracy) if accuracy is not None else None
    except (TypeError, ValueError):
        accuracy = None
    if accuracy is not None and math.isfinite(accuracy) and accuracy >= 0:
        card["accuracy_m"] = round(min(accuracy, 1e6))
    label = str(label or "").strip()[:MAX_LABEL_CHARS]
    if label:
        card["label"] = label
    return card


def context_card(mention: Any, label: Any, text: Any, *, budget: int = MAX_CONTEXT_CHARS) -> dict | None:
    """A validated context block attached with an @ mention (None when the mention or the text is not valid)."""
    from engine.core.ids import new_id

    mention = str(mention or "").strip().lower()
    text = str(text or "")
    if mention not in CONTEXT_MENTIONS or not text.strip() or budget <= 0:
        return None
    limit = min(MAX_CONTEXT_CHARS, budget)
    truncated = len(text) > limit
    card = {"id": new_id(), "kind": CONTEXT_KIND, "name": f"@{mention}", "mention": mention,
            "label": str(label or "").strip()[:MAX_LABEL_CHARS], "text": text[:limit]}
    if truncated:
        card["truncated"] = True
    return card


def review_comments_card(comments: Any) -> dict | None:
    """
    The user's inline comments on a diff as one card: the comments ({path, line, text}, validated and capped) and
    the block the model reads, "[Review comments]\n- path:line: text" (stored with the message: the same bytes at
    every later turn). None when no comment is valid.
    """
    from engine.core.ids import new_id

    rows: list[dict] = []
    for item in comments if isinstance(comments, list) else []:
        if not isinstance(item, dict) or len(rows) >= MAX_REVIEW_COMMENTS:
            continue
        path = " ".join(str(item.get("path") or "").split())[:MAX_REVIEW_PATH_CHARS]
        text = " ".join(str(item.get("text") or "").split())[:MAX_REVIEW_COMMENT_CHARS]
        try:
            line = int(item.get("line"))
        except (TypeError, ValueError):
            line = 0
        if path and text and line > 0:
            rows.append({"path": path, "line": line, "text": text})
    if not rows:
        return None
    block = "\n".join([REVIEW_COMMENTS_HEADER, *(f"- {row['path']}:{row['line']}: {row['text']}" for row in rows)])
    return {"id": new_id(), "kind": REVIEW_COMMENTS_KIND, "name": REVIEW_COMMENTS_KIND, "comments": rows, "text": block}


def sanitize_user_cards(cards: Any) -> list[dict]:
    """
    Cards a client may attach to a user message: valid locations, @ mention context blocks (capped in number and
    size) and one card of inline review comments; anything else is dropped.
    """
    locations: list[dict] = []
    contexts: list[dict] = []
    reviews: list[dict] = []
    budget = MAX_CONTEXT_TOTAL_CHARS
    for card in cards if isinstance(cards, list) else []:
        if not isinstance(card, dict):
            continue
        if card.get("kind") == LOCATION_KIND and len(locations) < 3:
            made = location_card(card.get("lat"), card.get("lon"), card.get("accuracy_m"), card.get("label"))
            if made:
                locations.append(made)
        elif card.get("kind") == CONTEXT_KIND and len(contexts) < MAX_CONTEXT_CARDS:
            made = context_card(card.get("mention"), card.get("label"), card.get("text"), budget=budget)
            if made:
                budget -= len(made["text"])
                contexts.append(made)
        elif card.get("kind") == REVIEW_COMMENTS_KIND and not reviews:
            made = review_comments_card(card.get("comments"))
            if made:
                reviews.append(made)
    return locations + contexts + reviews


def channel_card(name: str, label: str) -> dict:
    """Marks a user message as written on a remote channel (the PC shows "via Telegram")."""
    from engine.core.ids import new_id
    return {"id": new_id(), "kind": CHANNEL_KIND, "name": "channel", "channel": name, "label": label}


def card_text(card: dict) -> str:
    """Text form of one card ('' when it has none)."""
    kind = card.get("kind")
    if kind == "sources":
        lines = []
        for source in [item for item in card.get("items") or [] if isinstance(item, dict)][:MAX_SOURCES]:
            url = str(source.get("url") or "")
            if url.startswith(("https://", "http://")):
                title = str(source.get("title") or source.get("domain") or url)[:MAX_LABEL_CHARS]
                lines.append(f"[{source.get('n', len(lines) + 1)}] {title} - {url}")
        return (msg("Sources:") + "\n" + "\n".join(lines)) if lines else ""
    if kind in ("suggestions", "choices"):
        options = [str(o)[:MAX_LABEL_CHARS] for o in card.get("options") or [] if str(o).strip()]
        if not options:
            return ""
        title = msg("You could ask:") if kind == "suggestions" else msg("Options:")
        return title + "\n" + "\n".join(f"- {option}" for option in options)
    if kind == "todos":
        marks = {"completed": "[x]", "done": "[x]", "cancelled": "[-]", "in_progress": "[>]"}
        items = [f"{marks.get(str(i.get('status')), '[ ]')} {str(i.get('text') or '')[:MAX_LABEL_CHARS]}"
                 for i in card.get("items") or [] if isinstance(i, dict)]
        return "\n".join(items)
    if kind == "user_action":
        text = msg("To do for you: {title}", title=str(card.get("title") or ""))
        command = str(card.get("command") or "").strip()
        return f"{text}\n{command}" if command else str(text)
    if kind == LOCATION_KIND:
        try:
            link = location_link(float(card["lat"]), float(card["lon"]))
        except (KeyError, TypeError, ValueError):
            return ""
        return f"{card.get('label') or msg('Location')}: {link}"
    if kind == "preview":
        return msg("Shown in CarlEgid: {title}", title=str(card.get("title") or ""))
    return ""


def render_cards(attachments: list[dict], *, files: bool, max_file_bytes: int) -> tuple[list[str], list[OutgoingFile]]:
    """(text blocks, files to send) for the attachments of an answer, according to what the channel supports."""
    texts: list[str] = []
    outgoing: list[OutgoingFile] = []
    for attachment in attachments or []:
        if not isinstance(attachment, dict):
            continue
        path = attachment.get("path")
        if path:
            file = Path(str(path))
            name = str(attachment.get("name") or file.name)
            try:
                size = file.stat().st_size
            except OSError:
                continue
            mime = attachment.get("mime") or mimetypes.guess_type(name)[0] or "application/octet-stream"
            if files and size <= max_file_bytes:
                outgoing.append(OutgoingFile(file, name, str(mime), size))
            else:
                texts.append(msg("{name} (open CarlEgid to see it)", name=name))
            continue
        text = card_text(attachment)
        if text:
            texts.append(text)
    return texts, outgoing
