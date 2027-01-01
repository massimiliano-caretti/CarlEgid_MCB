/**
 * Cloud documents in the Documents panel (PC-4.5): a OneDrive or Google Drive folder, a SharePoint document library
 * or a Confluence space, copied to this computer, indexed and kept in sync.
 *
 * One dialog, three steps that read as one sentence ("Sync <what> from <service>, <how often>"): the four services as
 * cards that say at a glance whether their connector is ready (or what is missing, with the way to Settings >
 * Connectors), then what to copy, picked from the list the service gives (folders, libraries, spaces) or typed, then
 * how often. The summary at the bottom always says what will happen before the button does it.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

// Monogram and accent of each service (brand-neutral: no logo is copied)
const SERVICE_LOOK = {
  onedrive: ["OD", "od"], sharepoint: ["SP", "sp"], gdrive: ["GD", "gd"], confluence: ["CF", "cf"],
};
const SERVICE_NAMES = {
  onedrive: "OneDrive", sharepoint: "SharePoint", gdrive: "Google Drive", confluence: "Confluence",
};
const WHAT = {
  onedrive: mark("a folder of your OneDrive"), sharepoint: mark("a document library of a SharePoint site"),
  gdrive: mark("a folder of your Google Drive"), confluence: mark("a Confluence space"),
};
const WHOLE = { onedrive: mark("The whole OneDrive"), gdrive: mark("All of My Drive") };
const TYPED = {
  onedrive: mark("Folder path, e.g. Documents/Reports"), sharepoint: mark("Folder inside the library (optional)"),
  gdrive: mark("Folder id (the last part of the folder's address)"), confluence: mark("Space key, e.g. ENG"),
};
const EVERY = [[1, mark("every hour")], [6, mark("every 6 hours")], [24, mark("daily")], [168, mark("weekly")]];

/** What the Documents panel shows for a connector source: "Google Drive: Reports". */
export function connectorSourceName(source) {
  const remote = source.connector || {};
  const service = SERVICE_NAMES[remote.service] || remote.service;
  const where = remote.label || remote.location || (WHOLE[remote.service] ? t(WHOLE[remote.service]) : "");
  return where ? `${service}: ${where}` : service;
}

function cardState(row) {
  if (row.ready) return t("Ready");
  if (!row.enabled) return t("Turn on {connector} in Settings > Connectors", { connector: row.connector_label });
  const connector = row.connector_label;
  if (!row.credential) return t("{connector}: sign in first (Settings > Connectors)", { connector });
  return row.problem;
}

function serviceCard(row, chosen, onPick) {
  const [letters, tone] = SERVICE_LOOK[row.service] || ["?", ""];
  const state = cardState(row);
  return el(`button.cloud-card${chosen ? ".chosen" : ""}${row.ready ? "" : ".not-ready"}`, {
    type: "button", "aria-pressed": String(chosen), title: row.ready ? t(WHAT[row.service]) : state,
    onclick: () => onPick(row),
  }, [
    el(`span.cloud-mark.${tone}`, { text: letters, "aria-hidden": "true" }),
    el("span.cloud-card-name", { text: row.label }),
    el(`span.cloud-card-state${row.ready ? ".ready" : ""}`, { text: state }),
  ]);
}

/** The "Add cloud documents" dialog; onDone() after a source was added (its first sync starts at once). */
export async function openConnectorDialog(client, onDone) {
  const { body, footer, close } = openDialog({ title: t("Cloud documents"), wide: true });
  // (a translated text stays on one line: the catalogue extractor reads the literal)
  body.append(el("p.muted", {
    text: t("Choose what to copy to this computer: CarlEgid indexes it like a folder and keeps it in sync. It only reads: nothing is changed, moved or deleted on the service."),
  }));
  const steps = el("ol.cloud-steps");
  const cards = el("div.cloud-cards", { role: "group", "aria-label": t("Service") });
  const where = el("div.cloud-where");
  const summary = el("p.cloud-summary", { "aria-live": "polite" });
  const interval = el("select.profile-select", { "aria-label": t("Refresh interval") },
    EVERY.map(([hours, label]) => el("option", { value: String(hours), text: t(label), selected: hours === 6 })));
  const start = el("button.button.primary", { text: t("Start syncing"), disabled: true });
  const every = el("label.form-field.cloud-every", {}, [el("span", { text: t("Update") }), interval]);
  body.append(steps, cards, where, every, summary);
  footer.append(el("button.button", { text: t("Cancel"), onclick: () => close() }), start);

  const choice = { row: null, location: "", label: "", site: "", folder: "" };
  const render = () => {
    const ready = Boolean(choice.row?.ready);
    const done = [ready, ready && Boolean(choice.location || WHOLE[choice.row.service]), true];
    steps.replaceChildren(...[t("Service"), t("What to copy"), t("How often")].map((text, index) => {
      const current = !done[index] && (index === 0 || done[index - 1]);
      return el(`li${done[index] ? ".done" : ""}${current ? ".current" : ""}`, { text });
    }));
    start.disabled = !(done[0] && done[1]);
    if (!start.disabled) {
      const what = choice.label || choice.location || t(WHOLE[choice.row.service]);
      const often = interval.selectedOptions[0]?.textContent || "";
      summary.textContent = t("{what} from {service} will be copied here and indexed, then updated {often}.",
        { what, service: choice.row.label, often });
    } else summary.textContent = choice.row && !ready ? "" : t("Pick a service, then what to copy.");
  };
  interval.addEventListener("change", render);

  const pick = (value, label) => { choice.location = value; choice.label = label; render(); };
  const option = (value, label) => {
    const radio = el("input", { type: "radio", name: "cloud-where", checked: choice.location === value });
    radio.addEventListener("change", () => pick(value, label));
    return el("label.cloud-option", {}, [radio, el("span", { text: label })]);
  };
  const typed = (service) => {
    const field = el("input", { placeholder: t(TYPED[service]), "aria-label": t(TYPED[service]) });
    field.addEventListener("input", () => {
      if (service === "sharepoint") { choice.folder = field.value.trim(); render(); return; }
      pick(field.value.trim(), field.value.trim());
    });
    return el("label.form-field", {}, [field]);
  };
  const loadLocations = async (service, list, site = "") => {
    const asking = t("Asking {service}...", { service: choice.row.label });
    list.replaceChildren(el("p.muted", {}, [el("span.spinner"), ` ${asking}`]));
    try {
      const query = site ? `?site=${encodeURIComponent(site)}` : "";
      const { locations } = await client.request(`/api/knowledge/connectors/${service}/locations${query}`);
      const options = [...(WHOLE[service] ? [option("", t(WHOLE[service]))] : []),
        ...(locations || []).map((entry) => option(entry.id, entry.label))];
      const none = el("p.muted", { text: t("Nothing found: type it below.") });
      list.replaceChildren(...(options.length ? options : [none]));
    } catch (error) {
      list.replaceChildren(el("p.error-box", { text: error.message }));
    }
  };
  const showWhere = (row) => {
    where.replaceChildren();
    if (!row.ready) {
      where.append(el("p.muted", {
        text: t("This service needs its connector: turn it on and sign in under Settings > Connectors, then come back here."),
      }));
      return;
    }
    const list = el("div.cloud-options", { role: "radiogroup", "aria-label": t("What to copy") });
    where.append(el("h3", { text: t(WHAT[row.service]) }));
    if (row.service === "sharepoint") {
      const site = el("input", { placeholder: t("Site address, e.g. https://contoso.sharepoint.com/sites/Team"),
        "aria-label": t("SharePoint site") });
      const find = el("button.button.small", { text: t("Find its libraries"), onclick: () => {
        choice.site = site.value.trim();
        if (choice.site) loadLocations("sharepoint", list, choice.site);
      } });
      site.addEventListener("keydown", (event) => { if (event.key === "Enter") find.click(); });
      where.append(el("div.form-row", {}, [el("label.form-field", {}, [site]), find]), list, typed("sharepoint"));
      return;
    }
    where.append(list, el("p.muted", { text: t("Or type it:") }), typed(row.service));
    if (WHOLE[row.service]) pick("", t(WHOLE[row.service]));
    loadLocations(row.service, list);
  };

  let rows = [];
  const choose = (picked) => {
    Object.assign(choice, { row: picked, location: "", label: "", site: "", folder: "" });
    renderCards();
    showWhere(picked);
    render();
  };
  const renderCards = () => cards.replaceChildren(
    ...rows.map((row) => serviceCard(row, choice.row?.service === row.service, choose)));
  try {
    rows = (await client.request("/api/knowledge/connectors")).services || [];
  } catch (error) {
    cards.replaceChildren(el("p.error-box", { text: error.message }));
  }
  renderCards();
  render();

  start.addEventListener("click", async () => {
    start.disabled = true;
    try {
      await client.request("/api/knowledge/connector", { method: "POST", body: {
        service: choice.row.service, location: choice.location, site: choice.site, folder: choice.folder,
        label: choice.label || choice.location, refresh_hours: Number(interval.value) } });
      showToast(t("Syncing {service}: the documents appear as they are indexed", { service: choice.row.label }));
      close();
      onDone?.();
    } catch (error) {
      start.disabled = false;
      showToast(error.message, { error: true });
    }
  });
}
