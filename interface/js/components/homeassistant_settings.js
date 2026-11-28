/**
 * Settings > Integrations > Home Assistant (owner only): the address of the Home Assistant server, its long-lived
 * access token (saved as a secret, never shown again) and the network users the owner opens the Home Assistant agent
 * to, each with the areas / entities they may use (engine/api/routes/devices/homeassistant.py). Nothing is contacted until
 * the address and the token are set; "Test" contacts the server once.
 */

import { t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/homeassistant";

const list = (text) => text.split(",").map((item) => item.trim()).filter(Boolean);

export async function renderHomeAssistantSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Home Assistant") }),
    el("p.muted", { text: t("The Home Assistant agent controls and explains your smart home through your own Home Assistant server, on your network. Locks, alarms, garage doors, gates, heaters and valves always ask you first.") }),
    section);

  const action = (label, handler, danger = false) => el(danger ? "button.button.small.danger" : "button.button.small", {
    text: label,
    onclick: async () => { try { await handler(); } catch (error) { showToast(error.message, { error: true }); } },
  });

  const refresh = async () => {
    clear(section);
    let state;
    try { state = await client.request(BASE); } catch (error) { section.append(el("p.error-box", { text: error.message })); return; }
    const url = el("input", { placeholder: "http://homeassistant.local:8123", value: state.url || "" });
    const verify = el("input", { type: "checkbox", checked: state.verify_tls });
    const token = el("input", { type: "password", autocomplete: "off",
      placeholder: state.token_set ? t("Token saved: paste a new one to replace it") : t("Long-lived access token") });
    const notes = [state.token_set ? t("token saved ({source})", { source: state.token_source || "" }) : t("no token yet")];
    if (state.url) notes.push(state.local ? t("local network address") : t("remote address: used only after your OK in a chat"));
    section.append(el("div.form-grid", {}, [
      el("label.form-field", {}, [t("Address"), url]),
      el("label.weekday", {}, [verify, t("Check the https certificate")]),
      el("label.form-field", {}, [t("Access token (Home Assistant > your profile > Security)"), token]),
      el("p.muted", { text: notes.join(" · ") }),
      el("div.form-row", {}, [
        action(t("Save"), async () => {
          await client.request(BASE, { method: "PUT", body: { url: url.value.trim(), verify_tls: verify.checked } });
          if (token.value.trim()) await client.request(`${BASE}/token`, { method: "PUT", body: { token: token.value.trim() } });
          showToast(t("Saved"));
          refresh();
        }),
        action(t("Test"), async () => {
          const result = await client.request(`${BASE}/test`, { method: "POST" });
          showToast(result.ok ? t("Connected: Home Assistant {version}", { version: result.version || "?" }) : result.error,
            { error: !result.ok });
        }),
        state.token_source === "file" ? action(t("Remove the token"), async () => {
          await client.request(`${BASE}/token`, { method: "DELETE" });
          refresh();
        }, true) : null,
      ]),
    ]));

    // Network users: the agent is the owner's only, unless opened here to a user with areas / entities
    let users = [];
    try { users = await client.request("/api/auth/users"); } catch { users = []; }
    const others = users.filter((user) => user.role !== "admin");
    section.append(el("h4", { text: t("Network users") }),
      el("p.muted", { text: t("Only you can use the Home Assistant agent. Open it to a network user by listing the areas or entities they may see; leave both empty to keep it closed.") }));
    const rows = [];
    for (const user of others) {
      const current = state.network_users[user.id] || { areas: [], entities: [], control: true };
      const areas = el("input", { placeholder: t("areas, comma separated"), value: current.areas.join(", ") });
      const entities = el("input", { placeholder: t("entity ids, comma separated"), value: current.entities.join(", ") });
      const control = el("input", { type: "checkbox", checked: current.control });
      rows.push({ user, areas, entities, control });
      section.append(el("div.form-grid", {}, [
        el("strong", { text: user.display_name || user.username }),
        el("label.form-field", {}, [t("Areas"), areas]),
        el("label.form-field", {}, [t("Entities"), entities]),
        el("label.weekday", {}, [control, t("May control them (otherwise read only)")]),
      ]));
    }
    if (!others.length) section.append(el("p.muted", { text: t("No network users yet.") }));
    else section.append(el("div.form-row", {}, [action(t("Save the network users"), async () => {
      const networkUsers = {};
      for (const row of rows) {
        const areas = list(row.areas.value);
        const entities = list(row.entities.value);
        if (areas.length || entities.length) networkUsers[row.user.id] = { areas, entities, control: row.control.checked };
      }
      await client.request(BASE, { method: "PUT", body: { network_users: networkUsers } });
      showToast(t("Saved"));
      refresh();
    })]));
  };
  await refresh();
}
