"""Response contracts of the import from Claude Code / Cursor (engine/api/routes/integrations/external_import.py)."""

from __future__ import annotations

from engine.api.contracts import Contract


class ImportItem(Contract):
    label: str
    detail: str
    state: str                   # new (would be written) | present (already there) | shown (read only)
    enable: bool = False         # mcp: an imported connector still disabled (POST .../mcp/{label}/enable)


class ImportGroup(Contract):
    id: str                      # permissions | mcp | instructions | hooks | listed
    action: str                  # apply (the owner may confirm it) | shown
    target: str                  # where a confirmed group is written ("" for a shown group)
    items: list[ImportItem]
    new: int
    digest: str                  # what the confirmation must send back ("" for a shown group)


class ImportPreview(Contract):
    groups: list[ImportGroup]
    problems: list[str]          # malformed files or entries, left out
    not_done: list[str]          # what is not imported at all (the chat history has its own preview: /history)


class ImportApplied(Contract):
    group: str
    written: list[str]
    preview: ImportPreview


class ImportedConnectorEnabled(Contract):
    name: str
    enabled: bool


class HistorySession(Contract):
    id: str                      # "<source>:<original session id>": what the confirmation sends back
    source: str                  # claude_code | cursor
    project: str                 # the session's folder (Claude Code) or workspace (Cursor)
    title: str
    started: str                 # ISO-8601 UTC ("" when the source has no date)
    updated: str
    messages: int
    digest: str                  # what the confirmation must send back with the id
    conversation_id: str         # the chat it was imported as ("" = not imported yet)


class HistoryPreview(Contract):
    sessions: list[HistorySession]
    problems: list[str]
    total: int                   # sessions found (the list stops at the newest 500)


class HistoryImportedSession(Contract):
    id: str
    conversation_id: str
    title: str


class HistoryImported(Contract):
    imported: list[HistoryImportedSession]
    skipped: list[str]           # chosen sessions not imported, with the reason
    history: HistoryPreview
