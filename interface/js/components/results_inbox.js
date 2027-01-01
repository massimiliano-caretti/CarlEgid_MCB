// @ts-check
/**
 * Results inbox (engine/assistant/scheduler/inbox.py, /api/inbox): what ran while the person was away. Every
 * unattended run (a scheduled task, a task started by its event or by the inbound trigger, a "Run now", a turn woken
 * by a background task) and every forge draft is one item: title, source, status, its chat, read / unread.
 *
 * A tray button next to the bell carries the unread count; the dialog lists the items (opening it marks them read).
 * Item titles and details can be other people's text (forge comments, feed items): always shown as text.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { clear, el, icon } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { openForgeReviewsDialog } from "./forge_watch.js";
import { showToast } from "./toast.js";

const BASE = "/api/inbox";
const POLL_INTERVAL_MS = 30000;
const TRAY_ICON = '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1z"/>';
const SOURCE_LABELS = {
  scheduled: mark("scheduled"), triggered: mark("triggered"), manual: mark("run now"), background: mark("background task"),
  forge_review: mark("pull request review"), forge_bot: mark("@carlegid on the forge"),
};
const STATUS_LABELS = {
  completed: mark("completed"), failed: mark("failed"), draft: mark("draft"), posting: mark("posting"),
  posted: mark("posted"), dismissed: mark("dismissed"),
};
/** Why a run is partial, as engine/assistant/scheduler/run_outcome.py writes it (a recipe's reason goes on with ": ..."). */
const PARTIAL_REASONS = {
  "tests fail": mark("the tests fail"), "the work did not finish": mark("the work did not finish"),
  "the requested result is partial": mark("a requested part is missing"),
  "recipe not_run": mark("its checks could not run"),
};

/**
 * @typedef {{ id: string, title: string, title_key?: string | null, title_params?: object, source: string,
 *   status: string, read: boolean, created_at: string, conversation_id?: string | null, detail?: string,
 *   link?: string, payload?: object }} InboxItem
 */

/** Extra buttons of an item kind (the forge bot adds Post / Draft PR): (item, client, refresh) -> elements. */
/** @type {Record<string, (item: InboxItem, client: any, refresh: () => void) => (HTMLElement | null)[]>} */
export const ITEM_ACTIONS = {
  forge_review: (item, client) => [inboxAction(t("Open the reviews"), async () => { openForgeReviewsDialog(client); })],
  forge_bot: (item, client, refresh) => forgeBotActions(item, client, refresh),
};

/**
 * The @carlegid bot's draft: "Post" (confirmed: everyone who can see the PR / issue reads it) and, for a code task
 * with a worktree, "Open a draft pull request" (confirmed: the branch is pushed). Nothing happens without the click.
 * @param {InboxItem} item @param {any} client @param {() => void} refresh
 */
function forgeBotActions(item, client, refresh) {
  const payload = /** @type {{ number?: number, is_pr?: boolean, pr_word?: string, worktree?: { branch?: string }, pr_url?: string }} */ (item.payload || {});
  const target = `${payload.is_pr ? (payload.pr_word || "PR") : t("issue")} #${payload.number}`;
  const buttons = [];
  if (item.status === "draft") {
    buttons.push(inboxAction(t("Post"), async () => {
      const ok = await confirmDialog(t("Post the reply"),
        t("Post this reply as a comment on {target}? Everyone who can see it will read it.", { target }), t("Post"));
      if (!ok) return;
      await client.request(`${BASE}/${encodeURIComponent(item.id)}/post`, { method: "POST", body: { confirm: true } });
      showToast(t("Reply posted"));
      refresh();
    }));
  }
  if (payload.worktree?.branch && !payload.pr_url) {
    buttons.push(inboxAction(t("Open a draft pull request"), async () => {
      const ok = await confirmDialog(t("Open a draft pull request"),
        t("Commit the changes of branch {branch}, push it and open a draft pull request?", { branch: payload.worktree.branch }), t("Open"));
      if (!ok) return;
      await client.request(`${BASE}/${encodeURIComponent(item.id)}/draft-pr`, { method: "POST", body: { confirm: true } });
      refresh();
    }));
  }
  if (payload.pr_url && /^https:\/\//.test(payload.pr_url)) {
    buttons.push(el("a.button.small", { href: payload.pr_url, target: "_blank", rel: "noopener noreferrer", text: t("Open the pull request") }));
  }
  return buttons;
}

/** @param {string} label @param {() => Promise<void>} handler @param {boolean} [danger] */
export function inboxAction(label, handler, danger = false) {
  return el(danger ? "button.button.small.danger" : "button.button.small", {
    text: label,
    onclick: async () => { try { await handler(); } catch (error) { showToast(error.message, { error: true }); } },
  });
}

/**
 * The status of an item in words. A run that answered is "completed" also when its own evidence says the work is not
 * all there: then the line says so, with the reason, and says "Verified" only when its tests or checks passed.
 * @param {InboxItem} item
 */
export function statusText(item) {
  const outcome = /** @type {{ outcome?: { status?: string, why?: string } }} */ (item.payload || {}).outcome;
  if (item.status === "completed" && outcome?.status === "partial") {
    const reason = String(outcome.why || "").split(":")[0];
    return t("Partial result: {why}", { why: t(PARTIAL_REASONS[reason] || reason) });
  }
  if (item.status === "completed" && outcome?.status === "verified") return t("Verified");
  return t(STATUS_LABELS[item.status] || item.status);
}

export class ResultsInbox {
  /** @param {any} client  @param {(conversationId: string) => void} onOpenConversation  @param {HTMLElement} anchor */
  constructor(client, onOpenConversation, anchor) {
    this.client = client;
    this.onOpenConversation = onOpenConversation;
    this.unread = 0;
    this.button = el("button.icon-button.bell-button", { title: t("Results inbox"), "aria-label": t("Results inbox"), onclick: () => this.open() },
      [icon(TRAY_ICON), el("span.bell-badge", { hidden: true })]);
    anchor.before(this.button);
  }

  startPolling() {
    this.poll();
    setInterval(() => this.poll(), POLL_INTERVAL_MS);
  }

  async poll() {
    try { this.showUnread((await this.client.request(`${BASE}?unread=true`)).unread); } catch (_) { /* engine away: next poll */ }
  }

  /** @param {number} count */
  showUnread(count) {
    this.unread = count;
    const badge = /** @type {HTMLElement} */ (this.button.querySelector(".bell-badge"));
    badge.hidden = !count;
    badge.textContent = String(count);
  }

  open() {
    const { body, footer } = openDialog(/** @type {any} */ ({ title: t("Results inbox"), wide: true }));
    const list = el("div");
    body.append(el("p.muted", { text: t("What CarlEgid did while you were away: scheduled and triggered runs, chats woken by a background task, drafts waiting for your click.") }), list);
    const refresh = async () => {
      let state;
      try { state = await this.client.request(BASE); } catch (error) { showToast(error.message, { error: true }); return; }
      clear(list);
      if (!state.items.length) list.append(el("p.muted", { text: t("Nothing ran while you were away.") }));
      for (const item of state.items) list.append(this.card(item, refresh));
      const unread = state.items.filter((item) => !item.read).map((item) => item.id);
      if (unread.length) {
        try { await this.client.request(`${BASE}/read`, { method: "POST", body: { ids: unread } }); } catch (_) { /* next poll */ }
      }
      this.poll();
    };
    footer.append(inboxAction(t("Mark all as read"), async () => {
      await this.client.request(`${BASE}/read`, { method: "POST", body: { ids: null } });
      refresh();
    }));
    refresh();
  }

  /** @param {InboxItem} item @param {() => void} refresh */
  card(item, refresh) {
    const notes = [t(SOURCE_LABELS[item.source] || item.source), statusText(item), formatTime(item.created_at)];
    const buttons = [];
    if (item.conversation_id) buttons.push(inboxAction(t("Open the chat"), async () => this.onOpenConversation(item.conversation_id)));
    if (item.link && /^https:\/\//.test(item.link)) {
      buttons.push(el("a.button.small", { href: item.link, target: "_blank", rel: "noopener noreferrer", text: t("Open on the forge") }));
    }
    buttons.push(...(ITEM_ACTIONS[item.source]?.(item, this.client, refresh) || []));
    if (item.status === "draft") {
      buttons.push(inboxAction(t("Dismiss"), async () => {
        await this.client.request(`${BASE}/${encodeURIComponent(item.id)}/dismiss`, { method: "POST" });
        refresh();
      }, true));
    }
    return el(`div.memory-item${item.read ? "" : ".unread"}`, {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-item-name", { text: tEngine(item.title || "", item.title_key, item.title_params) }),
        el("span.muted", { text: notes.filter(Boolean).join(" · ") }),
      ]),
      item.detail ? el("div.memory-item-content", { text: item.detail.slice(0, 600) }) : null,
      el("div.memory-item-actions", {}, buttons.filter(Boolean)),
    ]);
  }
}
