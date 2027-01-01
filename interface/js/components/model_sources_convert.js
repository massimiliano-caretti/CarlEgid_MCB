/**
 * The model menu's "Convert..." for a Hugging Face folder (UNS-27, model_folders.scan on): a dialog with the plan
 * and its consent (model_sources_plan.js). Loaded on first use only.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { renderPlan } from "./model_sources_plan.js";

/** name: the menu entry ("<folder>:hf"); onStarted: after the conversion starts. */
export async function openConversionDialog(client, name, onStarted) {
  await loadPageCatalog("model_sources");
  const view = await client.request("/api/models/folders");
  const folder = (view.folders || []).find((item) => `${item.name.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "")}:hf` === name);
  const { body, footer, close } = openDialog({ title: t("Convert {name}", { name }), wide: true });
  if (!folder) { body.append(el("p.error-box", { text: t("Model folder not found: {name}", { name }) })); return; }
  const box = el("div");
  body.append(box);
  footer.append(el("button.button", { text: t("Close"), onclick: () => close() }));
  await renderPlan(box, client, folder.name, { types: view.types, type: view.default_type,
    route: view.tools?.converter ? "gguf" : "ollama", onStarted: (job) => { close(); onStarted?.(job); } });
}
