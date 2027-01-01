// @ts-check
/**
 * The Synthetic data page (UNS-5; the address #/data-builder): recipes of blocks that make a training dataset, a full
 * view in the main area in place of the chat like the Training page. Owner only. Its modules, its stylesheet
 * (css/data_builder_page.css) and its translations (i18n/pages/data_builder) load when it first opens.
 *
 *   Recipes   open one of the owner's or a shipped example, new, save (replacing only after a confirmation),
 *             delete (into CarlEgid's Trash), its YAML text to read or edit
 *   Editor    data_builder_editor.js: settings, the blocks in their order, the output mapping
 *   Validate  every problem, or the run order with what each block reads
 *   Preview   the first rows and the full run's estimate (nothing written but the block cache)
 *   Run       after a confirmation: the background job, its progress, stop / resume, the dataset it made and
 *             "Send to Training" (the Training page's dataset field filled with it); "Publish…" (FEAT-4) to a Hugging
 *             Face dataset repository, private by default, through the Model Hub's publish window
 *             (model_hub_publish.js, kind dataset: Check, the personal-data acknowledgement), shown only once the
 *             upload token is on and stored (GET /api/model-hub/token, asked once per opening and only when a run
 *             has made a dataset)
 *
 * Following the runs: GET /api/data-builder/runs every POLL_MS (once a second at most), only while a run is queued
 * or running and only while the page is visible; no poll at all otherwise.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { builderApi, seconds, sendToTraining } from "./data_builder_api.js";
import { recipeEditor } from "./data_builder_editor.js";
import { ACTIVE, previewView, reportView, runRows } from "./data_builder_results.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export const PAGE_ID = "data-builder-page";
export const OPEN_CLASS = "data-builder-page-open";
export const PAGE_HASH = /^#\/data-builder\/?$/;
const STYLE_ID = "data-builder-page-style";
const POLL_MS = 1000;
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-api-monitor, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-cache-cleanup, #open-team-channels, #open-metrics, #open-live-checks";

let active = null;           // the page shown: {close}
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/data_builder_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.data-builder-page#${PAGE_ID}`, { "aria-label": t("Synthetic data") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

/**
 * Opens the page (or keeps the one open). pollMs: the follow interval (tests shorten it).
 * @param {any} client @param {{onClose?: () => void, pollMs?: number}} [options]
 */
export async function openDataBuilderPage(client, { onClose, pollMs = POLL_MS } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("data_builder")]);
  let catalog;
  try { catalog = await builderApi.catalog(client); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    return null;
  }
  const resultBox = el("div.builder-results", {}, [el("p.builder-empty", { text: t("Validate the recipe, then preview a few rows before the full run") })]);
  const runsBox = el("div.builder-runs");
  const stale = () => resultBox.classList.add("stale");
  const editor = recipeEditor(catalog, stale);
  let lastPreview = null;
  let state = null;
  let timer = null;
  const failed = (error) => showToast(error.message, { error: true });
  let hubToken = null;         // FEAT-4: a promise of "the Hugging Face upload token is on and stored", asked once
  const tokenReady = () => (hubToken ||= client.request("/api/model-hub/token")
    .then((/** @type {any} */ token) => Boolean(token?.enabled && token?.stored), () => false));

  // ---------------------------------------------------------------- following the runs
  const schedule = () => {
    clearTimeout(timer);
    timer = null;
    if (active !== page || document.hidden || !(state?.active || (state?.runs || []).some((run) => ACTIVE.includes(run.status)))) return;
    timer = setTimeout(refresh, Math.max(pollMs, 1));
  };
  const refresh = async () => {
    try { state = await builderApi.runs(client); } catch (_) { schedule(); return; }
    const publishable = (state.runs || []).some((run) => run.dataset?.folder) && await tokenReady();
    runsBox.replaceChildren(...runRows(state.runs || [], publishable ? actions : { ...actions, publish: undefined }));
    schedule();
  };
  const onVisibility = () => { if (!document.hidden) refresh(); else { clearTimeout(timer); timer = null; } };

  // ---------------------------------------------------------------- recipes
  const picker = el("select.builder-input", { "aria-label": t("Open a recipe") }, [el("option", { value: "", text: t("Open a recipe") }),
    ...(catalog.recipes || []).map((item) => el("option", { value: `${item.example ? "example" : "own"}:${item.name}`,
      text: item.example ? t("{name} (example)", { name: item.name }) : item.name }))]);
  picker.addEventListener("change", async () => {
    const [kind, name] = picker.value.split(/:(.*)/s);
    if (!name) return;
    try { editor.load((await builderApi.read(client, name, kind === "example")).recipe); showResult(null); } catch (error) { failed(error); }
  });
  const save = async () => {
    const recipe = editor.value();
    if (!recipe.name) { showToast(t("Give the recipe a name first"), { error: true }); return; }
    try { await builderApi.save(client, recipe.name, recipe); } catch (error) {
      if (error.status !== 409) { failed(error); return; }
      if (!await confirmDialog(t("Replace the recipe?"), t("A recipe named {name} exists. Replace it with this one?", { name: recipe.name }),
        t("Replace"), true)) return;
      try { await builderApi.save(client, recipe.name, recipe, true); } catch (again) { failed(again); return; }
    }
    showToast(t("Recipe saved"));
  };
  const remove = async () => {
    const { name } = editor.value();
    if (!name || !await confirmDialog(t("Delete the recipe?"), t("{name} goes to the Trash, where it can be restored.", { name }), t("Delete"), true)) return;
    try { await builderApi.remove(client, name); showToast(t("Recipe moved to the Trash")); } catch (error) { failed(error); }
  };
  const yaml = el("textarea.builder-input.builder-code.builder-yaml", { rows: 16, spellcheck: false, "aria-label": t("The recipe as YAML") });
  const yamlBox = el("details.builder-yaml-box", {}, [el("summary", { text: t("The recipe as YAML") }), yaml,
    el("div.builder-buttons", {}, [el("button.button.small", { type: "button", text: t("Show the YAML of the editor"), onclick: async () => {
      try { yaml.value = (await builderApi.validate(client, { recipe: editor.value() })).text; } catch (error) { failed(error); }
    } }), el("button.button.small", { type: "button", text: t("Use this YAML"), onclick: async () => {
      try { const done = await builderApi.validate(client, { text: yaml.value }); editor.load(done.recipe); showResult(reportView(done.report)); editor.showReads(done.report); }
      catch (error) { failed(error); }
    } })])]);

  // ---------------------------------------------------------------- validate, preview, run
  const showResult = (node) => {
    resultBox.classList.remove("stale");
    resultBox.replaceChildren(node || el("p.builder-empty", { text: t("Validate the recipe, then preview a few rows before the full run") }));
  };
  const validate = async () => {
    try { const done = await builderApi.validate(client, { recipe: editor.value() }); showResult(reportView(done.report)); editor.showReads(done.report); return done.report.ok; }
    catch (error) { failed(error); return false; }
  };
  const rows = el("input.builder-input.builder-small", { type: "number", min: 1, max: 20, value: 5, "aria-label": t("Rows to preview") });
  const preview = async () => {
    showResult(el("p.builder-empty", { text: t("Making the preview rows...") }));
    try { lastPreview = await builderApi.preview(client, editor.value(), Number(rows.value || 5)); editor.showReads(lastPreview.report); showResult(previewView(lastPreview)); }
    catch (error) { showResult(el("p.builder-verdict.refused", { text: error.message })); }
  };
  const run = async () => {
    if (!await validate()) return;
    const estimate = lastPreview?.estimate;
    const message = estimate
      ? t("It makes {rows} rows in the background, always after the chat. The preview estimates about {tokens} tokens and {time}, {kept} % of the rows kept.",
        { rows: estimate.rows, tokens: estimate.tokens, time: seconds(estimate.seconds) || "?", kept: Math.round((estimate.kept_share || 0) * 100) })
      : t("It makes every row in the background, always after the chat. Preview it first to see an estimate.");
    if (!await confirmDialog(t("Start the full run?"), message, t("Start the run"))) return;
    try { await builderApi.run(client, editor.value()); showToast(t("Full run queued")); } catch (error) { failed(error); }
    refresh();
  };
  const actions = {
    stop: async (id) => { try { await builderApi.stop(client, id); } catch (error) { failed(error); } refresh(); },
    resume: async (id) => {
      if (!await confirmDialog(t("Resume this full run?"), t("{id} continues from its last row.", { id }), t("Resume the run"))) return;
      try { await builderApi.resume(client, id); } catch (error) { failed(error); }
      refresh();
    },
    train: async (folder) => { if (!await sendToTraining(folder)) showToast(t("The Training page did not open"), { error: true }); },
    publish: async (folder) => {
      const { openPublish, publishAssets, repoName } = await import("./model_hub_publish.js");
      await publishAssets();
      openPublish(client, { source: folder, kind: "dataset", name: repoName(String(folder).split(/[\\/]/).filter(Boolean).pop() || "dataset") });
    },
  };

  // ---------------------------------------------------------------- the page
  const section = (title, ...children) => el("section.builder-section", {}, [el("h2.builder-section-title", { text: title }), ...children]);
  root.replaceChildren(el("div.builder-page-inner", {}, [
    el("header.builder-page-header", {}, [
      el("button.builder-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.builder-page-title", { text: t("Synthetic data") })]),
    el("div.builder-buttons", {}, [picker,
      el("button.button.small", { type: "button", text: t("New recipe"), onclick: () => { editor.load(null); showResult(null); } }),
      el("button.button.small", { type: "button", text: t("Save the recipe"), onclick: save }),
      el("button.button.small", { type: "button", text: t("Delete the recipe"), onclick: remove })]),
    editor.element, yamlBox,
    section(t("Check and try"), el("div.builder-buttons", {}, [
      el("button.button", { type: "button", text: t("Validate"), onclick: validate }), rows,
      el("button.button", { type: "button", text: t("Preview rows"), onclick: preview }),
      el("button.button.primary", { type: "button", text: t("Run in full"), onclick: run })]), resultBox),
    section(t("Full runs"), runsBox),
  ]));
  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", onVisibility);
    document.removeEventListener("click", onClick, true);
    window.removeEventListener("hashchange", onHash);
    document.body.classList.remove(OPEN_CLASS);
    root.hidden = true;
    root.replaceChildren();
    onClose?.();
  };
  if (!watchingChats) {
    watchingChats = true;
    appState.on("currentConversationId", () => active?.close());
  }
  if (PAGE_HASH.test(location.hash)) window.dispatchEvent(new Event("hashchange"));   // a page open in its place closes
  document.addEventListener("visibilitychange", onVisibility);
  document.addEventListener("click", onClick, true);
  window.addEventListener("hashchange", onHash);
  root.hidden = false;
  document.body.classList.add(OPEN_CLASS);
  root.scrollTop = 0;
  refresh();
  return page;
}
