/**
 * The "/" menu entries of the chat's skills and file commands (GET /api/conversations/{id}/commands,
 * engine/agents/custom/slash_invocation.py): the SKILL.md folders and the .claude/commands, .carlegid/commands files
 * of the open project and of the owner. Choosing one writes "/name " in the box; Enter sends "/name arguments" as a
 * normal message, which the engine resolves (the same text works when typed, and in VS Code).
 *
 * The list is fetched when the chat changes and kept in appState "chatCommands"; slash_commands.js appends the
 * entries after the built-in commands and the saved prompts, whose names always win.
 */

import { mark } from "../i18n/index.js";
import { appState } from "../state/app_state.js";

let watched = null;                 // the client whose chat changes are followed (one per page)
let fetchedFor = null;              // the chat whose list is in appState
let fetchedFolder = "";             // its code folder then (opening another project changes the list)

/** Fetches the list of a chat into appState (an empty list on any error: a network user, no chat). */
export function refreshChatCommands(client, conversationId) {
  fetchedFor = conversationId || null;
  fetchedFolder = appState.get("currentConversation")?.code_folder || "";
  if (!client || !conversationId || typeof client.chatCommands !== "function") {
    appState.set({ chatCommands: [] });
    return Promise.resolve([]);
  }
  return client.chatCommands(conversationId).then((reply) => {
    if (fetchedFor !== conversationId) return [];             // another chat was opened meanwhile
    const items = Array.isArray(reply?.commands) ? reply.commands : [];
    appState.set({ chatCommands: items });
    return items;
  }, () => {
    if (fetchedFor === conversationId) appState.set({ chatCommands: [] });
    return [];
  });
}

/** Follows the chat changes of the page once (idempotent: slashCommands() is built at every opening of the menu). */
export function watchChatCommands(client) {
  if (!client || watched === client) return;
  watched = client;
  appState.on("currentConversationId", (id) => { if (id !== fetchedFor) refreshChatCommands(client, id); });
  appState.on("currentConversation", (conversation) => {
    if (conversation?.id === fetchedFor && (conversation?.code_folder || "") !== fetchedFolder) {
      refreshChatCommands(client, conversation.id);
    }
  });
  refreshChatCommands(client, appState.get("currentConversationId"));
}

/** The menu descriptors of the listed items whose name is free; send(text) sends the message "/name arguments". */
export function fileCommandEntries(items, reservedIds, send) {
  const reserved = new Set(reservedIds);
  return (items || []).filter((item) => item && item.name && !reserved.has(item.name)).map((item) => ({
    id: item.name,
    label: item.name,
    description: item.description || (item.kind === "skill" ? mark("Skill of the project") : mark("Command of the project")),
    argument: item.argument_hint || mark("Arguments (optional)"),
    available: () => !appState.get("busy"),
    run: (argument) => send(`/${item.name} ${argument || ""}`.trim()),
  }));
}
