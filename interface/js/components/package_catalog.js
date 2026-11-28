/**
 * Packages: the review of a package before installing it (shared by "Import a package" and the catalog) and the
 * catalog dialog, which browses the packages published in a git repository (engine/integrations/package_catalog.py).
 * Downloading a repository always needs the owner's explicit confirmation; installing is the usual review +
 * selection, and nothing in a package runs at install.
 */

import { t, tEngine } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

/** Appends the review of a package (needs, items, contents) to `container`; fills `boxes` with the item checkboxes. */
export function renderPackageReview(container, data, boxes) {
  container.append(el("h4", { text: data.name }), data.description ? el("p.muted", { text: data.description }) : null);
  const needs = data.requires.detected;
  const labels = { tools: t("Tools"), mcp_servers: t("MCP servers"), files: t("Files"), permissions: t("Permissions"), network: t("Network") };
  for (const [key, values] of Object.entries(needs)) {
    if (values.length) container.append(el("div.memory-item-meta", { text: `${labels[key] || key}: ${values.map((value) => t(value)).join("; ")}` }));
  }
  if (Object.keys(data.requires.undeclared).length) {
    container.append(el("p.error-box", { text: t("The package needs more than its manifest declares: check the items below.") }));
  }
  for (const item of data.items) {
    const box = el("input", { type: "checkbox", checked: item.installable, disabled: !item.installable });
    boxes.push({ box, kind: item.kind, name: item.name });
    container.append(el("div.memory-item", {}, [
      el("label.form-row", {}, [box, el("strong", { text: `${item.kind}/${item.name}` }), el("span.muted", { text: item.description || "" })]),
      item.target ? el("div.memory-item-meta", { text: `${t("Installed in")}: ${item.target}` }) : null,
      item.conflict ? el("p.error-box", { text: t("Already exists: it will not be replaced") }) : null,
      ...item.problems.map((problem) => el("p.error-box", { text: problem })),
      el("details", {}, [el("summary", { text: t("Content") }), el("pre.code-block", { text: item.content + (item.truncated ? "\n…" : "") })]),
    ]));
  }
}

/** "Browse a repository": URL (or a listed source) -> explicit confirmation -> packages -> review -> install. */
export async function openPackageCatalog(client) {
  const { close, body, footer } = openDialog({ title: t("Package catalog") });
  const url = el("input", { type: "url", placeholder: "https://github.com/owner/repository.git" });
  const sources = el("select", {}, [el("option", { value: "", text: t("Repositories in the settings") })]);
  const results = el("div");
  sources.addEventListener("change", () => { if (sources.value) url.value = sources.value; });
  try {
    const listed = await client.request("/api/packages/catalog/sources");
    listed.sources.forEach((source) => sources.append(el("option", { value: source, text: source })));
  } catch (error) { /* the list is a convenience */ }
  let reviewId = null;
  const boxes = [];
  const install = el("button.button.primary", { text: t("Install the selected items"), disabled: true, onclick: async () => {
    const chosen = boxes.filter((entry) => entry.box.checked).map(({ kind, name }) => ({ kind, name }));
    try {
      const result = await client.installPackage(reviewId, chosen);
      showToast(t("Installed: {count}", { count: result.installed.length }));
      result.skipped.forEach((item) => showToast(`${item.kind}/${item.name}: ${item.reason}`, { error: true }));
      close();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  } });
  const review = async (browseId, path) => {
    clear(results);
    boxes.length = 0;
    install.disabled = true;
    let data;
    try {
      data = await client.request("/api/packages/catalog/review", { method: "POST", body: { browse_id: browseId, path } });
    } catch (error) { results.append(el("p.error-box", { text: error.message })); return; }
    reviewId = data.review_id;
    renderPackageReview(results, data, boxes);
    install.disabled = !boxes.some((entry) => !entry.box.disabled);
  };
  const browse = async () => {
    const address = url.value.trim();
    if (!address) return;
    const confirmed = await confirmDialog(t("Download the repository?"),
      t("Download {url} to list its packages? Nothing in the repository is run; you review every item before installing.", { url: address }),
      t("Download"));
    if (!confirmed) return;
    clear(results);
    results.append(el("p.muted", { text: t("Downloading…") }));
    let listing;
    try {
      listing = await client.request("/api/packages/catalog/browse", { method: "POST", body: { url: address, confirmed: true } });
    } catch (error) { clear(results); results.append(el("p.error-box", { text: error.message })); return; }
    clear(results);
    if (!listing.packages.length) results.append(el("p.muted", { text: t("No package in this repository.") }));
    for (const item of listing.packages) {
      results.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: item.name || item.path }),
          el("div.memory-item-actions", {}, [item.error ? null
            : el("button.button.small", { text: t("Review"), onclick: () => review(listing.browse_id, item.path) })]),
        ]),
        el("div.memory-item-description", { text: item.description || item.path }),
        item.items.length ? el("div.memory-item-meta", { text: item.items.map((entry) => `${entry.kind}/${entry.name}`).join(", ") }) : null,
        item.error ? el("p.error-box", { text: tEngine(item.error, item.error_key, item.error_params) }) : null,
      ]));
    }
  };
  body.append(el("p.muted", { text: t("Packages published in a git repository (https). The repository is downloaded only after you confirm, and nothing in it is run.") }),
    el("div.form-row", {}, [url, el("button.button", { text: t("Browse"), onclick: browse })]), sources, results);
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), install);
}
