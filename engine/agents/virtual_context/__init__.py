"""
Virtual context: long sessions behave as if the context window were much larger (a RAG over the session itself).

What leaves the window is not lost, it is ARCHIVED (archive.py, per chat, in the engine database):
  - tool outputs masked by the block policy of the context builder, older copies of a file read again later
    (file working set: the window keeps only the latest copy of each file),
  - messages dropped by a block trim, step notes and turn notes dropped at a compaction.
In the window each one leaves a HANDLE: the placeholder of a masked output names the archive number
("... recall_context(17) shows it again"), and every trimmed block leaves one line in a short SESSION INDEX
rendered before the first kept message (refreshed only when the cut moves, so the prefix stays stable).

Getting things back:
  - the recall_context tool (engine/tools/personal/recall.py): exact text of an item, or the best chunks for a query;
    its result is a tool result, appended like any other (cache-friendly);
  - automatic recall (AgentLoop, at step boundaries): references in the latest content (file paths, symbols,
    error signatures, test ids) that the window no longer shows are searched in the archive (BM25 + embeddings when
    available), and the best chunks are APPENDED as a step note within a small budget (never inserted in the middle,
    never the same chunk twice within a few steps).

Embeddings are computed in the background, in batches, only when the embedding model can run without evicting the
loaded model (engine/llm/residency/residency.py); BM25 alone works meanwhile.

The context builder knows nothing about databases: it receives a SessionView (WindowArchive protocol of
engine/llm/context/context_builder/) built by the persistent transcript for each build.
"""

from __future__ import annotations

from engine.agents.virtual_context.common import (  # noqa: F401 - re-exported: the names stay importable here
    EMBED_TIMEOUT_S,
    FALLBACK_MAX_WORDS,
    FILE_READ_TOOLS,
    INDEX_HEADER,
    MAX_EMBED_BATCHES_PER_RUN,
    MAX_MATCHED_WORDS,
    MAX_TRACKED_CHATS,
    MIN_MATCHED_WORDS,
    PLACEHOLDER_CACHE,
    PREVIEW_CHARS,
    QUERY_EMBED_TIMEOUT_S,
    RARE_WORD_SHARE,
    RECALL_NOTE_END,
    RECALL_NOTE_PREFIX,
    RECALL_TOOL,
    RECALL_TOOL_MAX_SHARE,
    VirtualContextConfig,
    _DEFAULT_CONFIG,
    _fmt_tokens,
    _never_raises,
    _position,
    config_of,
    describe_item,
    excerpt,
    format_hits,
    format_recall_note,
    logger,
)
from engine.agents.virtual_context.context import SessionView, VirtualContext, of, prepare  # noqa: F401
