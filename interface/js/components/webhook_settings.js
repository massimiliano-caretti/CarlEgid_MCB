/**
 * Settings > Integrations > Webhooks (owner only): the endpoints CarlEgid may call, signed, at the end of an
 * automation (engine/integrations/webhooks.py). Off until integrations.webhooks.enabled is true; each automation
 * opts in to the endpoints it wants in its dialog. A local-network address (n8n, Home Assistant) must be allowed
 * explicitly per endpoint. The signing secret is shown once (and after a rotation).
 */

import { t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { askConfirm } from "./dialog.js";

const BASE = "/api/webhooks";

export async function renderWebhookSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Webhooks") }),
    el("p.muted", { text: t("At the end of an automation CarlEgid can send a signed event (X-CarlEgid-Signature: HMAC-SHA256 of \"timestamp.body\", with X-CarlEgid-Timestamp) to n8n, Home Assistant or your server. No secrets are sent; the report only if you allow it.") }),
    section);

  const showSecret = (secret) => {
    const field = el("input", { type: "text", readonly: true, value: secret, style: "width:100%;font-family:monospace" });
    section.append(el("div.form-row", {}, [
      field,
      el("button.button.small", { text: t("Copy"), onclick: async () => { await copyToClipboard(secret); showToast(t("Secret copied")); } }),
    ]), el("p.muted", { text: t("The signing secret is shown only now: paste it in the receiver to verify the signature.") }));
    field.select();
  };

  const action = (label, handler, danger = false) => el(danger ? "button.button.small.danger" : "button.button.small", {
    text: label,
    onclick: async () => { try { await handler(); } catch (error) { showToast(error.message, { error: true }); } },
  });

  const refresh = async (secret = null) => {
    clear(section);
    let listing;
    try { listing = await client.request(BASE); } catch (error) { section.append(el("p.error-box", { text: error.message })); return; }
    if (!listing.enabled) section.append(el("p.muted", { text: t("Webhooks are turned off: nothing is sent until integrations.webhooks.enabled is true.") }));
    if (secret) showSecret(secret);
    for (const endpoint of listing.endpoints) {
      const notes = [endpoint.allow_lan ? t("local network allowed") : t("public addresses only")];
      if (endpoint.include_report) notes.push(t("report included"));
      if (endpoint.last_status) notes.push(t("last: {status}", { status: endpoint.last_status }));
      section.append(el("div.memory-item", {}, [
        el("div", {}, [el("strong", { text: `${endpoint.name} ` }), el("code", { text: endpoint.url }),
          el("div.muted", { text: notes.join(" · ") })]),
        el("div.memory-item-actions", {}, [
          listing.enabled ? action(t("Send a test"), async () => {
            const { status } = await client.request(`${BASE}/${endpoint.id}/test`, { method: "POST" });
            showToast(status);
            refresh();
          }) : null,
          action(t("New secret"), async () => {
            if (!(await askConfirm(t("The receiver will refuse the events until you paste the new secret. Continue?")))) return;
            refresh((await client.request(`${BASE}/${endpoint.id}/rotate`, { method: "POST" })).secret);
          }),
          action(t("Remove"), async () => { await client.request(`${BASE}/${endpoint.id}`, { method: "DELETE" }); refresh(); }, true),
        ]),
      ]));
    }
    const name = el("input", { placeholder: t("Name (e.g. n8n)") });
    const url = el("input", { placeholder: "https://..." });
    const lan = el("input", { type: "checkbox" });
    const report = el("input", { type: "checkbox" });
    section.append(el("div.form-grid", { style: "margin-top:8px" }, [
      el("label.form-field", {}, [t("Name"), name]),
      el("label.form-field", {}, [t("Address"), url]),
      el("label.weekday", {}, [lan, t("Allow a local-network address (n8n, Home Assistant on your network)")]),
      el("label.weekday", {}, [report, t("Include the report of the run (secrets masked)")]),
      el("div.form-row", {}, [action(t("Add the webhook"), async () => {
        const created = await client.request(BASE, { method: "POST", body: {
          name: name.value.trim(), url: url.value.trim(), allow_lan: lan.checked, include_report: report.checked,
        } });
        refresh(created.secret);
      })]),
    ]));
  };
  await refresh();
}
