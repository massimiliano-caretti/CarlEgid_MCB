/**
 * Chat archive (Ctrl+K / Cmd+K, or the button next to "New chat"): an index of every chat, newest created first,
 * each row "06 Oct 2026 · Chat name", with ONE search box that understands names, topics, words of the messages
 * and dates written as people say them ("yesterday", "last week", "a marzo"...). Filters as chips, a preview of
 * the selected chat (summary, topics, matching passages) and keyboard control:
 *   ↑/↓ choose · Enter open (and close) · Ctrl+Enter open and keep the archive · F2 rename · Esc close.
 * Engine side: GET /api/conversations/archive (engine/memory/chat_archive.py).
 */

import { currentLanguage, currentLocale, getAssistantName, mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { openDialog } from "./dialog.js";
import { displayTitle } from "./sidebar.js";
import { showToast } from "./toast.js";

const SEARCH_DEBOUNCE_MS = 200;
const PAGE_SIZE = 60;
const NARROW_QUERY = "(max-width: 760px)";
const SEARCH_ICON = '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>';
const PERIODS = [
  { id: "", label: mark("Any time") },
  { id: "today", label: mark("Today") },
  { id: "week", label: mark("This week") },
  { id: "month", label: mark("This month") },
  { id: "custom", label: mark("Custom range") },
];
const HAS_FILTERS = [
  { id: "code", label: mark("Code") },
  { id: "files", label: mark("Files") },
  { id: "images", label: mark("Images") },
];
const SORTS = [
  { id: "created", label: mark("Creation date") },
  { id: "activity", label: mark("Last activity") },
  { id: "relevance", label: mark("Relevance") },
];

export const isMac = () => /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "");
export const archiveShortcut = () => (isMac() ? "⌘K" : "Ctrl+K");

function isoDay(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** "06 Oct 2026" in the language of the interface. */
export function indexDate(iso) {
  return new Date(iso).toLocaleDateString(currentLocale(), { day: "2-digit", month: "short", year: "numeric" });
}

/** "3 days ago", "yesterday"... */
function relativeTime(iso) {
  const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
  const format = new Intl.RelativeTimeFormat(currentLocale(), { numeric: "auto" });
  const steps = [[60, "second"], [3600, "minute"], [86400, "hour"], [604800, "day"], [2629800, "week"], [31557600, "month"]];
  let unit = "year";
  let size = 31557600;
  for (let i = 0; i < steps.length; i += 1) {
    if (Math.abs(seconds) < steps[i][0]) {
      [size, unit] = i ? [steps[i - 1][0], steps[i][1]] : [1, "second"];
      break;
    }
  }
  return format.format(Math.round(seconds / size), unit);
}

/** replaceChildren without the empty slots (null would be shown as the text "null"). */
function fill(node, children) {
  node.replaceChildren(...children.filter((child) => child !== null && child !== undefined && child !== false));
}

/** Snippet with its highlight ranges (code points) as text nodes and <mark>s: never HTML. */
function highlighted(snippet, ranges) {
  const chars = Array.from(snippet || "");
  const parts = [];
  let position = 0;
  for (const [start, end] of ranges || []) {
    if (start < position || start >= chars.length) continue;
    parts.push(chars.slice(position, start).join(""), el("mark", { text: chars.slice(start, end).join("") }));
    position = end;
  }
  parts.push(chars.slice(position).join(""));
  return parts;
}

/** The first highlighted word of a match: what the in-chat search highlights when the chat opens. */
function matchTerm(match) {
  const range = match?.highlights?.[0];
  return range ? Array.from(match.snippet).slice(range[0], range[1]).join("") : "";
}

export class ChatArchive {
  /**
   * @param {EngineClient} client
   * @param {{ onOpen: (id: string, match: object|null, keepOpen: boolean) => Promise, onNewNamedChat: (name: string) => void,
   *           onChanged: () => void }} handlers
   */
  constructor(client, handlers) {
    this.client = client;
    this.handlers = handlers;
    this.dialog = null;
    this.state = this.initialState();
  }

  initialState() {
    return { q: "", period: "", from: "", to: "", project: "", has: new Set(), pinned: false, archived: false, sort: null };
  }

  get isOpen() { return Boolean(this.dialog && this.dialog.dialog.isConnected); }

  open() {
    if (this.isOpen) {
      this.input.focus();
      this.input.select();
      return;
    }
    this.items = [];
    this.total = 0;
    this.selected = -1;
    this.renaming = null;
    this.requestId = 0;
    const newNamed = el("button.button.small", { type: "button", onclick: () => this.askName() },
      [icon(ICONS.plus), t("New chat with a name...")]);
    this.dialog = openDialog({ title: t("Chat archive"),
      wide: true, headerExtra: newNamed, onClose: () => { this.dialog = null; } });
    this.dialog.dialog.classList.add("archive-dialog");
    this.dialog.dialog.setAttribute("aria-label", t("Chat archive"));
    this.build();
    this.load();
  }

  close() { this.dialog?.close(); }

  // ------------------------------------------------------------------ layout
  build() {
    const { body, footer } = this.dialog;
    this.input = el("input.archive-input", {
      type: "search", value: this.state.q, autocomplete: "off", spellcheck: false, role: "combobox",
      "aria-expanded": "true", "aria-controls": "archive-results", "aria-autocomplete": "list",
      "aria-label": t("Search the chats by name, topic, words or date"),
      placeholder: t("Search by name, topic or date: \"docker last week\", \"recipe in March\", \"yesterday\""),
    });
    this.input.addEventListener("input", () => {
      this.state.q = this.input.value;
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.load(), SEARCH_DEBOUNCE_MS);
    });
    this.input.addEventListener("keydown", (event) => this.onKey(event));
    this.status = el("div.archive-status", { role: "status", "aria-live": "polite" });
    this.filters = el("div.archive-filters", { role: "toolbar", "aria-label": t("Filters") });
    this.list = el("div.archive-list#archive-results", { role: "listbox", "aria-label": t("Chats") });
    this.preview = el("section.archive-preview", { "aria-live": "polite", "aria-label": t("Preview") });
    body.classList.add("archive-body");
    body.append(
      el("div.archive-search", {}, [icon(SEARCH_ICON), this.input]),
      this.filters,
      this.status,
      el("div.archive-split", {}, [this.list, this.preview]),
    );
    footer.classList.add("archive-footer");
    footer.append(el("p.archive-keys.muted", {
      text: t("↑↓ choose · Enter open · {mod}+Enter open and keep the archive · F2 rename · Esc close",
        { mod: isMac() ? "⌘" : "Ctrl" }),
    }));
    this.renderFilters();
  }

  chip(label, active, onclick, extra = {}) {
    return el(`button.archive-chip${active ? ".on" : ""}`, { type: "button", "aria-pressed": String(active), onclick, ...extra }, [label]);
  }

  renderFilters() {
    const state = this.state;
    const refresh = () => { this.renderFilters(); this.load(); };
    const periods = el("div.archive-chip-group", { role: "group", "aria-label": t("Period") },
      PERIODS.map((period) => this.chip(t(period.label), state.period === period.id, () => {
        state.period = period.id;
        if (period.id !== "custom") { state.from = ""; state.to = ""; }
        refresh();
      })));
    const custom = state.period === "custom" ? el("div.archive-range", {}, [
      el("label", {}, [t("From"), el("input", { type: "date", value: state.from, onchange: (e) => { state.from = e.target.value; this.load(); } })]),
      el("label", {}, [t("To"), el("input", { type: "date", value: state.to, onchange: (e) => { state.to = e.target.value; this.load(); } })]),
    ]) : null;
    const projects = appState.get("projects") || [];
    const project = projects.length ? el("select.archive-select", {
      "aria-label": t("Project"),
      onchange: (event) => { state.project = event.target.value; this.load(); },
    }, [
      el("option", { value: "", text: t("All chats") }),
      el("option", { value: "none", text: t("Outside projects") }),
      ...projects.map((p) => el("option", { value: p.id, text: p.name })),
    ]) : null;
    if (project) project.value = state.project;
    const kinds = el("div.archive-chip-group", { role: "group", "aria-label": t("Contains") }, [
      ...HAS_FILTERS.map((kind) => this.chip(t(kind.label), state.has.has(kind.id), () => {
        if (state.has.has(kind.id)) state.has.delete(kind.id); else state.has.add(kind.id);
        refresh();
      })),
      this.chip(t("Pinned"), state.pinned, () => { state.pinned = !state.pinned; refresh(); }),
      this.chip(t("Archived"), state.archived, () => { state.archived = !state.archived; refresh(); }),
    ]);
    const effectiveSort = state.sort || (this.lastSort || "created");
    const sorts = el("div.archive-sort", { role: "radiogroup", "aria-label": t("Sort by") }, [
      el("span.muted", { text: t("Sort by") }),
      ...SORTS.map((sort) => el(`button.archive-sort-option${effectiveSort === sort.id ? ".on" : ""}`, {
        type: "button", role: "radio", "aria-checked": String(effectiveSort === sort.id),
        onclick: () => { state.sort = sort.id; refresh(); },
      }, [t(sort.label)])),
    ]);
    fill(this.filters, [el("div.archive-filter-row", {}, [periods, custom]),
      el("div.archive-filter-row", {}, [kinds, project, sorts])]);
  }

  // ------------------------------------------------------------------ data
  periodBounds() {
    const state = this.state;
    const today = new Date();
    if (state.period === "today") return { from: isoDay(today), to: isoDay(today) };
    if (state.period === "week") {
      const monday = new Date(today);
      monday.setDate(today.getDate() - ((today.getDay() + 6) % 7));
      return { from: isoDay(monday), to: isoDay(today) };
    }
    if (state.period === "month") return { from: isoDay(new Date(today.getFullYear(), today.getMonth(), 1)), to: isoDay(today) };
    if (state.period === "custom") return { from: state.from, to: state.to };
    return { from: "", to: "" };
  }

  async load({ append = false } = {}) {
    const state = this.state;
    const requestId = ++this.requestId;
    const { from, to } = this.periodBounds();
    let tz = "";
    try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (_) { /* engine time zone */ }
    this.list.setAttribute("aria-busy", "true");
    try {
      const result = await this.client.chatArchive({
        q: state.q.trim(), from, to, project: state.project, has: [...state.has].join(","),
        pinned: state.pinned ? "true" : "", archived: state.archived ? "true" : "", sort: state.sort || "",
        limit: PAGE_SIZE, offset: append ? this.items.length : 0, tz, lang: currentLanguage(),
      });
      if (requestId !== this.requestId || !this.isOpen) return;     // a newer search has started meanwhile
      this.result = result;
      this.items = append ? [...this.items, ...result.items] : result.items;
      this.total = result.total;
      if (!append) this.selected = this.items.length ? 0 : -1;
      if (this.lastSort !== result.sort) {
        this.lastSort = result.sort;
        this.renderFilters();
      }
      this.renderList();
    } catch (error) {
      if (requestId !== this.requestId || !this.isOpen) return;
      this.status.textContent = t("Archive not available: {error}", { error: error.message });
    } finally {
      if (requestId === this.requestId && this.isOpen) this.list.removeAttribute("aria-busy");
    }
  }

  // ------------------------------------------------------------------ list
  renderList() {
    const result = this.result || { query: {} };
    const understood = result.query?.date_phrase && result.query.from
      ? t("Date understood: \"{phrase}\" ({from} – {to})", {
        phrase: result.query.date_phrase, from: indexDate(result.query.from),
        to: indexDate(new Date(new Date(result.query.to).getTime() - 1000).toISOString()),
      }) : "";
    const count = this.total === 1 ? t("1 chat") : t("{n} chats", { n: this.total });
    fill(this.status, [el("span", { text: count }), understood ? el("span.archive-understood", { text: understood }) : null,
      result.semantic === "skipped" ? el("span.muted", { text: t("(search by meaning paused while the model is busy)") }) : null]);
    if (!this.items.length) {
      this.list.replaceChildren(this.emptyState());
      this.preview.replaceChildren();
      this.input.removeAttribute("aria-activedescendant");
      return;
    }
    const rows = [];
    let month = null;
    const byCreation = (this.state.sort || result.sort) === "created";
    this.items.forEach((item, index) => {
      if (byCreation) {
        const label = new Date(item.created_at).toLocaleDateString(currentLocale(), { month: "long", year: "numeric" });
        if (label !== month) {
          month = label;
          rows.push(el("div.archive-month", { role: "presentation", text: label }));
        }
      }
      rows.push(this.renderRow(item, index));
    });
    if (this.items.length < this.total) {
      rows.push(el("button.button.small.archive-more", { type: "button", onclick: () => this.load({ append: true }) },
        [t("Show more ({n} left)", { n: this.total - this.items.length })]));
    }
    this.list.replaceChildren(...rows);
    this.select(this.selected, { scroll: false });
  }

  renderRow(item, index) {
    const title = displayTitle(item.title);
    const firstMatch = item.matches?.[0];
    const flags = [
      item.pinned ? el("span.archive-flag", { title: t("Pinned") }, [icon(ICONS.pin)]) : null,
      item.archived ? el("span.archive-flag", { title: t("Archived") }, [icon(ICONS.archive)]) : null,
    ];
    const row = el("div.archive-row", {
      id: `archive-row-${index}`, role: "option", "aria-selected": "false", "data-index": String(index),
      onmouseenter: () => { if (!window.matchMedia(NARROW_QUERY).matches) this.select(index, { scroll: false }); },
      onclick: (event) => { if (!event.target.closest("input")) this.openSelected(index, null, event.ctrlKey || event.metaKey); },
    }, [
      el("div.archive-row-head", {}, [
        el("time.archive-date", { datetime: item.created_at, text: indexDate(item.created_at) }),
        el("span.archive-sep", { "aria-hidden": "true", text: "·" }),
        el("span.archive-title", { text: title }),
        ...flags,
        item.match_count ? el("span.archive-count", {
          title: t("{n} matching passages", { n: item.match_count }), text: String(item.match_count),
        }) : null,
      ]),
      el("div.archive-row-meta", {}, [
        ...(item.topics || []).slice(0, 3).map((topic) => el("span.archive-topic", { text: topic })),
        item.project?.name ? el("span.archive-project", { text: item.project.name }) : null,
        item.owner_name ? el("span.muted", { text: item.owner_name }) : null,
        el("span.archive-activity.muted", { text: t("active {when}", { when: relativeTime(item.updated_at) }) }),
      ]),
      firstMatch ? el("div.archive-row-snippet", {}, highlighted(firstMatch.snippet, firstMatch.highlights)) : null,
    ]);
    return row;
  }

  emptyState() {
    const filtered = this.state.q.trim() || this.state.period || this.state.has.size || this.state.pinned
      || this.state.archived || this.state.project;
    const tips = [
      t("Type part of a name or a topic: \"invoice\", \"docker\"."),
      t("Add a date as you would say it: \"yesterday\", \"last week\", \"in March\", \"5 October\", \"2025\"."),
      t("Combine them: \"python last month\"."),
      t("Use the chips to keep only chats with code, files or images."),
    ];
    return el("div.archive-empty", {}, [
      el("p", { text: filtered ? t("No chat matches.") : t("No chats yet: they will appear here, newest first.") }),
      el("ul", {}, tips.map((tip) => el("li", { text: tip }))),
      filtered ? el("button.button.small", { type: "button", onclick: () => this.resetFilters() }, [t("Clear the filters")]) : null,
    ]);
  }

  resetFilters() {
    this.state = this.initialState();
    this.input.value = "";
    this.renderFilters();
    this.load();
    this.input.focus();
  }

  select(index, { scroll = true } = {}) {
    if (!this.items.length) return;
    this.selected = Math.max(0, Math.min(index, this.items.length - 1));
    this.list.querySelectorAll(".archive-row").forEach((row) => {
      const on = Number(row.dataset.index) === this.selected;
      row.classList.toggle("selected", on);
      row.setAttribute("aria-selected", String(on));
      if (on && scroll) row.scrollIntoView({ block: "nearest" });
    });
    this.input.setAttribute("aria-activedescendant", `archive-row-${this.selected}`);
    this.renderPreview(this.items[this.selected]);
  }

  // ------------------------------------------------------------------ preview
  renderPreview(item) {
    if (!item) {
      this.preview.replaceChildren();
      return;
    }
    const meta = [
      t("Created {date}", { date: new Date(item.created_at).toLocaleString(currentLocale(), { dateStyle: "long", timeStyle: "short" }) }),
      t("last activity {when}", { when: relativeTime(item.updated_at) }),
      item.message_count === 1 ? t("1 message") : t("{n} messages", { n: item.message_count }),
      item.project?.name ? t("project {name}", { name: item.project.name }) : null,
    ].filter(Boolean).join(" · ");
    const passages = (item.matches || []).map((match) => el("button.archive-passage", {
      type: "button", title: t("Open the chat at this message"),
      onclick: (event) => this.openSelected(this.selected, match, event.ctrlKey || event.metaKey),
    }, [
      el("span.archive-passage-role", {
        text: `${match.role === "user" ? t("You") : getAssistantName()}${match.kind === "meaning" ? ` · ${t("similar meaning")}` : ""}`,
      }),
      el("span.archive-passage-text", {}, highlighted(match.snippet, match.highlights)),
    ]));
    fill(this.preview, [
      el("h3", { text: displayTitle(item.title) }),
      el("p.muted.archive-preview-meta", { text: meta }),
      item.summary ? el("p.archive-summary", { text: item.summary }) : null,
      item.topics?.length ? el("div.archive-topics", {}, item.topics.map((topic) => el("button.archive-topic", {
        type: "button", title: t("Search this topic"),
        onclick: () => { this.input.value = topic; this.state.q = topic; this.load(); this.input.focus(); },
      }, [topic]))) : null,
      passages.length ? el("div.archive-passages", {}, [el("h4", { text: t("Matching passages") }), ...passages]) : null,
      el("div.archive-preview-actions", {}, [
        el("button.button.primary", { type: "button", onclick: () => this.openSelected(this.selected, null, false) },
          [icon(ICONS.continue), t("Open and continue")]),
        item.read_only ? null : el("button.button", { type: "button", onclick: () => this.startRename(this.selected) },
          [icon(ICONS.rename), t("Rename")]),
      ]),
    ]);
  }

  // ------------------------------------------------------------------ actions
  async openSelected(index, match = null, keepOpen = false) {
    const item = this.items[index];
    if (!item) return;
    // Opening a chat from a search: the first matching passage is the place to go
    const target = match || (this.state.q.trim() ? item.matches?.find((m) => m.kind === "text") || null : null);
    if (!keepOpen) this.close();
    await this.handlers.onOpen(item.id, target ? { ...target, term: matchTerm(target) } : null, keepOpen);
    if (keepOpen && this.isOpen) this.input.focus();
  }

  startRename(index) {
    const item = this.items[index];
    const row = this.list.querySelector(`#archive-row-${index}`);
    if (!item || !row || item.read_only || this.renaming) return;
    const titleNode = row.querySelector(".archive-title");
    const shown = displayTitle(item.title);
    const input = el("input.rename-input", { value: shown, "aria-label": t("New name of the chat") });
    this.renaming = input;
    let finished = false;
    const finish = async (save) => {
      if (finished) return;
      finished = true;
      this.renaming = null;
      const name = input.value.trim();
      if (save && name && name !== shown) {
        try {
          await this.client.updateConversation(item.id, { title: name });
          item.title = name;
          this.handlers.onChanged?.();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      }
      if (this.isOpen) {
        this.renderList();
        this.input.focus();
      }
    };
    input.addEventListener("keydown", (event) => {
      event.stopPropagation();                      // Esc cancels the rename, it does not close the archive
      if (event.key === "Enter") { event.preventDefault(); finish(true); }
      if (event.key === "Escape") { event.preventDefault(); finish(false); }
    });
    input.addEventListener("blur", () => finish(true));
    input.addEventListener("click", (event) => event.stopPropagation());
    titleNode.replaceWith(input);
    input.focus();
    input.select();
  }

  askName() {
    const { close, body, footer } = openDialog({ title: t("New chat with a name") });
    const input = el("input.text-input", { type: "text", maxlength: "120", placeholder: t("e.g. Kitchen renovation budget"),
      "aria-label": t("Name of the new chat") });
    const create = () => {
      const name = input.value.trim();
      if (!name) { input.focus(); return; }
      close();
      this.close();
      this.handlers.onNewNamedChat(name);
    };
    input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); create(); } });
    body.append(el("p.muted", { text: t("The chat keeps this name: CarlEgid will not give it an automatic title.") }), input);
    footer.append(el("button.button", { type: "button", text: t("Cancel"), onclick: () => close() }),
      el("button.button.primary", { type: "button", text: t("Create"), onclick: create }));
  }

  onKey(event) {
    const modifier = event.ctrlKey || event.metaKey;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      this.select(this.selected + (event.key === "ArrowDown" ? 1 : -1));
    } else if (event.key === "PageDown" || event.key === "PageUp") {
      event.preventDefault();
      this.select(this.selected + (event.key === "PageDown" ? 8 : -8));
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (this.selected >= 0) this.openSelected(this.selected, null, modifier);
    } else if (event.key === "F2") {
      event.preventDefault();
      if (this.selected >= 0) this.startRename(this.selected);
    }
  }
}

/** The name dialog alone (from the "New chat" menu of the sidebar). */
export function askChatName(onName) {
  const archive = new ChatArchive(null, { onNewNamedChat: onName });
  archive.askName();
}
