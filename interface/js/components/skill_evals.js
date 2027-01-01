/**
 * The Skill Creator's test bench (SKC-2): a wide dialog on one SKILL.md folder, opened from the Skills page with
 * openSkillEvals(client, skillRef). Its modules, stylesheet (css/skill_evals.css) and translations
 * (i18n/pages/skill_evals) load when it first opens: nothing at start-up.
 *
 *   Test cases   the cases of evals/<case>/ (written and checked by the engine), the run controls: model,
 *                repetitions, baseline (skill_evals_cases.js)
 *   Review       per iteration the benchmark, per case the outputs of each configuration side by side with the
 *                grades and their evidence, the owner's notes, the blind comparison, Improve (skill_evals_review.js)
 *   Trigger      the description measured on CarlEgid's real trigger and the description loop
 *                (skill_evals_triggers.js)
 *
 * Every run, grade or draft is a background job the owner starts here (one at a time): the bar under the title shows
 * its progress, why it waits (a chat goes first), and cancels it; what was finished stays.
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEvalsApi } from "./skill_evals_api.js";
import { renderCases } from "./skill_evals_cases.js";
import { renderReview } from "./skill_evals_review.js";
import { renderTriggers } from "./skill_evals_triggers.js";

const STYLE_ID = "skill-evals-style";
export const POLL_MS = 1500;
export const JOB_LABELS = {
  runs: mark("Running the test cases"), improve: mark("Drafting an improved version"),
  compare: mark("Blind comparison"), queries: mark("Writing trigger requests"), optimize: mark("Improving the description"),
};
export const WAIT_LABELS = {
  chat: mark("Waiting: a chat goes first"), quiet: mark("Waiting: a benchmark holds the machine"),
  generation: mark("Waiting: an image or a video is being made"), gpu_job: mark("Waiting: a GPU job is running"),
};
export const CONFIG_LABELS = {
  with_skill: mark("With the skill"), without_skill: mark("Without the skill"), old_skill: mark("Previous version"),
};
const TABS = [["cases", mark("Test cases")], ["review", mark("Review")], ["triggers", mark("Trigger")]];

/** The stylesheet, inserted once (a failure leaves the page unstyled, never broken). */
function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/skill_evals.css", onload: resolve, onerror: resolve }));
  });
}

/** "0.75" as "75%" (null: an em dash). */
export function percent(value) {
  return typeof value === "number" ? `${Math.round(value * 100)}%` : "—";
}

/** A model picker: the local tool models, the default first chosen. */
export function modelPicker(data, chosen) {
  const names = [...new Set([data.default_model, ...(data.models || [])].filter(Boolean))];
  const select = el("select.skill-evals-model", { "aria-label": t("Model") },
    names.map((name) => el("option", { value: name, text: name })));
  select.value = chosen || data.default_model || names[0] || "";
  return select;
}

function jobText(job) {
  const kind = t(JOB_LABELS[job.kind] || job.kind);
  if (job.state === "running") {
    const parts = [kind];
    if (job.total) parts.push(t("{done} of {total} done", { done: job.done, total: job.total }));
    if (job.current) parts.push(job.current);
    return parts.join(" · ");
  }
  if (job.state === "failed") return t("{kind}: failed ({error})", { kind, error: job.error });
  if (job.state === "cancelled") return t("{kind}: cancelled, what was finished is kept", { kind });
  return t("{kind}: done", { kind });
}

/** The job bar: progress, the reason it waits, Cancel. */
function jobBar(ctx) {
  const text = el("span.skill-evals-job-text");
  const waiting = el("span.skill-evals-job-wait");
  const meter = el("progress.skill-evals-job-meter", { max: 1, value: 0 });
  const cancel = el("button.button.small", { text: t("Cancel"), onclick: async () => {
    try { ctx.showJob((await skillEvalsApi.cancel(ctx.client)).job); } catch (error) { showToast(error.message, { error: true }); }
  } });
  const bar = el("div.skill-evals-job", { hidden: true }, [meter, text, waiting, cancel]);
  bar.update = (job) => {
    bar.hidden = !job;
    if (!job) return;
    bar.dataset.state = job.state;
    text.textContent = jobText(job);
    waiting.textContent = job.waiting ? t(WAIT_LABELS[job.waiting] || job.waiting) : "";
    meter.max = Math.max(1, job.total || 1);
    meter.value = job.state === "running" ? job.done || 0 : meter.max;
    cancel.hidden = job.state !== "running";
  };
  return bar;
}

/**
 * Opens the test bench on a skill ({path, conversation_id} or the SKILL.md path). pollMs: how often a running job is
 * asked for its progress (tests shorten it). Returns the page's context (null when the skill cannot be opened).
 */
export async function openSkillEvals(client, skillRef, { pollMs = POLL_MS } = {}) {
  await Promise.all([loadStyle(), loadPageCatalog("skill_evals")]);
  const ref = typeof skillRef === "string" ? { path: skillRef } : { path: skillRef.path, conversation_id: skillRef.conversation_id };
  let data;
  try { data = await skillEvalsApi.overview(client, ref); } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
  let timer = null;
  let closed = false;
  const { body, footer, close, dialog } = openDialog({ title: t("Test and improve: {name}", { name: data.skill.name }), wide: true,
    onClose: () => { closed = true; clearTimeout(timer); } });
  dialog?.classList.add("skill-evals-dialog");
  const panel = el("div.skill-evals-panel");
  const tabs = el("div.skill-evals-tabs", { role: "tablist" });
  const head = el("div.skill-evals-head");
  const ctx = {
    client, ref, data, tab: "cases", iteration: null, model: data.default_model, panel,
    /** The overview again (after a save, a run, an apply). */
    async refresh() {
      ctx.data = data = await skillEvalsApi.overview(client, ref);
      paintHead();
      return data;
    },
    show(tab, options = {}) {
      ctx.tab = tab;
      if (options.iteration) ctx.iteration = options.iteration;
      for (const button of tabs.children) button.setAttribute("aria-selected", String(button.dataset.tab === tab));
      panel.replaceChildren();
      const render = tab === "review" ? renderReview : tab === "triggers" ? renderTriggers : renderCases;
      return render(ctx, panel);
    },
    /** A job just started (the answer of a start route): followed until it ends, then the page is refreshed. */
    follow(answer) {
      ctx.showJob(answer.job);
      clearTimeout(timer);
      const poll = async () => {
        if (closed) return;
        let job;
        try { job = (await skillEvalsApi.job(client)).job; } catch (_) { job = null; }
        ctx.showJob(job);
        if (job && job.state === "running") { timer = setTimeout(poll, pollMs); return; }
        await ctx.ended(job);
      };
      timer = setTimeout(poll, pollMs);
    },
    async ended(job) {
      if (closed || !job) return;
      if (job.state === "failed") showToast(jobText(job), { error: true });
      await ctx.refresh().catch(() => null);
      if (job.kind === "runs" && job.result?.iteration) return ctx.show("review", { iteration: job.result.iteration });
      if (job.kind === "improve" || job.kind === "compare") return ctx.show("review");
      if (job.kind === "queries" || job.kind === "optimize") return ctx.show("triggers");
      return ctx.show(ctx.tab);
    },
    showJob(job) { bar.update(job); ctx.job = job; },
    busy() { return ctx.job?.state === "running"; },
    /** Runs a start call: a refusal is a toast, an answer is followed. */
    async start(call) {
      try { ctx.follow(await call()); } catch (error) { showToast(error.message, { error: true }); }
    },
    close,
  };
  const bar = jobBar(ctx);
  function paintHead() {
    const skill = data.skill;
    head.replaceChildren(
      el("p.skill-evals-description", { text: skill.description }),
      el("div.skill-evals-meta", {}, [
        el("span.skill-evals-path", { text: skill.path }),
        skill.editable ? null : el("span.skill-evals-badge", { text: t("Read-only: runs and reviews only") }),
        skill.error ? el("span.skill-evals-badge.error", { text: skill.error }) : null,
      ]),
    );
  }
  paintHead();
  for (const [name, label] of TABS) {
    tabs.append(el("button.skill-evals-tab", { role: "tab", text: t(label), "data-tab": name, onclick: () => ctx.show(name) }));
  }
  body.append(el("div.skill-evals", {}, [head, bar, tabs, panel]));
  footer.append(
    el("a.button", { href: skillEvalsApi.packageUrl(client, ref), download: `${data.skill.name}.skill`, text: t("Download .skill") }),
    el("button.button", { text: t("Close"), onclick: () => close() }),
  );
  if (data.job?.state === "running") ctx.follow({ job: data.job });
  else bar.update(null);
  await ctx.show("cases");
  return ctx;
}
