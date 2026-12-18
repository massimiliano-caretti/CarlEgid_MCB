"""Long-term memory's text helpers: names, types, review dates, the Markdown mirror's files."""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from engine.memory.user_instructions import INSTRUCTIONS_FILE_NAME, LEGACY_INSTRUCTIONS_FILE_NAME


logger = logging.getLogger("engine.memory.long_term_memory")

MEMORY_TYPES = ("user", "feedback", "project", "reference")
MEMORY_SCOPES = ("user", "project", "chat")
# Default review delays (days): facts and preferences/feedback; identity facts are never reviewed
DEFAULT_REVIEW_DAYS_FACT, DEFAULT_REVIEW_DAYS_FEEDBACK = 180, 365
# A "user" memory that states a preference (reviewed like feedback); other "user" memories are identity facts
PREFERENCE_PATTERN = re.compile(
    r"\b(prefer\w*|like[sd]?|love[sd]?|dislike[sd]?|hate[sd]?|favou?rite|wants?|preferisc\w*|piac\w*|odia\w*|"
    r"preferid\w*|gusta\w*|bevorz\w*|mag|lieblings\w*|aime\w*|préfèr\w*)\b", re.IGNORECASE)
WHY_PATTERN = re.compile(r"\*{0,2}Why:\*{0,2}\s*(.+)", re.IGNORECASE)
# Similarity above which a new memory is considered the same fact
DUPLICATE_SIMILARITY = 0.90
# Maximum entries of the index that is always in the context
INDEX_MAX_ENTRIES = 60
FEEDBACK_INDEX_MAX = 40          # the user's rules always in the index (the newest, when there are more)
# Folder of the per-user mirrors inside the mirror directory ("utenti" before the conversion to English: renamed once)
USERS_FOLDER = "users"
LEGACY_USERS_FOLDER = "utenti"
# Files of the mirror folder that are not memories and must never be removed as stale copies
RESERVED_MIRROR_FILES = {"MEMORY.md", INSTRUCTIONS_FILE_NAME, LEGACY_INSTRUCTIONS_FILE_NAME}
# List (JSON) of the memory files CarlEgid wrote in a mirror folder: only these are ever removed or rewritten.
# A file the user put in the folder (notes, a copy of their own) is never touched, even with a memory-like name.
MIRROR_MANIFEST_NAME = ".carlegid_mirror.json"
# Seconds the mirror waits after a change before writing (several saves in a row = one write)
MIRROR_DEBOUNCE_S = 0.5
# After a failed embedding call the text search is used for this long, then the embedding model is asked again
# (Ollama still starting, the model being pulled, a restart: semantic search must not stay off until CarlEgid restarts)
EMBEDDING_RETRY_S = 300.0

# Where a memory came from (SR26-31, the `origin` column; rows of before stay "unknown": main migration step 40)
ORIGIN_USER, ORIGIN_MODEL, ORIGIN_DOCUMENT = "user", "model", "document"
ORIGIN_IMPORTED, ORIGIN_UNKNOWN = "imported", "unknown"
ORIGINS = (ORIGIN_USER, ORIGIN_MODEL, ORIGIN_DOCUMENT, ORIGIN_IMPORTED, ORIGIN_UNKNOWN)
# The origin of what a writer (history.ACTOR_*) saves when it names none: the user's own clicks and words are "user"
ACTOR_ORIGINS = {"user": ORIGIN_USER, "proposal": ORIGIN_USER, "rating": ORIGIN_USER, "remember_tool": ORIGIN_MODEL,
                 "photo_tool": ORIGIN_MODEL, "extractor": ORIGIN_MODEL, "correction": ORIGIN_MODEL}
# SR26-32: a memory read in a tool result or a document, not yet confirmed by the user, is recalled with this mark and
# is never a rule (feedback): it is kept as a reference until the user's click (confirm, or his edit of its type)
DOCUMENT_MARK = "from a document, not verified"
DOCUMENT_TYPE = "reference"


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] or "memory"


def fts_query(text: str) -> str:
    """Turns free text into a safe FTS5 query (words joined by OR)."""
    words = [w for w in re.findall(r"\w+", text.lower()) if len(w) > 2]
    return " OR ".join(f'"{w}"' for w in words[:20])


def normalize_type(memory_type: str | None) -> str:
    memory_type = (memory_type or "").strip().lower()
    return memory_type if memory_type in MEMORY_TYPES else "user"


def normalize_scope(scope: str | None) -> str:
    scope = (scope or "").strip().lower()
    return scope if scope in MEMORY_SCOPES else "user"


def why_from_content(content: str) -> str | None:
    """The "Why: ..." line of a feedback / project memory, if any."""
    match = WHY_PATTERN.search(content or "")
    if not match:
        return None
    why = match.group(1).split("**How to apply", 1)[0].split("How to apply:", 1)[0].strip(" *\n")
    return why[:300] or None


def default_review_at(memory_type: str, description: str, content: str, fact_days: float | None,
                      feedback_days: float | None, today: date | None = None) -> str | None:
    """
    Review date of a new memory: feedback rules and preferences after `feedback_days`, project / reference facts
    after `fact_days`, identity facts ("user" memories that are not preferences) never. 0 or None = never.
    """
    memory_type = normalize_type(memory_type)
    if memory_type == "feedback" or (memory_type == "user" and PREFERENCE_PATTERN.search(f"{description} {content}")):
        days = feedback_days
    elif memory_type == "user":
        return None
    else:
        days = fact_days
    if not days or days <= 0:
        return None
    return ((today or date.today()) + timedelta(days=float(days))).isoformat()


def normalize_origin(origin: str | None, actor: str = "") -> str:
    """A known origin as it is; otherwise the origin of the writer (ACTOR_ORIGINS), else "unknown"."""
    origin = (origin or "").strip().lower()
    return origin if origin in ORIGINS else ACTOR_ORIGINS.get(actor, ORIGIN_UNKNOWN)


def unverified_document(memory: Any) -> bool:
    """Read in a document and not confirmed by the user (SR26-32): marked when recalled, never promoted to a rule."""
    keys = memory.keys() if hasattr(memory, "keys") else ()
    confirmed = memory["confirmed"] if "confirmed" in keys else 1
    return "origin" in keys and memory["origin"] == ORIGIN_DOCUMENT and confirmed in (0, False)


def gated_change(current: Callable[[], dict[str, Any] | None], actor: str, confirmed: bool | None,
                 memory_type: str | None) -> tuple[bool | None, str | None]:
    """
    (confirmed, type) of a change of the memory `current()` returns (SR26-32): an unverified document memory is
    confirmed, or made a rule (feedback), only by the user (a writer of origin "user"); any other writer leaves it
    unconfirmed and a reference. The memory is read only when the change would confirm it or make it a rule.
    """
    rule = memory_type is not None and normalize_type(memory_type) == "feedback"
    if not (confirmed or rule) or ACTOR_ORIGINS.get(actor) == ORIGIN_USER:
        return confirmed, memory_type
    memory = current()
    if memory is None or not unverified_document(memory):
        return confirmed, memory_type
    return (None if confirmed else confirmed), (DOCUMENT_TYPE if rule else memory_type)


def index_line(row: Any, label: str = "") -> str:
    """One line of the memory index; an unverified document memory carries DOCUMENT_MARK (SR26-32)."""
    mark = f" ({DOCUMENT_MARK})" if unverified_document(row) else ""
    return f"- [{row['type']}] {row['name']} - {row['description']}{mark}" + (f" [{label}]" if label else "")


def review_overdue(memory: dict[str, Any], today: date | None = None) -> bool:
    review_at = str(memory.get("review_at") or "")[:10]
    return bool(review_at) and review_at <= (today or date.today()).isoformat()


def embedding_text(name: str, description: str, content: str) -> str:
    return f"{name.replace('-', ' ')}. {description}. {content}"


def _mirror_file_text(memory: dict[str, Any]) -> str:
    # The first four keys are the format of older versions; the newer keys (why, scope, review date, confirmed)
    # are added only when they say something
    extra = ""
    if memory.get("why"):
        extra += f"why: {' '.join(str(memory['why']).split())}\n"
    if (memory.get("scope") or "user") != "user":
        extra += f"scope: {memory['scope']}\n"
    if memory.get("review_at"):
        extra += f"review_at: {memory['review_at']}\n"
    if memory.get("confirmed", 1) in (0, False):
        extra += "confirmed: false\n"
    return (f"---\nname: {memory['name']}\ndescription: {memory['description']}\ntype: {memory['type']}\n"
            f"updated_at: {memory['updated_at']}\n{extra}---\n\n{memory['content']}\n")


def _read_mirror_manifest(folder: Path) -> set[str]:
    """Names of the memory files CarlEgid wrote in the folder (empty when the list is missing or unreadable)."""
    try:
        names = json.loads((folder / MIRROR_MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(name) for name in names} if isinstance(names, list) else set()


def _write_mirror_manifest(folder: Path, names: set[str]) -> None:
    path = folder / MIRROR_MANIFEST_NAME
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(sorted(names)), encoding="utf-8")
    temporary.replace(path)


def _written_by_carlegid(path: Path, owned: set[str]) -> bool:
    """
    True when the memory copy was written by CarlEgid: listed in the folder's manifest, or (copies written by
    older versions, before the manifest existed) starting with the exact header CarlEgid writes for that name.
    """
    if path.name in owned:
        return True
    try:
        with path.open(encoding="utf-8") as handle:
            head = handle.read(512)
    except (OSError, UnicodeDecodeError):
        return False
    return (head.startswith(f"---\nname: {path.stem}\ndescription: ")
            and "\ntype: " in head and "\nupdated_at: " in head)


def _mirror_index_text(memories: list[dict[str, Any]]) -> str:
    index = "\n".join(f"- [{m['name']}]({m['name']}.md) — [{m['type']}] {m['description']}" for m in memories)
    return f"# Long-term memory\n\n{index}\n"


def _row_to_dict(row, score: float | None = None) -> dict[str, Any]:
    data = {key: row[key] for key in (
        "id", "name", "type", "description", "content", "source_conversation_id", "user_id",
        "created_at", "updated_at", "last_used_at", "use_count",
    )}
    keys = set(row.keys()) if hasattr(row, "keys") else set()
    data["why"] = row["why"] if "why" in keys else None
    data["scope"] = (row["scope"] if "scope" in keys else None) or "user"
    data["review_at"] = row["review_at"] if "review_at" in keys else None
    confirmed = row["confirmed"] if "confirmed" in keys else None
    data["confirmed"] = 1 if confirmed is None else int(confirmed)
    data["origin"] = (row["origin"] if "origin" in keys else None) or ORIGIN_UNKNOWN
    if score is not None:
        data["score"] = round(score, 3)
    return data
