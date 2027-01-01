/**
 * Nightly batch jobs (owner only): "process this folder tonight".
 *
 * A folder, a file pattern and what to do with each file (summarize, translate, extract data
 * or your own instruction). The job runs only in the idle window (default 01:00-06:00) and only
 * while CarlEgid is not answering anybody; it continues after a crash from the file it was at.
 * Progress appears in the Activity panel; a notification arrives at the end.
 * Writing into a folder of the computer needs the pre-approval given here; otherwise the
 * results stay in CarlEgid's own working folder (the report is also attached to a chat).
 */

import { mark, t } from "../i18n/index.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { showToast } from "./toast.js";

const BASE = "/api/batch-jobs";
const PRESET_LABELS = { summarize: mark("Summarize"), translate: mark("Translate"), extract: mark("Extract data"), custom: mark("Custom instruction") };
const STATUS_LABELS = { waiting: mark("waiting for the night"), running: mark("in progress"), done: mark("done"), error: mark("error"), cancelled: mark("cancelled") };

export async function renderBatchJobs(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Nightly batch jobs") }), section);

  const call = async (path, options) => {
    try { return await client.request(`${BASE}${path}`, options); }
    catch (error) { showToast(error.message, { error: true }); return null; }
  };

  const refresh = async () => {
    let data;
    try { data = await client.request(BASE); } catch (error) { section.replaceChildren(el("p.error-box", { text: error.message })); return; }
    clear(section);
    section.append(el("p.muted", { text: t("Process a whole folder while you sleep: CarlEgid works on one file at a time between {window}, only while nobody is using it, and continues after a restart from where it stopped.", { window: data.window }) }));
    for (const job of data.jobs) section.append(jobView(job));
    section.append(createForm());
  };

  const jobView = (job) => {
    const done = job.counts.done + job.counts.error + job.counts.skipped;
    const actions = [];
    if (job.status === "waiting" || job.status === "running") {
      actions.push(el("button.button.small", { text: t("Cancel"), onclick: async () => { if (await call(`/${job.id}/cancel`, { method: "POST" })) refresh(); } }));
    }
    if (job.counts.error) {
      actions.push(el("button.button.small", { text: t("Retry the failed files"), onclick: async () => { if (await call(`/${job.id}/retry`, { method: "POST" })) refresh(); } }));
    }
    actions.push(el("button.icon-button", { title: t("Remove"), "aria-label": t("Remove"), onclick: async () => { if (await call(`/${job.id}`, { method: "DELETE" })) refresh(); } }, [icon(ICONS.trash)]));
    return el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-item-name", { text: job.title }),
        el("span.memory-type", { text: t(STATUS_LABELS[job.status] || job.status) }),
        el("span.muted", { text: t("{done} of {total} files", { done, total: job.total }) }),
        el("div.memory-item-actions", {}, actions),
      ]),
      el("div.memory-item-description", { text: `${job.folder} (${job.pattern})` }),
      job.report_path ? el("div.memory-item-description", { text: t("Report: {path}", { path: job.report_path }) }) : null,
      job.error ? el("p.error-box", { text: job.error }) : null,
    ]);
  };

  const createForm = () => {
    const folder = el("input", { placeholder: t("Folder, e.g. ~/Documents/papers") });
    const pattern = el("input", { value: "*.pdf", placeholder: "*.pdf; *.docx" });
    const recursive = el("input", { type: "checkbox" });
    const preset = el("select", {}, Object.entries(PRESET_LABELS).map(([value, label]) => el("option", { value, text: t(label) })));
    const language = el("input", { placeholder: t("Target language, e.g. Italian") });
    const fields = el("input", { placeholder: t("Fields to extract, e.g. title, authors, year") });
    const instruction = el("textarea", { rows: 2, placeholder: t("Extra instructions (optional; required for a custom instruction)") });
    const mode = el("select", {}, [el("option", { value: "report", text: t("One combined report") }), el("option", { value: "folder", text: t("One result file per input file") })]);
    const output = el("input", { placeholder: t("Output folder (optional)") });
    const approve = el("input", { type: "checkbox" });
    const preview = el("p.muted");
    const updateFields = () => {
      language.hidden = preset.value !== "translate";
      fields.hidden = preset.value !== "extract";
    };
    preset.addEventListener("change", updateFields);
    updateFields();
    const values = () => ({
      folder: folder.value.trim(), pattern: pattern.value.trim() || "*", recursive: recursive.checked, preset: preset.value,
      language: language.value.trim(), fields: fields.value.trim(), instruction: instruction.value, output_mode: mode.value,
      output_folder: output.value.trim() || null, write_approved: approve.checked,
    });
    return el("div.form-grid", { style: "margin-top:10px" }, [
      el("label.form-field", {}, [t("Folder"), folder]),
      el("div.form-row", {}, [el("label.form-field", {}, [t("Files"), pattern]), el("label.checkbox-row", {}, [recursive, t("Include subfolders")])]),
      el("label.form-field", {}, [t("What to do with each file"), preset]), language, fields, instruction,
      el("label.form-field", {}, [t("Result"), mode]), output,
      el("label.checkbox-row", {}, [approve, t("I allow CarlEgid to write the results in the output folder tonight (without it they stay in CarlEgid's working folder)")]),
      preview,
      el("div.form-row", {}, [
        el("button.button.small", { text: t("Check the files"), onclick: async () => {
          const result = await call("/preview", { method: "POST", body: { folder: values().folder, pattern: values().pattern, recursive: values().recursive } });
          if (result) preview.textContent = t("{count} files selected", { count: result.count });
        } }),
        el("button.button.primary", { text: t("Process tonight"), onclick: async () => {
          if (await call("", { method: "POST", body: values() })) { showToast(t("Batch job scheduled for tonight")); refresh(); }
        } }),
      ]),
    ]);
  };

  await refresh();
}
