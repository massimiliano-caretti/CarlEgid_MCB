"""
Response contracts of record mode (engine/api/routes/devices/record.py; the transcript download is a file) and of the
model menu's own routes (engine/api/routes/system/models.py: measured cards, the manual context window, a model's
chat options).
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class RecordedChunk(Contract):
    index: int
    text: str
    status: str                  # pending | done | error


class Recording(Contract):
    """A recording as the interface sees it (engine/assistant/speech/recording.py public: no user id, no file names)."""

    id: str
    conversation_id: str
    created_at: str
    state: str                   # recording | stopping | notes | done | error
    chunk_s: Number              # seconds of audio per chunk
    chunks: list[RecordedChunk]


class RecordTimeline(Contract):
    """GET /api/record/{id}/timeline (engine/assistant/speech/record_timeline.py): per chunk {index, status, audio,
    segments: [{start, end, text, words: [[start, end, word]]}]}, times from the chunk's own start."""

    chunk_s: Number
    chunks: list[dict[str, Any]]


class RecordingStarted(Recording):
    max_minutes: Number


class ChunkReceived(Contract):
    index: int
    chunks: int                  # chunks of the recording so far


class ActionScheduled(Contract):
    action: dict[str, Any]       # the action item with done (reminder | event) and ref (the id created)


class ModelCard(Contract):
    """What CarlEgid measured about a model on this machine (engine/llm/catalogue/model_card.py build_card); each
    section (tool_calls, edits, speeds, context, coding_bench, eval, tasks, tool_reliability) is null without data."""

    model: str
    machine: str
    profile: dict[str, Any]      # the judgement of its tool calls


class ContextChoices(Contract):
    """GET /api/models/context: the menu's choices, the choice of each model and this session's decisions."""

    choices: list[Any]
    overrides: dict[str, Any]
    decisions: dict[str, Any]
    yarn: Any


class ContextChoiceSet(Contract):
    model: str                   # a model, or "*" for every model without its own choice
    context: str | int           # auto, or the choice (8k ... or the model's maximum)
    changed: bool
    fit: dict[str, Any] | None   # whether the choice fits in VRAM (null for auto)
    warnings: list[str]


# The chat options of a model (UNS-13; models.py "Chat options of a model")

class ModelChatOptions(Contract):
    model: str
    source: str                          # ollama | llamacpp | remote | steered
    quantization: str | None
    fine_tuned: str | None               # "adapter" / an adapter's key = a fine-tuned model; None = not
    overrides: dict[str, Any]            # {system_prompt | chat_template: {active, text, versions: [...]}}
    default_template: str                # the model's own chat template ("" when it has none to show)
    template_applies: str                # llamacpp (next start) | renderer (Ollama renders in code) | ollama | none
    family_sampling: dict[str, Any]      # engine/llm/catalogue/family_chat_sampling.py panel_view
    template_copy: dict[str, Any] = {}   # an Ollama model's template copies: {active: name | None, old: [names]}


class OverrideSaved(Contract):
    model: str
    kind: str
    active: int | None                   # the active version (None = the default)
    template_copy: dict[str, Any] | None = None   # an Ollama model's chat template: {copy, replaced, created, error}


class TemplateCopyRemoved(Contract):
    model: str
    name: str                            # the old template copy deleted from Ollama (never the model itself)


class OverrideVersion(Contract):
    version: int
    text: str
