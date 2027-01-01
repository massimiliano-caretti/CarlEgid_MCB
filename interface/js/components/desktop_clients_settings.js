// @ts-check
/**
 * Settings: "Desktop clients" (DESK-14; desktop_agent.client_interface inside desktop_agent.enabled, the owner at this
 * computer: config.desktop_clients). The programs of THIS computer (an MCP client through `carlegid desktop mcp`, an
 * editor through `/desktop` in `carlegid acp`, a script) that may use ONE chat's desktop session with their own token
 * and only the scopes ticked here (observe and status by default). The token is shown once (the engine keeps its
 * digest); unticking a scope or revoking takes effect at the next request. No client ever approves a card, resumes a
 * pause, turns Desktop on or picks the mode, whatever is ticked: that stays in the chat's top bar.
 *
 *  renderDesktopClientsSettings(place, client)   fills `place` (mounted by settings_panel.js when Settings opens)
 */

import { mark, t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { askConfirm } from "./dialog.js";

const BASE = "/api/system/desktop-agent/clients";
const SCOPE_LABELS = {
  observe: mark("See the screen"),
  status: mark("Status"),
  locate: mark("Find elements"),
  verify: mark("Check what is shown"),
  history: mark("History"),
  annotate: mark("Point at elements"),
  act: mark("Act: clicks, typing, keys"),
};
const when = (/** @type {number|null|undefined} */ seconds) => (seconds ? new Date(seconds * 1000).toLocaleString() : "");

/** The scope boxes; onChange(scopes) after each tick. @param {string[]} all @param {string[]} ticked @param {(scopes: string[]) => void} [onChange] */
function scopeBoxes(all, ticked, onChange) {
  const boxes = all.map((scope) => el("input", { type: "checkbox", value: scope, checked: ticked.includes(scope) }));
  const read = () => boxes.filter((box) => box.checked).map((box) => box.value);
  if (onChange) boxes.forEach((box) => box.addEventListener("change", () => onChange(read())));
  const row = el("div.desktop-client-scopes", { role: "group", "aria-label": t("Scope") }, all.map((scope, index) =>
    el("label.desktop-client-scope", { "data-scope": scope }, [boxes[index], el("span", { text: t(SCOPE_LABELS[scope] || scope) })])));
  return { row, read };
}

/** @param {HTMLElement} place @param {any} client */
export function renderDesktopClientsSettings(place, client) {
  const section = el("div.desktop-clients", { "aria-busy": "true" });
  place.append(el("h3", { text: t("Desktop clients") }),
    el("p.muted", { text: t("Programs of this computer (an MCP client, an editor, a script) that may use one chat's desktop with their own token and only the scopes you tick. No client ever approves a risky step, resumes a pause or changes the mode.") }),
    section);

  /** @param {string} token */
  const showToken = (token) => {
    const field = el("input", { type: "text", readonly: true, value: token, style: "width:100%;font-family:monospace" });
    section.append(el("div.form-row", {}, [field,
      el("button.button.small", { text: t("Copy"), onclick: async () => { await copyToClipboard(token); showToast(t("Copied")); } })]),
    el("p.muted", { text: t("The token is shown only now: give it to the program as CARLEGID_DESKTOP_TOKEN.") }));
    field.select();
  };

  /** @param {any} state @param {any[]} chats */
  const createForm = (state, chats) => {
    const name = el("input", { placeholder: t("Name") });
    const chat = el("select", {}, chats.slice(0, 50).map((item) => el("option", { value: item.id, text: item.title || item.id })));
    const scopes = scopeBoxes(state.scopes, state.default_scopes);
    return el("div.form-grid", { style: "margin-top:8px" }, [
      el("label.form-field", {}, [t("Name"), name]),
      el("label.form-field", {}, [t("Chat"), chat]),
      scopes.row,
      el("div.form-row", {}, [el("button.button", { text: t("Create a client"), disabled: !chats.length, onclick: async () => {
        try {
          const created = await client.request(BASE, { method: "POST", body: { name: name.value.trim(), conversation_id: chat.value, scopes: scopes.read() } });
          refresh(created.token);
        } catch (error) { showToast(error.message, { error: true }); }
      } })]),
    ]);
  };

  /** @param {any} state @param {any} item */
  const clientRow = (state, item) => {
    const scopes = scopeBoxes(state.scopes, item.scopes, async (ticked) => {
      try { await client.request(`${BASE}/${item.id}`, { method: "PUT", body: { scopes: ticked } }); showToast(t("Saved")); }
      catch (error) { showToast(error.message, { error: true }); }
    });
    return el("div.memory-item.desktop-client", { "data-client": item.id }, [
      el("div", {}, [el("strong", { text: `${item.name} ` }), el("code", { text: item.chat_id }),
        el("div.muted", { text: item.last_used ? t("last used {date}", { date: when(item.last_used) }) : t("never used yet") }),
        scopes.row]),
      el("button.button.small.danger", { text: t("Revoke"), onclick: async () => {
        if (!(await askConfirm(t("The programs that use this key will stop working at once. Continue?"), { label: t("Revoke"), danger: true }))) return;
        try { await client.request(`${BASE}/${item.id}`, { method: "DELETE" }); refresh(); }
        catch (error) { showToast(error.message, { error: true }); }
      } }),
    ]);
  };

  const refresh = async (/** @type {string|null} */ token = null) => {
    let state, chats;
    try {
      [state, chats] = await Promise.all([client.request(BASE), client.conversations()]);
    } catch (error) {
      section.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    } finally { section.removeAttribute("aria-busy"); }
    clear(section);
    if (token) showToken(token);
    if (!state.clients.length) section.append(el("p.muted", { text: t("No desktop client yet.") }));
    for (const item of state.clients) section.append(clientRow(state, item));
    section.append(createForm(state, Array.isArray(chats) ? chats : (chats?.conversations || [])));
    if (state.log?.length) {
      section.append(el("details.desktop-client-log", {}, [el("summary", { text: t("Latest requests of the clients") }),
        el("ul", {}, state.log.slice().reverse().map((/** @type {any} */ line) => el("li", {
          text: `${when(line.t)} · ${line.name || line.peer || "?"} · ${line.command} · ${line.outcome}${line.why ? ` (${line.why})` : ""}` })))]));
    }
  };
  refresh();
  return place;
}
