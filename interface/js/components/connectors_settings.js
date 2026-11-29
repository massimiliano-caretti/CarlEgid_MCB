/**
 * Settings > Native connectors (owner only; engine/api/routes/integrations/connectors.py, docs/CONNECTORS.md): every
 * entry of the catalogue grouped by area, each with its state (on / off / planned, read-only, trusted reads) and where
 * its secret comes from (saved / environment variable / none: never the value). "Edit" opens the connector's
 * dialog (connectors_dialog.js). "Import from OpenAPI…" (openapi_import_dialog.js, loaded on the click) adds a
 * connector from a service's specification; an imported one can be removed. Below, the archived entries of the MCP
 * catalogue with the one to use instead.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { openConnectorDialog } from "./connectors_dialog.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const GROUP_LABELS = {
  documents: mark("Documents and knowledge"), work: mark("Work and projects"),
  infra: mark("Development and infrastructure"), databases: mark("Databases"), science: mark("Science and ML"),
  automation: mark("Design and automation"), commerce: mark("CRM and commerce"),
  imported: mark("Imported from OpenAPI"),
};

/** The short state of a connector, as the list shows it. */
export function connectorState(row) {
  const parts = [];
  if (row.status !== "native") parts.push(t("planned"));
  else parts.push(row.enabled ? t("on") : t("off"));
  if (row.enabled && row.problem) parts.push(t("not used: {reason}", { reason: row.problem }));
  if (row.read_only || (row.has_writes && !row.writes)) parts.push(t("read-only"));
  if (row.writes) parts.push(t("writes asked one by one"));
  if (row.permission === "auto") parts.push(t("trusted reads"));
  if (row.needs_secret) {
    parts.push(row.secret === "env" ? t("secret from {variable}", { variable: row.secret_env })
      : row.secret === "file" ? t("secret saved") : t("no secret"));
  }
  return parts.join(" · ");
}

function connectorItem(row, client, redraw, reload) {
  const remove = async () => {
    if (!await confirmDialog(t("Remove {name}?", { name: row.label }), t("Its tool, its settings and its saved secret are removed. You can import it again."), t("Remove"))) return;
    try { await client.request(`/api/connectors/openapi/${encodeURIComponent(row.name)}`, { method: "DELETE" }); } catch (error) { showToast(error.message, { error: true }); }
    reload();
  };
  return el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [
      el("span.memory-item-name", { text: row.label }),
      el("span.memory-type", { text: row.status !== "native" ? t("planned") : row.enabled ? t("on") : t("off") }),
      row.status === "native" ? el("button.button.small", { text: t("Edit"),
        onclick: () => openConnectorDialog(row, client, redraw) }) : null,
      row.group === "imported" ? el("button.button.small", { text: t("Remove"), onclick: remove }) : null,
    ]),
    el("div.memory-item-description", { text: row.summary }),
    el("div.memory-item-meta", { text: connectorState(row) }),
  ]);
}

/** Renders the section into `body` (the list is fetched once, then redrawn from each answer). */
export async function renderNativeConnectors(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Native connectors") }),
    el("p.muted", { text: t("CarlEgid's own clients of your services. Each one is off until you turn it on and read-only unless you allow its writes; every write asks you first. A secret is written to a protected file and never shown again.") }),
    section);
  let view;
  const draw = () => {
    clear(section);
    for (const group of view.groups) {
      const rows = view.connectors.filter((row) => row.group === group);
      if (!rows.length) continue;
      const on = rows.filter((row) => row.enabled).length;
      section.append(el("details", { open: on > 0 }, [
        el("summary", { text: `${t(GROUP_LABELS[group] || group)} · ${t("{on} on of {total}", { on, total: rows.length })}` }),
        ...rows.map((row) => connectorItem(row, client, redraw, load)),
      ]));
    }
    section.append(el("div.training-buttons", {}, [el("button.button", { type: "button", text: t("Import from OpenAPI…"),
      title: t("Tools from the OpenAPI specification of a service: you choose the operations"),
      onclick: async () => (await import("./openapi_import_dialog.js")).openOpenApiImport(client, () => load()) })]));
    if (view.archived_mcp.length) {
      section.append(el("h4", { text: t("Archived MCP catalogue entries") }),
        ...view.archived_mcp.map((entry) => el("p.muted", {
          text: t("{name}: no longer maintained, use {other} instead", { name: entry.name, other: entry.replaced_by_name }) })));
    }
  };
  /** One connector's new state (the answer of a change): its row replaced, the list redrawn. */
  const redraw = (row) => {
    view.connectors = view.connectors.map((item) => (item.name === row.name ? row : item));
    draw();
  };
  const load = async () => {
    try {
      view = await client.request("/api/connectors");
    } catch (error) {
      clear(section);
      section.append(el("p.error-box", { text: error.message }));
      return;
    }
    draw();
  };
  await load();
}
