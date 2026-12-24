// @ts-check
/**
 * The shell around the chat, laid out like the big chat assistants (the owner, 2026-11-15). Started by sidebar.js on
 * demand (main.js is at its size limit); every piece drives code that already exists:
 *   sidebar     the toggle in its header: on a computer the collapsed sidebar is a rail of icons (remembered), on a
 *               phone a drawer over the chat with a backdrop that closes it; Projects opens the projects list under
 *               its row (its "+" is the list's own New project button); More opens the extra sections in titled
 *               groups that fold (General: To do for you, Documents, Memory,
 *               Archived chats; Media: Gallery, Media studio and its Audio, Translation and Video tabs; Training
 *               and models: Training, Synthetic data, Model Arena, Model Hub; System: API monitor, Cache cleanup,
 *               Command palette, Settings); open on a computer, folded on a phone, only their icons in the rail;
 *               More and General carry the To do badge while folded
 *   palette     Ctrl+P / Cmd+P (rebindable) and More > Command palette: command_palette.js at the first use (UNS-19)
 *   home        an empty chat (the welcome only) puts the greeting and the message box together in the middle of the
 *               page, the starter chips under the box (chat_view.js fills them); the first turn moves the box to
 *               the bottom (body.home-view, shell.css)
 *   top bar     the open chat's title (a click renames it, Sidebar.update), Share (the share dialog) and "…" (the
 *               chat's own menu, Sidebar.openItemMenu: rename, pin, archive, export, tools, delete...)
 *   engine      the engine line under the user row keeps one quiet line; its tooltip has the whole text
 *   talk with   the container add-on's dropdown in the top bar: talk_with.js only when the configuration says
 *               container: true (the owner, extensions.container.url set); otherwise nothing is fetched
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { effectiveBindings, registerAction } from "../state/keybindings.js";
import { el } from "../utils/dom.js";
import { displayTitle } from "./sidebar.js";
import { startFullscreenButton } from "./fullscreen_button.js";
import { startPhoneHandoff } from "./phone_handoff.js";
import { startAwayBanner } from "./away_banner.js";
import { startGraphPauses } from "./graph_pause_watch.js";
import { listedEntry, startMoreEntries } from "./more_entries.js";
import { settleSettingsView } from "../state/settings_view.js";

const PHONE = "(max-width: 860px)";
const KEYS = { rail: "carlegid.sidebarRail", projects: "carlegid.sidebarProjects", more: "carlegid.sidebarMore",
  groups: "carlegid.moreGroups", phoneGroups: "carlegid.moreGroupsPhone" };

/** A remembered on / off of this browser (never needed: storage may be off). */
function remembered(key, fallback = false) {
  try { const stored = localStorage.getItem(key); return stored === null ? fallback : stored === "1"; } catch (_) { return fallback; }
}

function remember(key, on) {
  try { localStorage.setItem(key, on ? "1" : "0"); } catch (_) { /* storage not available */ }
}

/** @param {string} id */
const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));

// ---------------------------------------------------------------------------------------------- the sidebar

/** The sidebar's toggle: a rail of icons on a computer, a drawer on a phone. */
export function startSidebarToggle() {
  const app = byId("app");
  const toggle = byId("sidebar-close");
  const phone = window.matchMedia(PHONE);
  const show = () => {
    const open = !app.classList.contains("sidebar-collapsed");
    toggle.setAttribute("aria-expanded", String(open));
    const label = open ? t("Close sidebar") : t("Open sidebar");
    toggle.title = label;
    toggle.setAttribute("aria-label", label);
    byId("sidebar-open")?.setAttribute("aria-expanded", String(open));
  };
  const set = (collapsed) => {
    app.classList.toggle("sidebar-collapsed", collapsed);
    if (!phone.matches) remember(KEYS.rail, collapsed);
    show();
  };
  if (!phone.matches) app.classList.toggle("sidebar-collapsed", remembered(KEYS.rail));
  app.classList.add("shell-ready");
  startFullscreenButton();                             // just after the logo (the owner, 2026-12-10)
  toggle.addEventListener("click", () => set(!app.classList.contains("sidebar-collapsed")));
  byId("sidebar-open")?.addEventListener("click", () => set(false));
  byId("sidebar-backdrop")?.addEventListener("click", () => set(true));
  phone.addEventListener("change", () => {
    app.classList.toggle("sidebar-collapsed", phone.matches || remembered(KEYS.rail));
    show();
  });
  // In the rail a group (Projects, More) cannot open: its row opens the sidebar first
  for (const id of ["nav-projects", "sidebar-more-toggle"]) {
    byId(id)?.addEventListener("click", (event) => {
      if (!app.classList.contains("sidebar-collapsed") || phone.matches) return;
      event.stopImmediatePropagation();
      set(false);
      byId(id).click();
    }, { capture: true });
  }
  show();
}

/**
 * A row that opens the list under it (aria-expanded), remembered in this browser.
 * @param {string} rowId @param {string} listId @param {string} key @param {(open: boolean) => void} [onChange]
 */
function disclosure(rowId, listId, key, onChange = (_open) => {}, openByDefault = false) {
  const row = byId(rowId);
  const list = byId(listId);
  if (!row || !list) return;
  const set = (open) => {
    list.hidden = !open;
    row.setAttribute("aria-expanded", String(open));
    remember(key, open);
    onChange(open);
  };
  set(remembered(key, openByDefault));
  row.addEventListener("click", () => set(list.hidden));
}

/** Projects under its row; More with the To do badge on its row (and on its group's title) while it is folded. */
export function startSidebarGroups() {
  disclosure("nav-projects", "project-list", KEYS.projects);
  byId("nav-new-project")?.addEventListener("click", () => {
    /** @type {HTMLElement|null} */ (document.querySelector("#project-list .projects-title button"))?.click();
  });
  const todo = byId("user-actions-badge");
  const mirror = () => {
    if (!todo) return;
    const group = /** @type {HTMLElement|null} */ (todo.closest(".more-group-list"));
    const rail = Boolean(byId("app")?.classList.contains("sidebar-collapsed")) && !window.matchMedia(PHONE).matches;
    const badges = [{ id: "more-badge", folded: byId("sidebar-more-list").hidden },
      { id: "more-group-badge", folded: Boolean(group?.hidden) || rail }];
    for (const { id, folded } of badges) {
      const badge = byId(id);
      if (!badge) continue;
      badge.textContent = todo.textContent;
      badge.classList.toggle("high", todo.classList.contains("high"));
      badge.hidden = todo.hidden || !folded;
    }
  };
  disclosure("sidebar-more-toggle", "sidebar-more-list", KEYS.more, mirror, true);   // open: every section in view
  startMoreGroups(mirror);
  if (todo) new MutationObserver(mirror).observe(todo, { attributes: true, childList: true, characterData: true, subtree: true });
  mirror();
}

/** The folded state of each group of More in this browser: {group id: open}. @param {string} key */
function rememberedGroups(key) {
  try {
    const stored = JSON.parse(localStorage.getItem(key) || "{}");
    return stored && typeof stored === "object" ? stored : {};
  } catch (_) { return {}; }
}

/**
 * More's titled groups: a title folds its entries, one group open at a time (the owner's C1, UI audit 27/11: with
 * every group open the list scrolled inside its box and its last entries were out of sight). On a computer the first
 * group starts open, on a phone every group starts folded, remembered in this browser (the two apart); in the rail
 * only the titles' icons show and a click opens the sidebar on that group. A group whose entries are all set aside
 * (not this account's, a feature out of the profile, switched off in its setting: more_entries.js) hides its title.
 * @param {() => void} onChange
 */
export function startMoreGroups(onChange = () => {}) {
  const app = byId("app");
  const phone = window.matchMedia(PHONE);
  const groups = [...document.querySelectorAll("#sidebar-more-list .more-group")].map((node) => ({
    node: /** @type {HTMLElement} */ (node),
    title: /** @type {HTMLElement} */ (node.querySelector(".more-group-title")),
    list: /** @type {HTMLElement} */ (node.querySelector(".more-group-list")),
  })).filter((group) => group.title && group.list);
  if (!groups.length) return;
  const key = () => (phone.matches ? KEYS.phoneGroups : KEYS.groups);
  const rail = () => app.classList.contains("sidebar-collapsed") && !phone.matches;
  const apply = (group, open) => {
    if (group.list.hidden === open) group.list.hidden = !open;
    group.title.setAttribute("aria-expanded", String(open));
  };
  const save = () => {
    const state = Object.fromEntries(groups.map((group) => [group.node.id, !group.list.hidden]));
    try { localStorage.setItem(key(), JSON.stringify(state)); } catch (_) { /* storage not available */ }
  };
  const restore = () => {
    const saved = rememberedGroups(key());
    let opened = false;                                 // one group open at most: the first one remembered open
    groups.forEach((group, index) => {
      const wanted = typeof saved[group.node.id] === "boolean" ? saved[group.node.id] : !phone.matches && index === 0;
      apply(group, wanted && !opened);
      opened ||= wanted;
    });
    onChange();
  };
  const fit = () => {                                   // only on a change: setting the same value would loop
    for (const group of groups) {
      const empty = ![...group.list.querySelectorAll(".sidebar-link")].some((entry) => listedEntry(/** @type {HTMLElement} */ (entry)));
      if (group.node.hidden !== empty) group.node.hidden = empty;
    }
  };
  for (const group of groups) {
    group.title.addEventListener("click", () => {
      const fromRail = rail();
      if (fromRail) byId("sidebar-close").click();      // the rail: the sidebar opens on this group
      const open = fromRail || group.list.hidden;
      if (open) groups.forEach((other) => { if (other !== group) apply(other, false); });   // one at a time
      apply(group, open);
      save();
      onChange();
    });
    new MutationObserver(fit).observe(group.list, { attributes: true, attributeFilter: ["hidden", "data-switched-off"], subtree: true });
  }
  new MutationObserver(fit).observe(document.documentElement, { attributes: true, attributeFilter: ["data-features-off"] });
  phone.addEventListener("change", restore);
  new MutationObserver(onChange).observe(app, { attributes: true, attributeFilter: ["class"] });
  restore();
  fit();
}

// ---------------------------------------------------------------------------------------------- home and engine

/** True while the chat column shows only the welcome (a new, empty chat). */
export function isHome(/** @type {HTMLElement} */ column) {
  return Boolean(column.querySelector(":scope > .welcome")) && !column.querySelector(":scope > .turn");
}

/** body.home-view while the chat is empty: the greeting and the box in the middle, the starters under the box. */
export function startHomeLayout() {
  const column = byId("chat-column");
  const starters = byId("home-starters");
  const update = () => {
    const home = isHome(column);
    document.body.classList.toggle("home-view", home);
    if (starters) starters.hidden = !home || !starters.childElementCount;
  };
  new MutationObserver(update).observe(column, { childList: true });
  if (starters) new MutationObserver(update).observe(starters, { childList: true });
  update();
}

/**
 * The engine line keeps one line; the whole text (Ollama, ComfyUI, VRAM, models) is its tooltip, followed by the
 * reasons of the context sizes main.js puts in the tooltip.
 */
export function startEngineLine() {
  const status = byId("engine-status");
  const label = status?.querySelector(".label");
  if (!label) return;
  let shown = "";
  let reasons = "";
  const update = () => {
    if (status.title && status.title !== shown) reasons = status.title;
    shown = [label.textContent, reasons].filter(Boolean).join("\n");
    if (status.title !== shown) status.title = shown;
  };
  const observer = new MutationObserver(update);
  observer.observe(label, { childList: true, characterData: true, subtree: true });
  observer.observe(status, { attributes: true, attributeFilter: ["title"] });
  update();
}

// ---------------------------------------------------------------------------------------------- the top bar

/** The open chat as the history knows it (the title follows renames and the engine's titles). */
function openChat() {
  const current = appState.get("currentConversation");
  const id = appState.get("currentConversationId") || current?.id;
  if (!id) return null;
  return (appState.get("conversations") || []).find((c) => c.id === id) || (current?.id === id ? current : { id, title: "" });
}

/** The chat's title in the top bar (click: rename), Share and the chat menu. */
export function startTopbarChat(sidebar) {
  const title = /** @type {HTMLButtonElement} */ (byId("chat-title"));
  const share = byId("chat-share");
  const menu = byId("chat-menu");
  let editing = false;
  const render = () => {
    if (editing) return;
    const chat = openChat();
    const editable = Boolean(chat && !chat.read_only);
    title.hidden = !chat;
    title.disabled = !editable;
    title.textContent = chat ? displayTitle(chat.title || "New chat") : "";
    share.hidden = !editable;
    menu.hidden = !editable;
  };
  const rename = () => {
    const chat = openChat();
    if (!chat || chat.read_only) return;
    editing = true;
    const shown = displayTitle(chat.title || "New chat");
    const input = /** @type {HTMLInputElement} */ (el("input.chat-title-input", { value: shown, "aria-label": t("Rename the chat") }));
    let done = false;
    const finish = async (save) => {
      if (done) return;
      done = true;
      const value = input.value.trim();
      input.replaceWith(title);
      editing = false;
      if (save && value && value !== shown) {
        title.textContent = value;
        await sidebar.update(chat.id, { title: value });
        const current = appState.get("currentConversation");
        if (current?.id === chat.id) appState.set({ currentConversation: { ...current, title: value } });
      }
      render();
      title.focus();
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); finish(true); }
      if (event.key === "Escape") { event.preventDefault(); finish(false); }
    });
    input.addEventListener("blur", () => finish(true));
    title.replaceWith(input);
    input.focus();
    input.select();
  };
  title.addEventListener("click", rename);
  share.addEventListener("click", () => { const chat = openChat(); if (chat) sidebar.handlers.onShare(chat); });
  menu.addEventListener("click", (event) => {
    event.stopPropagation();
    const chat = openChat();
    if (chat) sidebar.openItemMenu(chat, menu, null, { onRename: rename });
  });
  for (const key of ["currentConversation", "currentConversationId", "conversations"]) appState.on(key, render);
  render();
  startPhoneHandoff(sidebar.client);       // RG-10: the bind of the chat on screen (nothing with the switch off)
}

// ---------------------------------------------------------------------------------------------- full pages

/**
 * A More entry that opens a full page: its module (and the page's stylesheet and translations) loads at the first
 * click or when the address is the page's own. The owner's only (hidden for everyone else) unless `everyone`: a page
 * where each user sees their own things. Several entries may open one page (the Media studio and its tabs): `owns`
 * matches every address of that page (the address goes back to the chat whichever of them it holds when the page
 * closes) and `again(page)` runs when the entry is clicked while the page it opened is still open. `matches`: the
 * addresses that open the page and that the entry keeps as they are, when the page has more than its own (the
 * Training page's guided path, #/training/guided?…).
 * @param {any} sidebar
 * @param {{id: string, hash: string, load: (client: any, options: any) => Promise<any>, everyone?: boolean,
 *   owns?: RegExp, again?: (page: any) => void, matches?: RegExp}} page
 */
function startPageEntry(sidebar, { id, hash, load, everyone = false, owns = undefined, again = undefined,
  matches = undefined }) {
  const entry = byId(id);
  if (!entry) return;
  const address = (next) => history.replaceState(null, "", `${location.pathname}${location.search}${next}`);
  const here = () => (matches ? matches.test(location.hash) : location.hash === hash);
  let page = null;                                       // the opening (a promise) while the page is open
  let shown = null;                                      // the open page
  const leave = () => {
    const chat = appState.get("currentConversationId");
    if (owns ? owns.test(location.hash) : location.hash === hash) address(chat ? `#/c/${chat}` : "");
  };
  const open = () => {
    if (!here()) address(hash);
    if (page) { if (shown) again?.(shown); return; }
    page = load(sidebar.client, { onClose: () => { page = shown = null; leave(); } })
      .then((value) => { shown = value || null; if (!value) page = null; }, () => { page = null; });
  };
  const show = () => {
    const config = appState.get("config");
    entry.hidden = !config || (!everyone && config.access?.owner === false);
    if (!entry.hidden && here()) open();
  };
  entry.addEventListener("click", () => { sidebar.collapseOnMobile?.(); open(); });
  appState.on("config", show);
  show();
}

const TRAINING_ADDRESSES = /^#\/training(?:\/?|\/guided(?:\?[^#]*)?)$/;

/** More > Training (UNS-1): training_page.js at the first click (or #/training, PC-5.4 #/training/guided?…). */
export function startTrainingEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-training", hash: "#/training", owns: TRAINING_ADDRESSES,
    matches: TRAINING_ADDRESSES,
    load: (client, options) => import("./training_page.js").then((m) => m.openTrainingPage(client, options)) });
}

/** More > Model Arena (UNS-6): model_arena_page.js at the first click (or #/model-arena). */
export function startModelArenaEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-model-arena", hash: "#/model-arena",
    load: (client, options) => import("./model_arena_page.js").then((m) => m.openModelArenaPage(client, options)) });
}

/** More > API monitor (UNS-21): api_monitor_page.js at the first click (or #/api-monitor). */
export function startApiMonitorEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-api-monitor", hash: "#/api-monitor",
    load: (client, options) => import("./api_monitor_page.js").then((m) => m.openApiMonitorPage(client, options)) });
}

/** More > System > Live metrics: metrics_page.js at the first click (or #/metrics); owner only. */
export function startMetricsEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-metrics", hash: "#/metrics",
    load: (client, options) => import("./metrics_page.js").then((m) => m.openMetricsPage(client, options)) });
}

/** More > Synthetic data (UNS-5): data_builder_page.js at the first click (or #/data-builder). */
export function startDataBuilderEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-data-builder", hash: "#/data-builder",
    load: (client, options) => import("./data_builder_page.js").then((m) => m.openDataBuilderPage(client, options)) });
}

/** More > Gallery (UNS-12): gallery_page.js at the first click (or #/gallery); every user, their own things. */
export function startGalleryEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-gallery", hash: "#/gallery", everyone: true,
    load: (client, options) => import("./gallery_page.js").then((m) => m.openGalleryPage(client, {
      ...options, onOpenChat: (id) => sidebar.handlers.onSelect(id) })) });
}

/** More > Channels (FEAT-18): team_channels_page.js at the first click (or #/channels); every signed-in account. */
export function startTeamChannelsEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-team-channels", hash: "#/channels", everyone: true,
    load: (client, options) => import("./team_channels_page.js").then((m) => m.openTeamChannelsPage(client, options)) });
}

// ---------------------------------------------------------------------------------------------- the palette

/** Ctrl+P (the user's own key when rebound) and More > Command palette open command_palette.js, loaded on first use. */
export function startCommandPalette(sidebar) {
  const handlers = { ...sidebar.handlers, onSelect: (id) => { sidebar.handlers.onSelect(id); sidebar.collapseOnMobile?.(); } };
  const open = () => {
    import("./command_palette.js").then((m) => m.openCommandPalette(handlers)).catch(() => { /* offline: nothing opens */ });
    return true;
  };
  registerAction("palette", open);
  const entry = byId("open-palette");
  if (!entry) return;
  const label = () => {
    const keys = effectiveBindings(appState.get("preferences")?.keybindings || {}).palette;
    entry.title = t("Command palette ({shortcut})", { shortcut: keys });
    const aria = (prefix) => keys.replace(/^Ctrl\+/, `${prefix}+`);
    entry.setAttribute("aria-keyshortcuts", keys.startsWith("Ctrl+") ? `${aria("Control")} ${aria("Meta")}` : keys);
  };
  entry.addEventListener("click", () => { sidebar.collapseOnMobile?.(); open(); });
  appState.on("preferences", label);
  label();
}

const MEDIA_TABS = [["open-media-audio", "audio"], ["open-media-translate", "translate"], ["open-media-video", "video"]];
const MEDIA_ADDRESSES = /^#\/media-studio(\/[a-z]+)?\/?$/;

/**
 * More > Media studio (UNS-11): media_studio_page.js at the first click (or #/media-studio); every account. Media >
 * Audio, Translation and Video open the same page on that tab (#/media-studio/audio...), or switch the open page to it.
 */
export function startMediaStudioEntry(sidebar) {
  const load = (tab) => (client, options) => import("./media_studio_page.js")
    .then((m) => m.openMediaStudioPage(client, { ...options, tab }));
  startPageEntry(sidebar, { id: "open-media-studio", hash: "#/media-studio", everyone: true, owns: MEDIA_ADDRESSES,
    load: load(undefined) });
  for (const [id, tab] of MEDIA_TABS) {
    startPageEntry(sidebar, { id, hash: `#/media-studio/${tab}`, everyone: true, owns: MEDIA_ADDRESSES, load: load(tab),
      again: (page) => page.showTab?.(tab) });
  }
}

/** More > Model Hub (UNS-9): model_hub_page.js at the first click (or #/model-hub); owner only. */
export function startModelHubEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-model-hub", hash: "#/model-hub",
    load: (client, options) => import("./model_hub_page.js").then((m) => m.openModelHubPage(client, options)) });
}

/** More > Cache cleanup (UNS-25): cache_cleanup_page.js at the first click (or #/cache-cleanup); the owner's only. */
export function startCacheCleanupEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-cache-cleanup", hash: "#/cache-cleanup",
    load: (client, options) => import("./cache_cleanup_page.js").then((m) => m.openCacheCleanupPage(client, options)) });
}

/** More > System > Live checks: live_checks_page.js at the first click (or #/live-checks); the owner's only. */
export function startLiveChecksEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-live-checks", hash: "#/live-checks",
    load: (client, options) => import("./live_checks_page.js").then((m) => m.openLiveChecksPage(client, options)) });
}

/** More > System > Admin panel (PC-4.4): admin_panel.js at the first click (or #/admin, #/admin/<tab>); owner only. */
export function startAdminEntry(sidebar) {
  startPageEntry(sidebar, { id: "open-admin", hash: "#/admin", owns: /^#\/admin(\/[a-z]+)?\/?$/,
    load: (client, options) => import("./admin_panel.js").then((m) => m.openAdminPanel(client, options)) });
}

/** UX-1 P3: this browser's first Settings view, settled once when the engine's config is there (state/settings_view.js). */
function startSettingsViewDefault() {
  const settle = (config) => { if (config) settleSettingsView(config); };
  appState.on("config", settle);
  settle(appState.get("config"));
}

/** "Talk with" of the container add-on: its module only when the configuration says container: true (the owner). */
function startTalkWithSlot(sidebar) {
  let started = false;
  const check = (config) => {
    if (started || config?.container !== true) return;
    started = true;
    import("./talk_with.js").then((m) => m.startTalkWith(sidebar.client)).catch(() => { started = false; });
  };
  appState.on("config", check);
  check(appState.get("config"));
}

/** More > Media > Live tuner (music.live_tuner): its module only when the configuration says live_tuner. */
function startLiveTunerSlot() {
  let module = null;
  const check = (config) => {
    if (module) { module.then((m) => m.startLiveTuner(config)).catch(() => {}); return; }
    if (!config?.live_tuner) return;
    module = import("./live_tuner.js");
    module.then((m) => m.startLiveTuner(config)).catch(() => { module = null; });
  };
  appState.on("config", check);
  check(appState.get("config"));
}

/** Everything above, once (sidebar.js). */
export function startAppShell(sidebar) {
  startSidebarToggle();
  startSidebarGroups();
  startMoreEntries();                                  // UX-1 P1 / P2: More without what does not run here
  startSettingsViewDefault();
  startHomeLayout();
  startEngineLine();
  startTopbarChat(sidebar);
  startTrainingEntry(sidebar);
  startModelArenaEntry(sidebar);
  startApiMonitorEntry(sidebar);
  startMetricsEntry(sidebar);
  startDataBuilderEntry(sidebar);
  startGalleryEntry(sidebar);
  startTeamChannelsEntry(sidebar);
  startCommandPalette(sidebar);
  startMediaStudioEntry(sidebar);
  startModelHubEntry(sidebar);
  startCacheCleanupEntry(sidebar);
  startLiveChecksEntry(sidebar);
  startAdminEntry(sidebar);
  startAwayBanner(sidebar);
  startGraphPauses(sidebar);                           // PC-6.2: a script graph's pause, wherever the person is
  startTalkWithSlot(sidebar);                          // the container add-on (off: nothing loads)
  startLiveTunerSlot();                                // music.live_tuner (off: nothing loads)
}
