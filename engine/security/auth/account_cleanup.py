"""
Complete deletion of an account: chats with their files and work folders, memories,
skills, tasks, calendar, contacts, projects, indexed documents, voices and artifacts.
The action log stays (the owner needs it for security).
"""

from __future__ import annotations

import shutil
from contextlib import nullcontext
from typing import TYPE_CHECKING

from engine.agents.prompts import prompt_state
from engine.core.ids import safe_child
from engine.core.service_views import AccountData
from engine.storage import media_home, space_routing
from engine.storage.chat_spaces import chat_space

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

# Tables with personal data keyed by user_id (deleted directly)
PERSONAL_TABLES = ("memories", "memory_versions", "skills", "scheduled_tasks", "notifications", "calendar_events",
                   "contacts", "projects", "batch_jobs", "push_subscriptions", "browser_tokens", "code_lessons", "turn_stats",
                   "project_hook_approvals", "api_keys")
# The person tables of PERSONAL_TABLES: in every chat space's file (storage.chat_spaces)
SPACE_TABLES = ("memories", "memory_versions")
# Document collections (created by engine/knowledge/knowledge_index.py: absent when the knowledge index is off)
COLLECTION_TABLES = ("knowledge_collections", "knowledge_collection_sources", "knowledge_collection_members")


async def delete_account_and_data(services: AccountData, runner: "ChatRunner", user_id: str) -> None:
    paths = services.settings.paths
    database = services.database
    spaces = database.spaces() if space_routing.routed(database) else [None]   # every chat space (storage.chat_spaces)
    for space in spaces:
        with chat_space(space) if space else nullcontext():
            for row in services.database.query("SELECT id FROM conversations WHERE user_id = ?", (user_id,)):
                conversation_id = row["id"]
                await runner.stop_and_wait(conversation_id)
                await services.kernels.reset(conversation_id)
                from engine.domains.computing.julia.session import manager as julia_sessions
                await julia_sessions().reset(conversation_id)
                services.files.delete_conversation_files(conversation_id)
                services.conversations.delete_conversation(conversation_id)
                shutil.rmtree(safe_child(paths.workspace_dir, conversation_id), ignore_errors=True)
                media_home.remove_chat(conversation_id, paths.data_dir)   # its folders in the media folder of its home
                prompt_state.forget(paths.data_dir, conversation_id)
                if services.checkpoints:
                    services.checkpoints.delete_conversation(conversation_id)
    for source in services.knowledge.list_sources(user_id) if services.knowledge is not None else []:
        services.knowledge.remove_source(source["id"], user_id)
    for space in spaces[1:]:                      # the other chat spaces: their chats and memories of the user
        with chat_space(space), services.database.transaction() as conn:
            conn.execute("UPDATE conversations SET project_id = NULL WHERE project_id IN "
                         "(SELECT id FROM projects WHERE user_id = ?)", (user_id,))
            for table in SPACE_TABLES:
                conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
    with services.database.transaction() as conn:
        # Chats of other members in the user's projects go back to their normal history (as ProjectStore.delete does)
        conn.execute("UPDATE conversations SET project_id = NULL WHERE project_id IN "
                     "(SELECT id FROM projects WHERE user_id = ?)", (user_id,))
        for table in PERSONAL_TABLES:
            conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
        from engine.storage.person_split import table_names
        existing = table_names(conn)                  # the framework's file and the person's
        if "turn_kind_examples" in existing:          # thumbs on the turn kind (engine/coding/turn/turn_kind_votes.py)
            conn.execute("DELETE FROM turn_kind_examples WHERE user_id = ?", (user_id,))
        if "turn_kind_not_code_words" in existing:    # its "not a code word" marks
            conn.execute("DELETE FROM turn_kind_not_code_words WHERE user_id = ?", (user_id,))
        if "agent_gate_marks" in existing:            # what the Agent Gate learnt from the user (gate_learning.py)
            conn.execute("DELETE FROM agent_gate_marks WHERE user_id = ?", (user_id,))
        if "permission_grants" in existing:           # impact grants (engine/security/permissions/grants.py, created lazily)
            conn.execute("DELETE FROM permission_grants WHERE user_id = ?", (user_id,))
        if "user_group_members" in existing:          # FEAT-19: out of every group
            conn.execute("DELETE FROM user_group_members WHERE user_id = ?", (user_id,))
        if "team_channel_members" in existing:        # FEAT-18: out of every team channel
            conn.execute("DELETE FROM team_channel_members WHERE user_id = ?", (user_id,))
        if "oidc_identities" in existing:             # FEAT-20: its identity provider links
            conn.execute("DELETE FROM oidc_identities WHERE user_id = ?", (user_id,))
        if set(COLLECTION_TABLES) <= existing:
            # The user's collections with their folders and members, and the user's memberships of the others' ones
            owned = "SELECT id FROM knowledge_collections WHERE user_id = ?"
            conn.execute(f"DELETE FROM knowledge_collection_sources WHERE collection_id IN ({owned})", (user_id,))
            conn.execute(f"DELETE FROM knowledge_collection_members WHERE collection_id IN ({owned}) OR user_id = ?",
                         (user_id, user_id))
            conn.execute("DELETE FROM knowledge_collections WHERE user_id = ?", (user_id,))
    for folder in ("users", "utenti"):         # "utenti": legacy folder name, in case it was not renamed yet
        shutil.rmtree(safe_child(paths.memory_dir / folder, user_id), ignore_errors=True)
    shutil.rmtree(safe_child(paths.data_dir / "voices", user_id), ignore_errors=True)
    from engine.assistant.speech import voice_store
    voice_store.remove_user(paths.data_dir, user_id)          # his saved voices in every home's media folder
    if getattr(services, "personas", None):
        services.personas.delete_user(user_id)                # voice personalities created by the user
    if getattr(services, "output_styles", None):
        services.output_styles.delete_user(user_id)           # output styles created by the user
    if getattr(services, "saved_prompts", None):
        services.saved_prompts.delete_user(user_id)           # saved prompts of the user
    if services.artifacts is not None:
        services.artifacts.delete_user(user_id)               # the account's artifacts with their files
    from engine.domains.framework.online import store_of
    store_of(services).revoke_user(user_id)                   # the account's OK to online services
    services.users.delete(user_id)
