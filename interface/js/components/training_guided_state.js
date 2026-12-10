// @ts-check
/**
 * PC-5.4, the guided path's state (training_guided.js), pure functions only: what each of the five steps is (done,
 * now, locked with the reason, later), derived every time from what the engine says of the dataset and of the run;
 * nothing is stored but the address.
 *
 *   parseAddress(hash) / addressOf(m)   #/training/guided?data=…&base=…&run=…&queued=…&name=…: the choices made
 *                                       before a run (data, base model) and, once started, the run it follows; a
 *                                       reload resumes from there and from the run's own files
 *   stepStates(m)                       the five steps' states with the reason of a locked one
 *   suggestBase(models, devices)        the base model this computer suits (the plan then checks it exactly)
 *   runName(path)                       the run's name: guided-<dataset>-<4 characters>, its handle starts with it
 *   problemView(problem)                a check's problem in plain words, with its fix
 */

import { mark, t } from "../i18n/index.js";

export const GUIDED_HASH = /^#\/training\/guided(?:\?[^#]*)?$/;
export const STEPS = [
  { id: "data", name: mark("Data"), lead: mark(
    "Pick what the model learns from: a training folder, or a file to prepare (JSONL, CSV, Parquet, documents).") },
  { id: "plan", name: mark("Plan"), lead: mark(
    "Choose the base model and see what this computer can do: memory, disk and time, before anything runs.") },
  { id: "run", name: mark("Training"), lead: mark(
    "It runs in the background with its heat guard and time caps. Stop it at any time: it saves a checkpoint first.") },
  { id: "gate", name: mark("Evaluation gate"), lead: mark(
    "Both models answer the same unseen questions and a judge compares them. Export opens when the tuned one wins.") },
  { id: "export", name: mark("Export"), lead: mark(
    "Put the model into Ollama to chat with it, or publish it to Hugging Face.") },
];
export const STATE_LABELS = { done: mark("Done"), now: mark("Current"), locked: mark("Locked"), later: mark("Later") };
const ACTIVE = ["waiting", "running", "paused", "starting"];
const KEYS = ["data", "base", "run", "queued", "name"];

/** The choices an address holds ({} for #/training/guided alone). @param {string} hash */
export function parseAddress(hash) {
  const query = String(hash || "").split("?")[1] || "";
  const params = new URLSearchParams(query);
  return Object.fromEntries(KEYS.map((key) => [key, params.get(key) || ""]));
}

/** The address of the guided path's choices (only the ones set). @param {any} m */
export function addressOf(m) {
  const params = new URLSearchParams();
  for (const key of KEYS) if (m[key]) params.set(key, m[key]);
  const query = params.toString();
  return `#/training/guided${query ? `?${query}` : ""}`;
}

/** guided-<dataset folder or file>-<4 characters> (the engine keeps [\w-], 32 at most). @param {string} path */
export function runName(path, now = Date.now()) {
  const leaf = String(path || "").split(/[\\/]/).filter(Boolean).pop() || "data";
  const stem = leaf.replace(/\.[^.]+$/, "").replace(/[^\w-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 20) || "data";
  return `guided-${stem}-${(now % 1679616).toString(36).padStart(4, "0")}`;
}

/** True while a run follows: on the GPU, starting, paused or waiting. @param {any} row */
export const isActive = (row) => Boolean(row) && ACTIVE.includes(row.status);

/** The data step is done: a run exists, or the folder is ready, its sample read and nothing blocks. @param {any} m */
export function dataDone(m) {
  if (m.run) return true;
  const facts = m.facts;
  if (!facts?.ready || !facts.sample_read) return false;
  return !(m.check?.problems || []).some((problem) => problem.level === "block" && problem.code !== "sample_unread");
}

/** The plan checked for these choices can run. @param {any} m */
export const planDone = (m) => Boolean(m.run) || (Boolean(m.plan?.plan?.ok) && m.planKey === planKey(m));
/** What the plan was checked for (a change makes it stale). @param {any} m */
export const planKey = (m) => JSON.stringify([m.data, m.base, m.devicesKey || ""]);

/**
 * The five steps: {id, state: done | now | locked | later, reason}. Exactly one is "now" unless every one is done.
 * @param {any} m the guided path's model (training_guided.js)
 */
export function stepStates(m) {
  const row = m.row;
  const finished = row?.status === "finished";
  const record = m.gate?.record;
  const judged = record?.status === "finished";
  const exported = row?.export?.status === "finished";
  const done = {
    data: dataDone(m), plan: planDone(m), run: finished, gate: judged, export: exported,
  };
  const locks = {
    data: "",
    plan: done.data ? "" : t("Choose the data and confirm its examples first."),
    run: done.plan ? "" : t("Check the plan first: it must be able to run."),
    gate: finished ? "" : t("The training must finish first."),
    export: judged ? "" : t("Run the evaluation gate first: its verdict decides what is offered."),
  };
  let now = false;
  return STEPS.map(({ id }) => {
    if (done[id]) return { id, state: "done", reason: "" };
    if (locks[id]) return { id, state: now ? "later" : "locked", reason: locks[id] };
    const state = now ? "later" : "now";
    now = true;
    return { id, state, reason: "" };
  });
}

/** The step to show: the one asked for, else the first that is "now", else the last. @param {any[]} states */
export function shownStep(states, asked) {
  if (typeof asked === "number" && states[asked]) return asked;
  const index = states.findIndex((step) => step.state === "now");
  return index >= 0 ? index : states.length - 1;
}

// ---------------------------------------------------------------------------------------------- the base model

const ENCODERS = ["bert", "roberta", "xlm-roberta", "nomic_bert", "distilbert", "mpnet", "clip", "whisper", "wav2vec2",
  "t5", "siglip", "vit"];

/** Memory a QLoRA run of a 16-bit model of `gb` needs, roughly: 4-bit weights, the adapter, activations. */
const needGb = (gb) => gb * 0.3 + 1.5;

/**
 * The suggested base model: on a GPU the largest chat model whose QLoRA run leaves room on the biggest card (an
 * instruction-tuned one first among equals); without a GPU the smallest. The plan checks it exactly.
 * @param {any[]} models GET /api/training/catalog models @param {any} devices its devices
 * @returns {{model: any, reason: string} | null}
 */
export function suggestBase(models, devices) {
  const usable = (models || []).filter((model) => typeof model.size_gb === "number" && model.size_gb > 0
    && !ENCODERS.includes(String(model.model_type || "").toLowerCase()));
  if (!usable.length) return null;
  const gpus = devices?.gpus || [];
  const card = gpus.reduce((best, gpu) => ((gpu.total_mb || 0) > (best?.total_mb || 0) ? gpu : best), null);
  const instruct = (model) => /instruct|chat|-it\b|_it\b/i.test(String(model.name));
  if (!card?.total_mb) {
    const smallest = [...usable].sort((a, b) => a.size_gb - b.size_gb || Number(instruct(b)) - Number(instruct(a)))[0];
    return { model: smallest, reason: t("No GPU found: the smallest model trains fastest on the processor.") };
  }
  const room = card.total_mb / 1024;
  const fits = usable.filter((model) => needGb(model.size_gb) <= room * 0.6);
  const loose = fits.length ? fits : usable.filter((model) => needGb(model.size_gb) <= room * 0.85);
  if (!loose.length) {
    const smallest = [...usable].sort((a, b) => a.size_gb - b.size_gb)[0];
    return { model: smallest, reason: t("The smallest model found: the plan says whether it fits {gpu}.",
      { gpu: card.name }) };
  }
  const best = [...loose].sort((a, b) => b.size_gb - a.size_gb || Number(instruct(b)) - Number(instruct(a)))[0];
  return { model: best, reason: fits.length
    ? t("Fits {gpu} ({gb} GB) with room to spare.", { gpu: card.name, gb: Math.round(room) })
    : t("The largest model that fits {gpu} ({gb} GB).", { gpu: card.name, gb: Math.round(room) }) };
}

// ---------------------------------------------------------------------------------------------- the data check

const PROBLEMS = {
  not_ready: mark("Not a training folder yet: it has no train.jsonl."),
  no_manifest: mark("It has no sample to read, and a run needs one confirmed before it trains."),
  sample_unread: mark("Read a few examples before training: a run starts only after you confirm them."),
  no_rows: mark("No usable example was found."),
  dropped: mark("{count} rows cannot be used."),
  duplicates: mark("{count} rows are exact duplicates."),
  leakage: mark("Some validation rows also appear in training: the evaluation would look better than it is."),
  no_validation: mark("No validation split: the run cannot measure how it does on examples it never saw."),
  few_rows: mark("Only {count} examples: the model may learn little."),
  text_only: mark("These rows are plain text, not conversations."),
  long_rows: mark("{count} examples are longer than {max_seq} tokens: they will be cut."),
};
const FIXES = {
  prepare: mark("Prepare a clean training copy: your files are not changed."),
  read_sample: mark("Read the examples below, then confirm."),
  format: mark("Each row needs a conversation (messages), an instruction and its answer, or a prompt and response."),
  more_data: mark("Add more examples: a few hundred is a good start."),
  full_form: mark("Plain text trains with the CPT objective: open All settings."),
};
export const LEVELS = { block: mark("Must fix"), warn: mark("Worth fixing"), info: mark("Good to know") };

/** A problem in plain words: {level, text, fix, details}. @param {any} problem */
export function problemView(problem) {
  const words = PROBLEMS[problem.code];
  const text = words ? t(words, { count: problem.count ?? "", max_seq: problem.max_seq ?? "" }) : problem.code;
  const details = (problem.reasons || []).map((item) => `${item.reason} (${item.count})`).join(" · ");
  return { level: problem.level || "info", text, fix: FIXES[problem.fix] ? t(FIXES[problem.fix]) : "", details };
}
