"""
Long-term memory, modelled on Claude's memory.

A memory = ONE fact, with:
    name         unique kebab-case slug (used in [[name]] links)
    type         user | feedback | project | reference
    description  one line that summarises the memory (used to decide whether it is relevant)
    content      the fact; for feedback/project it follows the scheme
                 "**Why:** ...  **How to apply:** ..."

As in Claude:
  - a compact INDEX (name - description) is always in the context;
  - the relevant memories are loaded in full;
  - an existing memory is UPDATED instead of duplicated; wrong ones are deleted.

Every memory also records (P24; older rows: why NULL, scope "user", no review date, confirmed):
    why          why it was saved (the "Why:" of the content, or the reason given by the extractor)
    scope        user | project | chat: where the fact applies
    review_at    ISO date after which the memory should be reviewed (None = never: identity facts)
    confirmed    1 = said or confirmed by the user; 0 = inferred by the extractor, waiting for confirmation in the
                 memory panel (still used in the prompts, labelled as unconfirmed)

Improvements:
  - hybrid search: semantic (Ollama embeddings + cosine) with an FTS5 text fallback;
  - automatic deduplication by semantic similarity and by name;
  - usage statistics (last use, count); the index has a STABLE order (creation), so recalling
    memories never changes the system prompt (the model's prompt cache stays valid);
  - readable copy of every memory in data/memory/<name>.md + MEMORY.md (index);
    the copies of registered users are in data/memory/users/<user id>/.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: helpers, memory. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import asyncio
import json
import logging
import math
import re
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.llm.backends import embedding_prompts
from engine.llm.backends.ollama_client import OllamaClient
from engine.memory.user_instructions import INSTRUCTIONS_FILE_NAME, LEGACY_INSTRUCTIONS_FILE_NAME
from engine.memory.vector_cache import EmbeddingMatrixCache
from engine.storage.database import Database

from engine.memory.long_term_memory.helpers import (
    DEFAULT_REVIEW_DAYS_FACT,
    DEFAULT_REVIEW_DAYS_FEEDBACK,
    DUPLICATE_SIMILARITY,
    EMBEDDING_RETRY_S,
    FEEDBACK_INDEX_MAX,
    INDEX_MAX_ENTRIES,
    LEGACY_USERS_FOLDER,
    MEMORY_SCOPES,
    MEMORY_TYPES,
    MIRROR_DEBOUNCE_S,
    MIRROR_MANIFEST_NAME,
    PREFERENCE_PATTERN,
    RESERVED_MIRROR_FILES,
    USERS_FOLDER,
    WHY_PATTERN,
    _mirror_file_text,
    _mirror_index_text,
    _read_mirror_manifest,
    _row_to_dict,
    _write_mirror_manifest,
    _written_by_carlegid,
    cosine_similarity,
    default_review_at,
    embedding_text,
    fts_query,
    logger,
    normalize_scope,
    normalize_type,
    review_overdue,
    slugify,
    why_from_content,
)
from engine.memory.long_term_memory.memory import (
    LongTermMemory,
)
