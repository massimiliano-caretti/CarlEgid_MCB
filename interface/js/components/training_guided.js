// @ts-check
/**
 * PC-5.4, the guided path of the Training page ("from my data to a model", the address #/training/guided): one calm
 * page that walks from a dataset to a model in five steps, Data, Plan, Training, Evaluation gate, Export, each with
 * its state (done, now, locked with the reason, later), revisited from the stepper, one primary action at a time.
 * Loaded on demand by training_page.js (its "Guided path" switch), with the page's stylesheet and translations.
 *
 * Nothing starts by itself: a run, a gate and an export each need a click and the confirmation of the Training
 * page's own dialogs; the data step's check reads only. No new state is stored: the choices made before a run (the
 * data, the base model) and then the run followed live in the address (training_guided_state.js), and everything
 * else is read back from the engine: the dataset's facts (sample read or not), the run's row and its own
 * configuration, the gate's record, the export's state. A reload resumes where the path is.
 *
 * Following: GET /api/training/state (and the run's gate) every pollMs, only while the run is active or queued, the
 * gate runs or an export just opened is followed, and only while the page is visible.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { needsPolling, trainingApi } from "./training_api.js";
import { devicesSection } from "./training_devices.js";
import { openExport } from "./training_export.js";
import { gateApi, openGate } from "./training_gate.js";
import { openLogs } from "./training_logs.js";
import { GUIDED_HASH, STATE_LABELS, STEPS, addressOf, isActive, parseAddress, planKey, runName, shownStep,
  stepStates, suggestBase } from "./training_guided_state.js";
import { dataStep, exportStep, gateStep, planStep, runStep } from "./training_guided_steps.js";

const POLL_MS = 2000;
const EXPORT_WATCH_MS = 30 * 60 * 1000;           // an export dialog opened is followed this long at most
const RENDERERS = { data: dataStep, plan: planStep, run: runStep, gate: gateStep, export: exportStep };
const part = (value) => encodeURIComponent(String(value));

export const guidedApi = {
  dataset: (client, path) => client.request(`/api/training/guided/dataset?path=${part(path)}`),
  check: (client, path, tokenizer = "") => client.request("/api/training/guided/dataset/check",
    { method: "POST", body: { path, tokenizer } }),
  prepare: (client, source, name = "", tokenizer = "") => client.request("/api/training/guided/dataset/prepare",
    { method: "POST", body: { source, name, tokenizer } }),
  upload: (client, file, name = "") => {
    const form = new FormData();
    form.append("file", file);
    form.append("name", name);
    return client.request("/api/training/guided/dataset/upload", { method: "POST", body: form });
  },
  sampleRead: (client, path) => client.request("/api/training/guided/dataset/sample-read",
    { method: "POST", body: { path } }),
};

/** A fresh model of the path (the address's choices over it). */
function emptyModel() {
  return { data: "", base: "", run: "", queued: "", name: "", facts: null, check: null, prepared: "", busy: "",
    plan: null, planKey: "", planFresh: false, planError: "", devicesKey: "", row: null, queue: [], runs: [],
    active: "", gate: null, config: null, shown: null, watchUntil: 0 };
}

/**
 * The guided view. onFull(args): "Open all settings" with the choices made so far (the full form takes them).
 * @param {any} client @param {any} catalog GET /api/training/catalog
 * @param {{onFull?: (args: any) => void, pollMs?: number}} [options]
 */
export function guidedView(client, catalog, { onFull, pollMs = POLL_MS } = {}) {
  let m = emptyModel();
  const suggestion = suggestBase(catalog.models, catalog.devices);
  const devices = devicesSection(catalog.devices || {}, () => {
    m.devicesKey = JSON.stringify(devices.values());
    render();
  });
  let timer = null, live = false, disposed = false, lastShown = -1;

  const hero = el("div.guided-hero");
  const meterFill = el("span");
  const meter = el("div.guided-meter", { role: "progressbar", "aria-valuemin": "0",
    "aria-valuemax": String(STEPS.length), "aria-label": t("Steps done") }, [meterFill]);
  const stepper = el("ol.guided-steps");
  const panel = el("section.guided-panel");
  const announcer = el("p.guided-announce", { role: "status", "aria-live": "polite" });
  const element = el("div.guided", {}, [hero,
    el("nav.guided-nav", { "aria-label": t("Guided steps") }, [meter, stepper]), panel, announcer]);

  // ---------------------------------------------------------------- the address and the engine
  const syncAddress = () => {
    if (!GUIDED_HASH.test(location.hash)) return;
    history.replaceState(null, "", `${location.pathname}${location.search}${addressOf(m)}`);
  };
  const failed = (error) => showToast(error.message, { error: true });
  const loadFacts = async () => {
    if (!m.data) { m.facts = null; return; }
    try { m.facts = await guidedApi.dataset(client, m.data); } catch (error) { m.facts = null; failed(error); }
  };
  const watchingExport = () => m.watchUntil > Date.now() && (!m.row?.export || m.row.export.status === "running"
    || m.row.export.status === "planned");
  const needsPoll = () => isActive(m.row) || Boolean(m.queued) || Boolean(m.gate?.job?.running) || watchingExport();
  const schedule = () => {
    clearTimeout(timer);
    timer = null;
    if (!live || disposed || document.hidden || !needsPoll()) return;
    timer = setTimeout(refresh, Math.max(pollMs, 1));
  };
  const refresh = async () => {
    clearTimeout(timer);
    timer = null;
    if (disposed) return;
    try {
      const state = await trainingApi.state(client);
      m.runs = state.runs || [];
      m.queue = state.queue || [];
      m.active = needsPolling(state) ? state.active || "queue" : "";
      if (m.queued && !m.queue.some((entry) => entry.id === m.queued)) {
        const started = m.runs.find((run) => m.name && String(run.handle).startsWith(`${m.name}-`));
        m.run = started?.handle || "";
        m.queued = "";
        syncAddress();
      }
      m.row = m.run ? m.runs.find((run) => run.handle === m.run) || null : null;
      if (m.run && !m.config) {
        m.config = await trainingApi.runConfig(client, m.run).then((answer) => answer.args || {}, () => ({}));
        m.data = m.config.data || m.data;
        m.base = m.config.base_model || m.base;
      }
      m.gate = m.row?.status === "finished" ? await gateApi.view(client, m.run).catch(() => null) : null;
    } catch (_) { /* the engine is away: what is shown stays, the next poll tries again */ }
    if (!m.run && m.data && !m.facts) await loadFacts();
    render();
    schedule();
  };

  // ---------------------------------------------------------------- what the steps do
  const after = () => { m.shown = null; render(true); };     // a step done: on to the next one that waits
  const stay = () => render();                              // a result to read: the step stays in view
  const busy = async (what, work) => {
    m.busy = what;
    m.shown = shownStep(stepStates(m), m.shown);            // pinned while it works
    render();
    try { await work(); } catch (error) { failed(error); }
    m.busy = "";
  };
  const usePrepared = (made) => {
    m.prepared = made.folder;
    m.data = made.folder;
    m.facts = made.facts;
    m.check = null;
    syncAddress();
    showToast(made.cached ? t("This data was prepared before: using that folder") : t("Prepared for training"));
  };
  const args = () => ({ base_model: m.base, data: m.data, ...devices.values() });
  const act = {
    goto: (index) => { m.shown = index; render(true); },
    setData: async (path) => {
      if (path === m.data) return;
      Object.assign(m, { data: path, facts: null, check: null, prepared: "", plan: null, planError: "" });
      syncAddress();
      await loadFacts();
      render();
    },
    check: () => busy("check", async () => {
      m.check = await guidedApi.check(client, m.data, m.base);
      m.facts = m.check.facts || m.facts;
    }).then(stay),
    prepare: () => busy("prepare", async () => usePrepared(await guidedApi.prepare(client, m.data, "", m.base)))
      .then(() => after()),
    upload: (file) => busy("upload", async () => usePrepared(await guidedApi.upload(client, file,
      String(file.name || "").replace(/\.[^.]+$/, "")))).then(() => after()),
    readSample: () => busy("read", async () => {
      m.facts = (await guidedApi.sampleRead(client, m.data)).facts;
      if (m.check) m.check = { ...m.check, problems: m.check.problems.filter((p) => p.code !== "sample_unread") };
      announce(t("Examples confirmed: the data is ready"));
    }).then(() => after()),
    setBase: (path) => { m.base = path; syncAddress(); render(); },
    checkPlan: () => busy("plan", async () => {
      m.planError = "";
      try {
        m.plan = await trainingApi.plan(client, args());
        m.planKey = planKey(m);
        devices.showPlan(m.plan);
      } catch (error) { m.plan = null; m.planError = error.message; }
    }).then(stay),
    start: async () => {
      const queued = Boolean(m.active);
      const ok = await confirmDialog(t("Start the fine-tuning run?"),
        queued ? t("A run is on the GPU: this one joins the queue and starts after it. It can take hours.")
          : t("It runs in the background under its supervisor (heat guard, time and energy caps) and can take hours."),
        queued ? t("Add to the queue") : t("Start"));
      if (!ok) return;
      await busy("start", async () => {
        const name = runName(m.data);
        const done = await trainingApi.start(client, { ...args(), name });
        if (done.queued) Object.assign(m, { queued: done.queued.id, name });
        else Object.assign(m, { run: done.started?.handle || "", name });
        syncAddress();
        showToast(done.queued ? t("Added to the queue") : t("Run started: {handle}", { handle: m.run }));
      });
      m.shown = null;
      await refresh();
    },
    stop: async () => {
      try { await trainingApi.stop(client, m.run); showToast(t("Stop asked: it saves a checkpoint first")); }
      catch (error) { failed(error); }
      refresh();
    },
    resume: async () => {
      const asked = t("{handle} continues from its last checkpoint.", { handle: m.run });
      if (!await confirmDialog(t("Resume the run?"), asked, t("Resume"))) return;
      try { await trainingApi.resume(client, m.run); } catch (error) { failed(error); }
      refresh();
    },
    unqueue: async () => {
      try { await trainingApi.unqueue(client, m.queued); } catch (error) { failed(error); }
      Object.assign(m, { queued: "", name: "" });
      syncAddress();
      refresh();
    },
    charts: async (active) => (await import("./training_charts.js")).openCharts(client, m.run, active),
    logs: () => openLogs(client, m.run),
    gate: () => openGate(client, { handle: m.run }, refresh),
    stopGate: async () => { try { await gateApi.stop(client); } catch (error) { failed(error); } refresh(); },
    exportRun: () => {
      m.watchUntil = Date.now() + EXPORT_WATCH_MS;
      openExport(client, m.row || { handle: m.run }, { lock: m.gate?.lock, onGate: act.gate });
      schedule();
    },
    publish: async () => {
      const { openPublish, publishAssets } = await import("./model_hub_publish.js");
      await publishAssets();
      openPublish(client, { source: m.gate?.adapter_path || "", kind: "model", name: `${m.run}-lora`,
        base_model: m.base, method: "lora", adapter: true });
    },
    full: () => onFull?.(args()),
    newPath: () => { m = emptyModel(); syncAddress(); refresh(); },
    follow: (handle) => { Object.assign(m, { run: handle, config: null, shown: null }); syncAddress(); refresh(); },
  };

  // ---------------------------------------------------------------- drawing
  const announce = (text) => { announcer.textContent = text; };
  const heroView = (states) => {
    const finished = states.every((step) => step.state === "done");
    const latest = !m.run && !m.queued ? m.runs.find((run) => !run.kind || run.kind === "lora") : null;
    return [el("h2.guided-title", { text: t("From my data to a model") }),
      el("p.guided-subtitle", { text: finished ? t("All five steps are done: your model is ready.")
        : t("Five steps. Each waits for your click: nothing runs on the GPU until you confirm.") }),
      el("div.guided-hero-actions", {}, [
        latest ? el("button.button.small", { type: "button", onclick: () => act.follow(latest.handle),
          text: t("Continue with your latest run: {handle}", { handle: latest.handle }) }) : null,
        m.run || m.queued ? el("button.button.small", { type: "button", text: t("Start a new path"),
          onclick: act.newPath }) : null])];
  };
  const stepButton = (step, index, shown) => {
    const words = STEPS[index];
    const current = index === shown;
    return el(`li.guided-step.state-${step.state}${current ? ".shown" : ""}`, {}, [
      el("button.guided-step-button", { type: "button", "data-key": `step-${index}`,
        "aria-current": current ? "step" : null, title: step.reason || t(words.lead),
        onclick: () => act.goto(index) }, [
        el("span.guided-step-dot", { text: step.state === "done" ? "✓" : String(index + 1), "aria-hidden": "true" }),
        el("span.guided-step-name", { text: t(words.name) }),
        el("span.guided-step-state", { text: t(STATE_LABELS[step.state]) })])]);
  };
  const panelView = (states, index) => {
    const step = states[index];
    const words = STEPS[index];
    const drawn = step.state === "later" || step.state === "locked"
      ? { body: [], primary: null, secondary: [] }
      : RENDERERS[step.id]({ client, catalog, m, act, devices, suggestion });
    const heading = el("h3.guided-panel-title#guided-panel-title", { tabindex: "-1" }, [t(words.name),
      el(`span.guided-chip.state-${step.state}`, { text: t(STATE_LABELS[step.state]) })]);
    return [
      el("p.guided-eyebrow", { text: t("Step {n} of {total}", { n: index + 1, total: STEPS.length }) }),
      heading,
      el("p.guided-lead", { text: t(words.lead) }),
      step.reason ? el("p.guided-locked", {}, [el("span", { text: "🔒", "aria-hidden": "true" }), step.reason]) : null,
      el("div.guided-body", {}, drawn.body),
      el("div.guided-actions", {}, [el("div.guided-secondary", {}, drawn.secondary.filter(Boolean)),
        drawn.primary]),
    ];
  };
  const render = (focusPanel = false) => {
    if (disposed) return;
    m.planFresh = Boolean(m.plan) && m.planKey === planKey(m);
    const states = stepStates(m);
    const index = shownStep(states, m.shown);
    const focused = /** @type {any} */ (document.activeElement)?.getAttribute?.("data-key");
    const done = states.filter((step) => step.state === "done").length;
    hero.replaceChildren(...heroView(states));
    meterFill.style.width = `${(100 * done) / STEPS.length}%`;
    meter.setAttribute("aria-valuenow", String(done));
    meter.classList[done === STEPS.length ? "add" : "remove"]("complete");
    stepper.replaceChildren(...states.map((step, position) => stepButton(step, position, index)));
    panel.setAttribute("aria-labelledby", "guided-panel-title");
    panel.replaceChildren(...panelView(states, index).filter(Boolean));       // a null child would show "null"
    if (index !== lastShown) {                          // a screen reader hears where the path is
      announce(`${t("Step {n} of {total}", { n: index + 1, total: STEPS.length })}: ${t(STEPS[index].name)}`);
      lastShown = index;
    }
    if (focusPanel) /** @type {any} */ (panel.querySelector(".guided-panel-title"))?.focus?.();
    else if (focused) /** @type {any} */ (element.querySelector(`[data-key="${focused}"]`))?.focus?.();
  };
  stepper.addEventListener("keydown", (/** @type {any} */ event) => {
    const keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
    const states = stepStates(m);
    const index = shownStep(states, m.shown);
    let next = null;
    if (event.key in keys) next = (index + keys[event.key] + STEPS.length) % STEPS.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = STEPS.length - 1;
    if (next === null) return;
    event.preventDefault();
    m.shown = next;
    render();
    /** @type {any} */ (stepper.querySelector(`.guided-step:nth-child(${next + 1}) button`))?.focus?.();
  });
  const onVisibility = () => { if (!document.hidden && live) refresh(); else { clearTimeout(timer); timer = null; } };
  document.addEventListener("visibilitychange", onVisibility);

  return {
    element,
    /** Shown (the switch or the address): the address's choices are read again and followed. */
    show() {
      live = true;
      const asked = parseAddress(location.hash);
      if (Object.values(asked).some(Boolean)) {
        const changed = ["data", "run", "queued"].some((key) => asked[key] !== m[key]);
        if (changed) m = { ...emptyModel(), ...asked };
        else m.base = asked.base || m.base;
      }
      syncAddress();                                    // the switch's bare address gets the choices back
      render();
      refresh();
    },
    hide() { live = false; clearTimeout(timer); timer = null; },
    dispose() {
      disposed = true;
      live = false;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    },
    /** For tests and the page: the model as it is. */
    get model() { return m; },
  };
}
