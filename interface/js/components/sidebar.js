/**
 * Sidebar: chat history grouped by date, search,
 * menu of each chat (rename, pin, archive, delete), archived chats.
 * The pinned chats can be put in any order (drag, Alt+↑ / Alt+↓, "Move up / down"): sidebar_order.js, loaded at the
 * first press on a chat that can be dragged, or the first move (UNS-19).
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { groupConversations } from "../utils/dates.js";
import { clear, el, icon } from "../utils/dom.js";
import { menuKeys } from "../utils/menu_keys.js";
import { ICONS } from "../utils/icons.js";
import { openExportDialog } from "./chat_export_dialog.js";
import { askDeletionChoices, deletionQuery, keptNotes, partsToAsk } from "./delete_chat_dialog.js";
import { confirmDialog } from "./dialog.js";
import { phoneMenuAction } from "./phone_handoff.js";
import { showToast } from "./toast.js";

const SEARCH_DEBOUNCE_MS = 250;
// Titles of a chat that has not been named yet: the default one and the legacy Italian one of existing databases
const DEFAULT_TITLES = ["New chat", "Nuova chat"];

/** True for a chat that has not been named yet (its title is the default one). */
export function isDefaultTitle(title) {
  return DEFAULT_TITLES.includes(title);
}

/** Title to show for a chat: one that is still untitled is shown in the language of the interface. */
export function displayTitle(title) {
  return isDefaultTitle(title) ? t("New chat") : title;
}

export class Sidebar {
  /**
   * @param {EngineClient} client
   * @param {{ onSelect: Function, onNewChat: Function, onDeleted: Function }} handlers
   */
  constructor(client, handlers) {
    this.client = client;
    this.handlers = handlers;
    this.list = document.getElementById("conversation-list");
    this.searchInput = document.getElementById("chat-search");
    this.searchTimer = null;
    this.reorder = null;          // sidebar_order.js once loaded: { move, onKey }
    this.bindStaticControls();
    this.bindReorder();
    appState.on("conversations", () => this.render());
    appState.on("currentConversationId", () => this.render());
  }

  /** On narrow screens the sidebar closes after the choice (otherwise it covers the chat). */
  collapseOnMobile() {
    if (window.matchMedia("(max-width: 860px)").matches) document.getElementById("app").classList.add("sidebar-collapsed");
  }

  bindStaticControls() {
    const app = document.getElementById("app");
    this.collapseOnMobile();
    document.getElementById("new-chat").addEventListener("click", () => { this.handlers.onNewChat(); this.collapseOnMobile(); });
    // Chat archive (index + search, Ctrl/Cmd+K) and the "New chat" menu (a chat with a name)
    const archiveButton = document.getElementById("open-archive");
    archiveButton?.addEventListener("click", () => this.handlers.onOpenArchive?.());
    if (archiveButton && this.handlers.archiveShortcut) {
      archiveButton.title = t("Chat archive ({shortcut})", { shortcut: this.handlers.archiveShortcut() });
    }
    const menuButton = document.getElementById("new-chat-menu");
    menuButton?.addEventListener("click", (event) => { event.stopPropagation(); this.openNewChatMenu(menuButton); });
    // Artifacts ("Artefatti", docs/ARTIFACTS.md §7): the entry, its pinned ones and #/artifacts, loaded on demand
    import("./artifacts_sidebar.js").then((m) => m.startArtifactsSidebar(this.client, { collapseOnMobile: () => this.collapseOnMobile() }))
      .catch(() => { /* the section is additive: the sidebar works without it */ });
    // The shell around the chat (app_shell.js): the sidebar's toggle and rail, Projects / More, the home layout, the
    // top bar's title and chat menu; loaded on demand like the artifacts entry (main.js is at its size limit)
    import("./app_shell.js").then((m) => m.startAppShell(this))
      .catch(() => app.classList.remove("sidebar-collapsed"));
    document.getElementById("show-archived").addEventListener("click", () => {
      appState.set({ showArchived: !appState.get("showArchived") });
      this.reload();
    });
    this.searchInput.addEventListener("input", () => {
      clearTimeout(this.searchTimer);
      this.searchTimer = setTimeout(() => {
        appState.set({ search: this.searchInput.value.trim() });
        this.reload();
      }, SEARCH_DEBOUNCE_MS);
    });
  }

  /** Loads sidebar_order.js at the first press on a chat that can be dragged, or the first move (nothing before). */
  loadReorder() {
    this.reorderLoad ||= import("./sidebar_order.js").then((m) => m.enableReorder(this));
    return this.reorderLoad;
  }

  bindReorder() {
    // A press may start a drag: the module is fetched then, so that the drop finds it (a drag is quicker than a fetch)
    this.list.addEventListener("pointerdown", (event) => {
      if (event.target?.closest?.(".conversation-item[draggable='true']")) this.loadReorder();
    });
    this.list.addEventListener("dragstart", (event) => {         // a drag that began before the module arrived
      if (this.reorder) return;
      this.pendingDrag = event.target?.closest?.(".conversation-item")?.dataset.id || null;
      event.dataTransfer?.setData("text/plain", "");
      this.loadReorder();
    });
    this.list.addEventListener("keydown", (event) => {
      if (this.reorder || !event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
      event.preventDefault();
      this.loadReorder().then((reorder) => reorder.onKey(event));
    });
  }

  async reload() {
    const seq = this.reloadSeq = (this.reloadSeq || 0) + 1;
    try {
      const conversations = await this.client.conversations({
        archived: appState.get("showArchived"),
        search: appState.get("search"),
        projectId: appState.get("currentProjectId"),
      });
      if (seq !== this.reloadSeq) return;        // a newer reload (other search, project, archive view) is on its way
      appState.set({ conversations });
    } catch (error) {
      showToast(t("History not available: {error}", { error: error.message }), { error: true });
    }
  }

  render() {
    clear(this.list);
    if (appState.get("showArchived")) {
      this.list.append(el("div.archived-banner", {}, [
        el("span", { text: t("Archived chats") }),
        el("button.button.small", { text: t("Back to the history"), onclick: () => { appState.set({ showArchived: false }); this.reload(); } }),
      ]));
    }
    const conversations = appState.get("conversations");
    if (!conversations.length) {
      this.list.append(el("p.muted", { text: appState.get("search") ? t("No chat found.") : t("No chats."), style: "padding:10px" }));
      return;
    }
    // A chat of one's own can be dragged among the pinned ones (sidebar_order.js) while the whole history is shown
    this.canDrag = !appState.get("showArchived") && !appState.get("search");
    for (const group of groupConversations(conversations)) {
      this.list.append(el("div.conversation-group-title", { text: group.label }));
      group.items.forEach((conversation) => this.list.append(this.renderItem(conversation)));
    }
  }

  renderItem(conversation) {
    const active = conversation.id === appState.get("currentConversationId");
    const title = displayTitle(conversation.title);
    // the open chat is "current" for a screen reader too, and the dots say in words what they mean (UI audit 27/11)
    const dot = (cls, text) => el(`span.${cls}`, { title: text }, [el("span.visually-hidden", { text: `${text}: ` })]);
    const titleButton = el("button.conversation-title", {
      title, "aria-current": active ? "page" : null,
      onclick: () => { this.handlers.onSelect(conversation.id); this.collapseOnMobile(); },
    }, [conversation.working ? dot("working-dot", t("CarlEgid is working on this chat")) : null,
      // Crash-safe resume: the work in this chat was cut by a shutdown, it can be continued
      conversation.interrupted ? dot("interrupted-dot", t("Interrupted: open the chat to continue")) : null, title,
      conversation.owner_name ? el("span.muted.chat-owner", { text: ` · ${conversation.owner_name}` }) : null]);
    const menuButton = el("button.icon-button.item-menu-button", { title: t("Options"), "aria-label": t("Options of the chat {title}", { title }),
      "aria-haspopup": "menu", "aria-expanded": "false" }, [icon(ICONS.dots)]);
    // A chat of another member of a shared project can only be opened (no rename, delete...)
    const item = el(`div.conversation-item${active ? ".active" : ""}`, {}, [titleButton, conversation.read_only ? null : menuButton]);
    item.dataset.id = conversation.id;
    if (conversation.pinned) item.dataset.pinned = "1";
    if (this.canDrag && !conversation.read_only) item.setAttribute("draggable", "true");
    menuButton.addEventListener("click", (event) => {
      event.stopPropagation();
      this.openItemMenu(conversation, menuButton, item);
    });
    return item;
  }

  openNewChatMenu(anchor) {
    document.querySelectorAll(".context-menu").forEach((menu) => menu.remove());
    const action = (label, iconName, handler) =>
      el("button", { role: "menuitem", onclick: () => { menu.remove(); handler(); this.collapseOnMobile(); } }, [icon(ICONS[iconName]), label]);
    const menu = el("div.context-menu", { role: "menu" }, [
      action(t("New chat"), "plus", () => this.handlers.onNewChat()),
      this.handlers.onNewNamedChat ? action(t("New chat with a name..."), "rename", () => this.handlers.onNewNamedChat()) : null,
      this.handlers.onTemporaryChat ? action(appState.get("temporaryChat") ? t("Leave the temporary chat")
        : t("New temporary chat (not saved, no memories)"), "shield", () => this.handlers.onTemporaryChat()) : null,
      this.handlers.onOpenArchive ? action(t("Chat archive"), "archive", () => this.handlers.onOpenArchive()) : null,
    ]);
    const rect = anchor.getBoundingClientRect();
    menu.style.top = `${rect.bottom + 4}px`;
    menu.style.left = `${Math.max(8, rect.right - 220)}px`;
    document.body.append(menu);
    menu.querySelector("button")?.focus();
    menu.addEventListener("keydown", (event) => { if (event.key === "Escape") { menu.remove(); anchor.focus(); } });
    menuKeys(menu, { anchor, close: () => menu.remove() });
    setTimeout(() => document.addEventListener("click", () => menu.remove(), { once: true }));
  }

  /** The menu of a chat; `onRename` replaces the rename in place (the top bar renames its own title). */
  openItemMenu(conversation, anchor, item, { onRename = null } = {}) {
    document.querySelectorAll(".context-menu").forEach((menu) => menu.remove());
    const action = (label, iconName, handler, danger = false) =>
      el(`button${danger ? ".danger" : ""}`, { role: "menuitem", onclick: () => { menu.remove(); handler(); } }, [icon(ICONS[iconName]), label]);
    const menu = el("div.context-menu", { role: "menu", "aria-label": t("Options") }, [
      action(t("Rename"), "rename", () => (onRename ? onRename() : this.startRename(conversation, item))),
      action(conversation.pinned ? t("Unpin") : t("Pin to the top"), "pin", () => this.update(conversation.id, { pinned: !conversation.pinned })),
      ...this.moveActions(conversation, action),
      action(conversation.archived ? t("Restore") : t("Archive"), "archive", () => this.update(conversation.id, { archived: !conversation.archived })),
      this.handlers.onOpenInNewTab ? action(t("Open in a new tab"), "export", () => this.handlers.onOpenInNewTab(conversation)) : null,
      action(t("Share with a link..."), "export", () => this.handlers.onShare(conversation)),
      this.handlers.onAutomate ? action(t("Turn into automation..."), "bolt", () => this.handlers.onAutomate(conversation)) : null,
      action(t("Export as Markdown"), "export", () => window.open(this.client.exportUrl(conversation.id, "md"), "_blank")),
      action(t("Export as JSON"), "export", () => window.open(this.client.exportUrl(conversation.id, "json"), "_blank")),
      action(t("Export..."), "export", () => openExportDialog(this.client, conversation.id)),   // HTML, JSONL, PDF, versions
      this.handlers.onTools ? action(t("Tools of this chat..."), "tool", () => this.handlers.onTools(conversation)) : null,
      this.handlers.onTrace && appState.get("config")?.access?.owner !== false
        ? action(t("Trace of this chat..."), "tool", () => this.handlers.onTrace(conversation)) : null,
      this.handlers.onImportTaskState && appState.get("config")?.access?.owner !== false
        ? action(t("Import a task state..."), "tool", () => this.handlers.onImportTaskState()) : null,
      phoneMenuAction(this.client, conversation, action),      // RG-10: the same chat on the phone (switch on only)
      this.handlers.awayAction ? this.handlers.awayAction(conversation, action) : null,   // SG-9 (away_banner.js)
      action(t("Delete"), "trash", () => this.remove(conversation), true),
    ]);
    const rect = anchor.getBoundingClientRect();
    document.body.append(menu);
    menu.style.top = `${Math.max(8, Math.min(rect.bottom + 4, window.innerHeight - menu.offsetHeight - 8))}px`;
    menu.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - menu.offsetWidth - 8))}px`;
    anchor.setAttribute("aria-expanded", "true");
    menu.querySelector("button")?.focus();
    menuKeys(menu, { anchor, close: () => { menu.remove(); anchor.setAttribute("aria-expanded", "false"); } });
    menu.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      menu.remove();
      anchor.setAttribute("aria-expanded", "false");
      anchor.focus();
    });
    setTimeout(() => document.addEventListener("click", () => { menu.remove(); anchor.setAttribute("aria-expanded", "false"); }, { once: true }));
  }

  /** "Move up" / "Move down" of a pinned chat (the touch screens' way to reorder; Alt+↑ / Alt+↓ on a keyboard). */
  moveActions(conversation, action) {
    const pinned = (appState.get("conversations") || []).filter((chat) => chat.pinned);
    if (!conversation.pinned || pinned.length < 2 || appState.get("showArchived") || appState.get("search")) return [];
    const at = pinned.findIndex((chat) => chat.id === conversation.id);
    if (at < 0) return [];
    const move = (delta) => this.loadReorder().then((reorder) => reorder.move(conversation.id, delta));
    const up = action(t("Move up"), "arrowDown", () => move(-1));
    up.querySelector("svg")?.setAttribute("style", "transform: rotate(180deg)");
    return [at > 0 ? up : null, at < pinned.length - 1 ? action(t("Move down"), "arrowDown", () => move(1)) : null];
  }

  startRename(conversation, item) {
    const shownTitle = displayTitle(conversation.title);     // an untitled chat is renamed starting from the translated default
    const input = el("input.rename-input", { value: shownTitle });
    let finished = false;      // Enter + loss of focus must not save twice
    const finish = async (save) => {
      if (finished) return;
      finished = true;
      if (save && input.value.trim() && input.value.trim() !== shownTitle) {
        await this.update(conversation.id, { title: input.value.trim() });
      } else {
        this.render();
      }
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") finish(true);
      if (event.key === "Escape") finish(false);
    });
    input.addEventListener("blur", () => finish(true));
    item.replaceChildren(input);
    input.focus();
    input.select();
  }

  async update(conversationId, fields) {
    try {
      await this.client.updateConversation(conversationId, fields);
      await this.reload();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  async remove(conversation) {
    // A worktree or recordings of the chat: the user says what to do with each (delete_chat_dialog.js); otherwise the
    // plain confirmation. If the check fails the engine still refuses a deletion that would need an answer.
    let attached = null;
    try { attached = await this.client.chatAttachments(conversation.id); } catch (_) { attached = null; }
    let query = "";
    if (partsToAsk(attached).length) {
      const choices = await askDeletionChoices(displayTitle(conversation.title), attached);
      if (!choices) return;
      query = deletionQuery(choices);
    } else {
      const confirmed = await confirmDialog(t("Delete the chat?"),
        t("\"{title}\" and its files will be permanently deleted.", { title: displayTitle(conversation.title) }), t("Delete"), true);
      if (!confirmed) return;
    }
    try {
      const result = await this.client.deleteConversation(conversation.id, query);
      for (const note of keptNotes(result)) showToast(note);
    } catch (error) {
      showToast(t("Deletion failed: {error}", { error: error.message }), { error: true });
      return;
    }
    await this.reload();
    this.handlers.onDeleted(conversation.id);
  }

  /** Updates the title locally ('title' event from the engine) without reloading. */
  updateTitle(conversationId, title) {
    const conversations = appState.get("conversations").map((c) => (c.id === conversationId ? { ...c, title } : c));
    appState.set({ conversations });
  }
}
