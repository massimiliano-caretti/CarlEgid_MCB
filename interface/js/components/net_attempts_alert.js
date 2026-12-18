/**
 * The alert of the WEB button (the owner, 2026-12-18): while the button is red, every attempt to go online is stopped
 * by the engine (engine/core/platform/net_block.py) and remembered with where it was going and what it was about to
 * send (net_attempts.py). The WEB button's poll carries {count, last}; when an attempt is newer than the last one this
 * browser showed, this alert opens by itself: which model, which chat, which tool, which address, which data, and that
 * nothing left this computer. A number on the WEB button counts those not seen yet; a click on the number opens the
 * list (a click on the rest of the button still blocks / unblocks, its own job).
 *
 *   attemptParts(item)   the texts of one attempt (pure: tested with node)
 *   NetAttemptsAlert     check(summary) at every poll; show(all) opens the list
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";

const SEEN_KEY = "carlegid.netAttempts.seen";

/** What kind of attempt, in words. */
export function kindLabel(kind) {
  return {
    tool: t("A tool of the Internet"),
    connection: t("A connection to an Internet address"),
    lookup: t("The lookup of an Internet name"),
    send: t("Data sent on a connection"),
    program: t("A program that goes online"),
    code: t("Code that calls the network"),
    page: t("A page of the built-in browser"),
    trap: t("Caught by the trap (a fake Internet)"),
  }[kind] || t("An Internet access");
}

/** The texts of one attempt: {title, where, data, arguments, context, stopped, when}. */
export function attemptParts(item) {
  const port = item?.port ? `:${item.port}` : "";
  const where = item?.url || (item?.host ? `${item.host}${port}` : "") || t("address not known (computed while running)");
  const context = [
    item?.model ? `${t("Model")}: ${item.model}` : "",
    item?.tool ? `${t("Tool")}: ${item.tool}` : "",
    item?.conversation_id ? `${t("Chat")}: ${item.conversation_id}` : "",
  ].filter(Boolean).join(" · ");
  const when = item?.at ? new Date(item.at * 1000).toLocaleString() : "";
  return {
    title: kindLabel(item?.kind),
    where,
    data: item?.data || "",
    arguments: item?.arguments || "",
    detail: item?.detail || "",
    context,
    stopped: item?.kind === "trap" ? t("Caught by the trap: answered locally, nothing left this computer")
      : t("Blocked: nothing left this computer"),
    when,
  };
}

function seen() {
  try { return Number(localStorage.getItem(SEEN_KEY) || 0) || 0; } catch (_) { return 0; }
}

function markSeen(last) {
  try { localStorage.setItem(SEEN_KEY, String(last || 0)); } catch (_) { /* private mode: shown again next time */ }
}

function block(label, text, mono = false) {
  if (!text) return null;
  return el("div.net-attempt-field", {}, [
    el("div.net-attempt-label", { text: label }),
    el(mono ? "pre.net-attempt-value" : "div.net-attempt-value", { text }),
  ]);
}

function attemptCard(item) {
  const parts = attemptParts(item);
  return el("article.net-attempt", {}, [
    el("div.net-attempt-head", {}, [
      el("strong", { text: parts.title }),
      el("span.net-attempt-when", { text: parts.when }),
    ]),
    block(t("Address it was trying to reach"), parts.where, true),
    block(t("Data it was about to send or ask"), parts.data, true),
    block(t("What the model asked for"), parts.arguments, true),
    block(t("Technical detail"), parts.detail, true),
    parts.context ? el("div.net-attempt-context", { text: parts.context }) : null,
    el("div.net-attempt-stopped", { text: `✓ ${parts.stopped}` }),
  ].filter(Boolean));
}

export class NetAttemptsAlert {
  constructor(client, button) {
    this.client = client;
    this.button = button;
    this.open = null;
    this.badge = button ? el("span.net-attempt-badge", {
      hidden: true,
      title: t("Show the attempts to reach the Internet"),
      onclick: (event) => { event.stopPropagation(); this.show(); },
    }) : null;
    if (this.badge) button.append(this.badge);
  }

  /** At every poll of the WEB button: {count, last} of this user's attempts. */
  async check(summary) {
    const last = Number(summary?.last || 0);
    const before = seen();
    if (!last || last <= before) {
      this.paintBadge(0);
      return;
    }
    if (this.open) return;                     // already showing them
    let view;
    try {
      view = await this.client.request(`/api/system/network-attempts?after=${encodeURIComponent(before)}`);
    } catch (_) {
      return;                                  // an engine without the list: nothing to show
    }
    const fresh = view?.attempts || [];
    this.paintBadge(fresh.length);
    if (fresh.length) this.show(fresh, last);
  }

  paintBadge(count) {
    if (!this.badge) return;
    this.badge.hidden = !count;
    this.badge.textContent = count > 99 ? "99+" : String(count || "");
    if (count) this.button.setAttribute("data-attempts", String(count));
    else this.button.removeAttribute("data-attempts");
  }

  /** The alert: the attempts given (the new ones), or all of this user's when none is given. */
  async show(attempts = null, last = 0) {
    let items = attempts;
    if (!items) {
      try {
        const view = await this.client.request("/api/system/network-attempts");
        items = view?.attempts || [];
        last = view?.last || 0;
      } catch (_) {
        return;
      }
    }
    const fresh = Boolean(attempts);
    const { body, footer, close } = openDialog({
      title: fresh ? t("The model tried to reach the Internet") : t("Attempts to reach the Internet"),
      wide: true,
      onClose: () => { this.open = null; if (last) markSeen(last); this.paintBadge(0); },
    });
    this.open = close;
    body.classList.add("net-attempts-dialog");
    body.append(
      el("p.net-attempts-intro", {
        text: fresh
          ? t("The WEB button is red, so CarlEgid stopped it: nothing was sent. If you did not ask for this, the model may be acting on its own or may have been altered: check which model it was.")
          : t("Every attempt the red WEB button stopped, the newest last."),
      }),
      ...(items.length ? items.slice(-50).map(attemptCard) : [el("p", { text: t("No attempt so far.") })]),
    );
    if (fresh) {
      footer.append(el("button.secondary", { text: t("All attempts"), onclick: () => { close(); this.show(); } }));
    } else if (items.length) {
      footer.append(el("button.secondary", {
        text: t("Clear the list"),
        onclick: async () => {
          try { await this.client.request("/api/system/network-attempts", { method: "DELETE" }); } catch (_) { /* kept */ }
          close();
        },
      }));
    }
    footer.append(el("button.primary", { text: t("I understand"), onclick: () => close() }));
  }
}
