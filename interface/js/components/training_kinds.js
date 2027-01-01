// @ts-check
/**
 * UNS-28: the kind of run on the Training page (training_form.js, training_page.js). LoRA of a chat model is the
 * default and the page of before; an embedding model and a voice go through the same tools, plan, queue, runs and
 * export; vision (FEAT-10) is the LoRA path with a vision-language base model and image-text examples.
 *
 *   kindSection(catalog, onKind)   the choice, a voice run's consent / name / language, the kind's notes (what the
 *                                  trained model is used for, the TTS engines that can be trained here)
 *   uses(kind, field)              whether a field of the form applies to the kind (the engine refuses the others)
 * The plan and the export of an embedding / voice run are training_kind_results.js, loaded when one is first shown.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

export const KIND_LABELS = { lora: mark("LoRA of a chat model"), embedding: mark("Embedding model (retrieval)"),
  voice: mark("Voice (text to speech)"),
  image: mark("Image or video: a style or a subject (Stable Diffusion, SDXL, Flux, SD3, Wan)"),
  vision: mark("Vision: LoRA of an image-and-text model") };
// The run fields and hyperparameters each kind uses (training/kinds/kind_facts.py KIND_HYPER); lora uses them all
const USES = {
  embedding: ["name", "epochs", "max_seq", "seed", "learning_rate", "warmup_ratio", "weight_decay", "max_grad_norm"],
  voice: ["name", "epochs", "seed", "learning_rate"],
  image: ["name", "rank", "epochs", "seed", "learning_rate", "weight_decay", "max_grad_norm"],
};
const LABELS = {
  lora: [mark("Base model folder"), mark("Data folder (train.jsonl, validation.jsonl)")],
  embedding: [mark("Embedding model folder (sentence-transformers or an encoder)"),
    mark("Pairs folder (train.jsonl: query, positive, optional negative; or imported chats)")],
  voice: [mark("Piper training checkpoint (.ckpt)"),
    mark("Recordings folder (metadata.csv with wavs/, or train.jsonl with audio and text)")],
  image: [mark("Diffusers model folder (Stable Diffusion 1.x / 2.x, SDXL; Flux, SD3 or Wan video when switched on)"),
    mark("Images or clips folder (each with its caption: a .txt beside it, caption.txt or metadata.jsonl)")],
  vision: [mark("Vision-language model folder (Qwen2-VL, Gemma 3, LLaVA...)"),
    mark("Examples folder (train.jsonl: image, prompt, answer; the images inside it)")],
};
const FLOW_NOTE = mark("Flux, SD3 and Wan video: a LoRA of their transformer, each off until its GPU run (Settings).");
const ENGINE_WORDS = { piper: mark("Piper: can be trained here, from a Piper training checkpoint"),
  qwen3tts: mark("Qwen3-TTS: inference only here (its fine-tuning scripts are not installed)"),
  kokoro: mark("Kokoro: its training code is not published"), chatterbox: mark("Chatterbox: inference only") };

/** @param {string} kind @param {string} name */
export function uses(kind, name) {
  return !USES[kind] || USES[kind].includes(name);
}

/** [model label, dataset label] of a kind. @param {string} kind */
export function labels(kind) {
  return (LABELS[kind] || LABELS.lora).map((label) => t(label));
}

/** The model and dataset rows offered for a kind. @param {any} catalog @param {string} kind */
export function choices(catalog, kind) {
  const found = (catalog.kinds || []).find((item) => item.id === kind) || {};
  if (kind === "embedding") return { models: found.models || [], datasets: catalog.datasets || [] };
  if (kind === "voice") return { models: found.checkpoints || [], datasets: found.datasets || [] };
  if (kind === "image") return { models: found.models || [], datasets: found.datasets || [] };
  return { models: catalog.models || [], datasets: catalog.datasets || [] };
}

function notes(catalog, kind) {
  const found = (catalog.kinds || []).find((item) => item.id === kind) || {};
  const lines = [];
  if (kind === "embedding") {
    lines.push(t("The trained model is never made CarlEgid's embedding model by itself: the memories would have to be re-embedded first."));
    const own = found.carlegid_model;
    if (own?.repo) lines.push(t("CarlEgid's embedding model {name} runs in Ollama: to train it, its weights {repo} are needed as a local folder (downloaded only with your OK).", { name: own.name, repo: own.repo }));
  }
  if (kind === "image") {
    lines.push(t("A LoRA of the UNet: the images and captions are encoded once, then only the UNet trains on the GPU. Name the subject or the style with a rare word in every caption (e.g. 'sks'). The adapter is used in ComfyUI or diffusers, never by itself."));
    lines.push(t(FLOW_NOTE));
  }
  if (kind === "vision") {
    lines.push(t("The adapter goes on the language model only; the vision part stays as it is. Each image counts in the tokens of its example."));
  }
  if (kind === "voice") {
    lines.push(t("A voice is trained only with a declaration of consent. It goes to the voices store and speaks only when you choose it."));
    for (const engine of found.engines || []) lines.push(ENGINE_WORDS[engine.id] ? t(ENGINE_WORDS[engine.id]) : engine.id);
  }
  return lines.map((text) => el("p.training-field-hint", { text }));
}

const labelled = (label, control) => el("label.training-field", {}, [el("span.training-field-label", { text: label }), control]);

/**
 * @param {any} catalog GET /api/training/catalog @param {(kind: string) => void} onKind
 */
export function kindSection(catalog, onKind) {
  const known = new Set((catalog.kinds || []).map((item) => item.id));
  const select = el("select.training-input", { name: "kind" }, Object.keys(KIND_LABELS).map((id) => el("option",
    { value: id, text: t(KIND_LABELS[id]), disabled: id !== "lora" && !known.has(id) })));
  const consent = el("select.training-input", { name: "consent" }, [el("option", { value: "", text: t("Choose the declaration") }),
    el("option", { value: "own", text: t("It is my own voice") }),
    el("option", { value: "given", text: t("The person whose voice it is agreed") })]);
  const voiceName = el("input.training-input", { name: "voice_name", spellcheck: false, maxlength: 40, placeholder: t("Name in the voices store") });
  const language = el("input.training-input", { name: "voice_language", spellcheck: false, maxlength: 16, placeholder: "it, en-us, de, fr" });
  const voice = el("div.training-grid", { hidden: true }, [labelled(t("Consent"), consent), labelled(t("Voice name"), voiceName),
    labelled(t("Language (espeak-ng)"), language)]);
  const note = el("div.training-kind-notes");
  const current = () => select.value || "lora";              // a select without a choice yet: the first, lora
  const describe = () => {
    voice.hidden = current() !== "voice";
    note.replaceChildren(...notes(catalog, current()));
  };
  const show = () => { describe(); onKind(current()); };
  describe();
  select.addEventListener("change", show);
  const element = el("div.training-kind", {}, [labelled(t("Training type"), select), voice, note]);
  return {
    element,
    kind: current,
    /** The kind's own arguments ({} for lora: the call of before). */
    values() {
      if (current() === "lora") return {};
      const args = { kind: current() };
      if (current() === "voice") {
        for (const [key, input] of [["consent", consent], ["voice_name", voiceName], ["voice_language", language]]) {
          const value = String(input.value || "").trim();
          if (value) args[key] = value;
        }
      }
      return args;
    },
    /** @param {any} args */
    fill(args = {}) {
      select.value = known.has(args.kind) ? args.kind : "lora";
      consent.value = args.consent || "";
      voiceName.value = args.voice_name || "";
      language.value = args.voice_language || "";
      show();
    },
    show,
  };
}
