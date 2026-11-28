"""
Temporary chats (the owner, 2026-11-24): while one is on NOTHING is kept anywhere, and neither CarlEgid nor the person
keeps any memory of it. Everything it makes (files, documents, images, runs, restore points, temporary files) lives in
<data>/TEMPORARY_CHAT/<chat id>/; when the chat ends (deleted, left, or abandoned for `server.temporary_chat_hours`)
that folder and the chat's rows are removed. TEMPORARY_CHAT holds nothing else and can be emptied by hand.
What it covers and what cannot be isolated: docs/TEMPORARY_CHAT.md.

    layout.py      the folders of one temporary chat
    registry.py    which chat ids are temporary; chat_folder(), the one resolver of a chat's own folders;
                   cache_folder() for the caches routes fill for a chat's files
    manifest.py    the paths it made outside its folder (ComfyUI's included), removed at its end (wipe.py)
    scope.py       turn(): a temporary chat's turn (the ContextVar: engine/core/temporary_scope.py; its log lines:
                   engine/core/temporary_log_filter.py)
    write_guard.py tempfile redirected and writes outside the chat's folder refused while a temporary turn runs
    process_hooks.py programs get the chat's tmp/ and cache folders; threads and thread pools inherit the turn
    sql_guard.py   SQLite writes outside the chat's own tables refused
    removal.py     its folder and rows at its end (engine/api/chat_deletion.remove_temporary / sweep_temporary)
"""

from engine.storage.temporary_chat.layout import FOLDER_NAME, Layout, container, of
from engine.storage.temporary_chat.registry import cache_folder, chat_folder, configure, forget, is_temporary, \
    layout_of, mark, refuse_switch
from engine.storage.temporary_chat.scope import active, current, keeps_nothing, subprocess_env, turn

__all__ = ["FOLDER_NAME", "Layout", "active", "cache_folder", "chat_folder", "configure", "container", "current", "forget",
           "is_temporary", "keeps_nothing", "layout_of", "mark", "of", "refuse_switch", "subprocess_env", "turn"]
