/**
 * Settings > Integrations > API keys: the user's own keys for the client-compatible API (/v1) and the
 * automation trigger (engine/security/auth/api_keys.py). A key is shown only once, when it is created (the engine keeps
 * only its hash); the list shows its prefix, scope, expiry and last use, with one-click revoke.
 * The single key of settings.yaml (integrations.openai_api.api_key) keeps working as before.
 */

import { mark, t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { askConfirm } from "./dialog.js";

const BASE = "/api/api-keys";
const SCOPE_LABELS = {
  full: mark("Everything I can do (the agent with my rights)"),
  chat: mark("Chat only (the local models, not the agent)"),
  no_tools: mark("Agent without tools"),
  read_only: mark("Agent with read-only tools"),
  project: mark("Only one project (the agent, not the local models)"),
  collection: mark("Only one document collection (the agent, not the local models)"),
  trigger: mark("Only start one automation"),
};
const TARGET_SCOPES = ["project", "collection", "trigger"];
const EXPIRY_CHOICES = [["", mark("Never expires")], ["7", mark("7 days")], ["30", mark("30 days")],
  ["90", mark("90 days")], ["365", mark("1 year")]];

function when(value) {
  return value ? new Date(value).toLocaleString() : "";
}

export async function renderApiKeysSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("API keys") }),
    el("p.muted", { text: t("Keys for programs that use CarlEgid through its OpenAI-compatible API (Continue, Cline, Codex, scripts) or start an automation (n8n, Home Assistant). Each key acts as you, limited to its scope; it is shown only once.") }),
    section);

  const showKey = (key) => {
    const field = el("input", { type: "text", readonly: true, value: key, style: "width:100%;font-family:monospace" });
    section.append(el("div.form-row", {}, [
      field,
      el("button.button.small", { text: t("Copy"), onclick: async () => { await copyToClipboard(key); showToast(t("Key copied")); } }),
    ]), el("p.muted", { text: t("The key is shown only now: copy it into the program that will use it.") }));
    field.select();
  };

  const createForm = (targets) => {
    const name = el("input", { placeholder: t("Name (e.g. laptop, n8n)") });
    const scope = el("select", {}, Object.entries(SCOPE_LABELS).map(([value, label]) => el("option", { value, text: t(label) })));
    const target = el("select");
    const targetField = el("label.form-field", { hidden: true }, [t("Applies to"), target]);
    const expiry = el("select", {}, EXPIRY_CHOICES.map(([value, label]) => el("option", { value, text: t(label) })));
    const updateTarget = () => {
      const needed = TARGET_SCOPES.includes(scope.value);
      targetField.hidden = !needed;
      clear(target);
      if (!needed) return;
      const items = targets[scope.value] || [];
      if (!items.length) target.append(el("option", { value: "", text: t("Nothing available") }));
      for (const item of items) {
        const off = scope.value === "trigger" && !item.inbound_trigger ? ` (${t("trigger off")})` : "";
        target.append(el("option", { value: item.id, text: `${item.name}${off}` }));
      }
    };
    scope.addEventListener("change", updateTarget);
    updateTarget();
    return el("div.form-grid", { style: "margin-top:8px" }, [
      el("label.form-field", {}, [t("Name"), name]),
      el("label.form-field", {}, [t("Scope"), scope]),
      targetField,
      el("label.form-field", {}, [t("Expiry"), expiry]),
      el("div.form-row", {}, [el("button.button", {
        text: t("Create a key"),
        onclick: async () => {
          try {
            const created = await client.request(BASE, { method: "POST", body: {
              name: name.value.trim(), scope: scope.value, target: TARGET_SCOPES.includes(scope.value) ? target.value : null,
              expires_in_days: expiry.value ? Number(expiry.value) : null,
            } });
            refresh(created.key);
          } catch (error) { showToast(error.message, { error: true }); }
        },
      })]),
    ]);
  };

  const refresh = async (newKey = null) => {
    clear(section);
    let listing;
    let targets;
    try {
      [listing, targets] = await Promise.all([client.request(BASE), client.request(`${BASE}/targets`)]);
    } catch (error) {
      section.append(el("p.error-box", { text: error.message }));
      return;
    }
    if (newKey) showKey(newKey);
    if (!listing.keys.length) section.append(el("p.muted", { text: t("No API key yet.") }));
    for (const key of listing.keys) {
      const details = [t(SCOPE_LABELS[key.scope] || key.scope)];
      details.push(key.expires_at ? (key.expired ? t("expired") : t("expires {date}", { date: when(key.expires_at) })) : t("never expires"));
      details.push(key.last_used ? t("last used {date}", { date: when(key.last_used) }) : t("never used yet"));
      section.append(el("div.memory-item", {}, [
        el("div", {}, [el("strong", { text: `${key.name} ` }), el("code", { text: `${key.prefix}…` }),
          el("div.muted", { text: details.join(" · ") })]),
        el("button.button.small.danger", {
          text: t("Revoke"),
          onclick: async () => {
            if (!(await askConfirm(t("The programs that use this key will stop working at once. Continue?"), { label: t("Revoke"), danger: true }))) return;
            try { await client.request(`${BASE}/${key.id}`, { method: "DELETE" }); refresh(); }
            catch (error) { showToast(error.message, { error: true }); }
          },
        }),
      ]));
    }
    section.append(createForm(targets));
  };
  await refresh();
}
