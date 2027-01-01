// @ts-check
/**
 * Settings > Users and network > Invite codes and phone set-up (UNS-22), the owner's. Loaded with its translations
 * (i18n/pages/invites) the first time the section opens: nothing at start-up.
 *
 *   GET  /api/invites                  the codes (never the code itself), who joined, the latest events, the LAN set-up
 *   POST /api/invites                  a new code: shown once, with the QR code of each LAN address carrying it
 *   POST /api/invites/{id}/revoke      the code stops working (it stays in the list)
 *   PUT  /api/invites/mode             who may create an account from the network: open | invite | closed
 *
 * A code never carries a role: whoever joins with it is an ordinary user, without access to the computer.
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { formatTime } from "../utils/dates.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { copyButton, phoneSetup, qrChooser } from "./invites_phone.js";

const BASE = "/api/invites";
const LIFETIMES = [[1, mark("1 hour")], [24, mark("1 day")], [24 * 7, mark("7 days")], [24 * 30, mark("30 days")],
  [24 * 90, mark("90 days")]];
const STATES = { active: mark("usable"), used: mark("used up"), expired: mark("expired"), revoked: mark("revoked") };

/** @param {HTMLElement} container @param {any} client */
export async function renderInvitesSection(container, client) {
  await loadPageCatalog("invites");
  const section = new InvitesSection(container, client);
  await section.load();
  return section;
}

class InvitesSection {
  /** @param {HTMLElement} container @param {any} client */
  constructor(container, client) {
    this.container = container;
    this.client = client;
    /** @type {any} */
    this.page = null;
    this.created = el("div.invite-created");
    this.body = el("div");
    container.append(el("p.muted", { text: t("An invite code lets one person, or a few, create their own account from the network. Whoever joins with a code is always an ordinary user: own chats and memory, no access to this computer.") }),
      this.created, this.body);
  }

  async load() {
    try { this.page = await this.client.request(BASE); }
    catch (error) { this.body.replaceChildren(el("p.error-box", { text: error.message })); return; }
    this.render();
  }

  render() {
    const page = this.page;
    const parts = [this.modeChoice(page.mode), this.newCodeForm(page.limits), this.codeList(page.invites),
      phoneSetup(page.lan, this.client), this.eventList(page.events)];
    this.body.replaceChildren(...parts.filter((part) => part !== null));
  }

  /** @param {string} mode */
  modeChoice(mode) {
    const options = [
      ["open", t("Open: anyone on the network can create an account (a code is optional)")],
      ["invite", t("Invite only: an account from the network needs one of your codes")],
      ["closed", t("Closed: only you create the accounts (codes do not work)")],
    ];
    const box = el("fieldset.invite-mode", {}, [el("legend", { text: t("Who may create an account from the network") })]);
    for (const [value, label] of options) {
      const radio = el("input", { type: "radio", name: "invite-mode", value, checked: mode === value });
      radio.addEventListener("change", () => this.setMode(value));
      box.append(el("label.form-row", {}, [radio, el("span", { text: label })]));
    }
    box.append(el("p.muted", { text: t("This computer is never affected, and signing in never needs a code. Saved in {file}.", { file: this.page.settings_file }) }));
    return box;
  }

  /** @param {string} mode */
  async setMode(mode) {
    try {
      this.page = await this.client.request(`${BASE}/mode`, { method: "PUT", body: { mode } });
      const network = appState.get("config")?.network;
      if (network) Object.assign(network, { remote_registration: mode !== "closed", registration_invites: mode === "invite" });
      showToast(t("Saved"));
    } catch (error) {
      showToast(error.message, { error: true });
    }
    this.render();
  }

  /** @param {any} limits */
  newCodeForm(limits) {
    const uses = el("input", { type: "number", min: "1", max: String(limits.max_uses || 100), value: "1", style: "width:6em" });
    const lasts = el("select", {}, LIFETIMES.filter(([hours]) => hours <= (limits.max_hours || 2160))
      .map(([hours, label]) => el("option", { value: String(hours), text: t(String(label)) })));
    lasts.value = String(24 * 7);                           // a week unless chosen otherwise
    const note = el("input", { maxlength: "120", placeholder: t("for whom (optional, only you see it)") });
    return el("div.memory-item.invite-new", {}, [
      el("h4", { text: t("New invite code") }),
      el("div.form-row", {}, [
        el("label.form-field", {}, [t("Accounts it can create"), uses]),
        el("label.form-field", {}, [t("Valid for"), lasts]),
        el("label.form-field", {}, [t("Note"), note]),
      ]),
      el("button.button.primary", {
        onclick: () => this.create({ max_uses: Number(uses.value) || 1, expires_in_hours: Number(lasts.value), note: note.value.trim() }),
      }, [icon(ICONS.plus), t("Make a code")]),
    ]);
  }

  /** @param {{max_uses: number, expires_in_hours: number, note: string}} body */
  async create(body) {
    let made;
    try { made = await this.client.request(BASE, { method: "POST", body }); }
    catch (error) { showToast(error.message, { error: true }); return; }
    this.created.replaceChildren(el("div.memory-item.invite-code", {}, [
      el("h4", { text: t("The new code") }),
      el("div.form-row", {}, [el("code", { text: made.code, style: "font-size:1.3em;letter-spacing:0.05em" }), copyButton(made.code)]),
      el("p.muted", { text: t("Shown only now: CarlEgid keeps only a fingerprint of it. Give it to the person, or let them scan the QR code below, which opens CarlEgid with the code filled in.") }),
      made.links.length ? qrChooser(made.links) : el("p.muted", { text: t("Network access is off, so there is no address to scan yet: the person types the code when signing up.") }),
    ]));
    await this.load();
  }

  /** @param {any[]} invites */
  codeList(invites) {
    const list = el("div.invite-list", {}, [el("h4", { text: t("Codes") })]);
    if (!invites.length) list.append(el("p.muted", { text: t("No codes yet.") }));
    for (const invite of invites) {
      const joined = invite.joined.map((/** @type {any} */ j) => `@${j.username || "?"}`).join(", ");
      list.append(el("div.memory-item", {}, [el("div.memory-item-header", {}, [
        el("code.memory-item-name", { text: invite.hint }),
        el("span", { text: invite.note || "" }),
        el("span.muted", { text: t("{uses} of {max} used", { uses: invite.uses, max: invite.max_uses }) }),
        el("span.muted", { text: invite.state === "active" ? t("until {when}", { when: formatTime(invite.expires_at) }) : t(/** @type {any} */ (STATES)[invite.state] || invite.state) }),
        joined ? el("span.muted", { text: t("joined: {names}", { names: joined }) }) : null,
        invite.state === "active" ? el("div.memory-item-actions", {}, [el("button.button.small.danger", {
          text: t("Revoke"), onclick: () => this.revoke(invite),
        })]) : null,
      ])]));
    }
    return list;
  }

  /** @param {any} invite */
  async revoke(invite) {
    if (!(await confirmDialog(t("Revoke the code"), t("The code {hint} stops working at once; the accounts already made with it stay.", { hint: invite.hint }), t("Revoke"), true))) return;
    try { await this.client.request(`${BASE}/${invite.id}/revoke`, { method: "POST" }); showToast(t("Code revoked")); }
    catch (error) { showToast(error.message, { error: true }); }
    await this.load();
  }

  /** @param {any[]} events */
  eventList(events) {
    if (!events.length) return null;
    const labels = { create: t("made"), revoke: t("revoked"), redeem: t("joined"), refused: t("wrong code"), mode: t("mode changed") };
    return el("details.invite-events", {}, [
      el("summary", { text: t("Latest events") }),
      ...events.map((event) => el("div.form-row", {}, [
        el("span.muted", { text: formatTime(event.created_at) }),
        el("span", { text: /** @type {any} */ (labels)[event.event] || event.event }),
        el("span.muted", { text: [event.summary, event.address].filter(Boolean).join(" · ") }),
      ])),
    ]);
  }
}
