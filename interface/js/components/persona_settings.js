/**
 * Settings section "Voice personalities and companions": list of the personas (built-in and custom),
 * editor with character, voice (speed, pitch, expressiveness) and animated avatar, with a live preview
 * that speaks with the chosen voice and lip-syncs.
 */

import { currentLanguage, mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { CHARACTERS, CompanionAvatar } from "./companion_avatar.js";
import { DEFAULT_PERSONA_ID, personaLabel } from "./companion_panel.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const SAMPLING_FIELDS = {
  temperature: { label: mark("Temperature"), step: "0.05", min: "0", max: "2" },
  top_p: { label: mark("Top-p"), step: "0.05", min: "0", max: "1" },
  top_k: { label: mark("Top-k"), step: "1", min: "0", max: "200", title: mark("Only the k most likely words are sampled (0 = no cut; empty = the model's own)") },
};

/**
 * The sampling inputs of a behaviour profile (Settings > Profiles) or a persona: temperature, top-p, top-k (UNS-13
 * added top-k). An empty field is not sent, so the model's own value applies (the engine keeps only allowed keys).
 * {inputs: {key: input}, labels: [label elements], read(): {key: number}} for the given keys, from saved options.
 */
export function samplingFields(options, keys = ["temperature", "top_p", "top_k"]) {
  const inputs = {};
  const labels = keys.map((key) => {
    const spec = SAMPLING_FIELDS[key];
    inputs[key] = el("input", { type: "number", step: spec.step, min: spec.min, max: spec.max, value: options?.[key] ?? "",
      name: key, ...(spec.title ? { title: t(spec.title) } : {}) });
    return el("label.form-field", {}, [t(spec.label), inputs[key]]);
  });
  const read = () => {
    const out = {};
    for (const [key, input] of Object.entries(inputs)) {
      if (input.value !== "") out[key] = key === "top_k" ? Math.round(Number(input.value)) : Number(input.value);
    }
    return out;
  };
  return { inputs, labels, read };
}

const CHARACTER_LABELS = {
  human: mark("Person (stylised)"),
  robot: mark("Robot"),
  fox: mark("Fox"),
  panda: mark("Red panda"),
  orb: mark("Orb (abstract)"),
};

/** Small still picture of a persona's avatar. */
function avatarThumbnail(persona) {
  const canvas = el("canvas.persona-avatar-thumb", { "aria-hidden": "true" });
  requestAnimationFrame(() => new CompanionAvatar(canvas, persona.avatar || {}).renderOnce());
  return canvas;
}

export async function renderPersonaSettings(body, client) {
  const section = el("div");
  // UNS-24: the pronunciation dictionary, its module and strings loaded the first time it opens
  const dictionary = el("details.pronunciation-dictionary", { style: "margin:8px 0" }, [el("summary", { text: t("Pronunciation dictionary") })]);
  dictionary.addEventListener("toggle", async () => {
    if (!dictionary.open || dictionary.dataset.loaded) return;
    dictionary.dataset.loaded = "1";
    const { renderPronunciationEditor } = await import("./pronunciation_editor.js");
    await renderPronunciationEditor(dictionary, client);
  });
  body.append(el("h3", { text: t("Voice personalities and companions") }),
    el("p.muted", { text: t("A persona gives CarlEgid a character, a voice and an animated face. Choose it for each chat from the top bar; the companion window shows its avatar, and the voice conversation uses its voice.") }),
    section, dictionary);
  const refresh = async () => {
    let personas;
    try {
      personas = await client.personas();
    } catch (error) {
      section.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    appState.set({ personas });
    clear(section);
    for (const persona of personas) {
      const actions = persona.builtin
        ? [el("button.icon-button", { title: t("Customise a copy"), onclick: () => editPersona(client, { ...persona, id: null, builtin: false, label: `${personaLabel(persona)} 2`, description: persona.description ? t(persona.description) : "" }, refresh) }, [icon(ICONS.copy)])]
        : [
          el("button.icon-button", { title: t("Edit"), onclick: () => editPersona(client, persona, refresh) }, [icon(ICONS.edit)]),
          el("button.icon-button", {
            title: t("Delete"),
            onclick: async () => {
              if (!(await confirmDialog(t("Delete persona"), t("Delete the persona \"{name}\"?", { name: persona.label }), t("Delete"), true))) return;
              try {
                await client.deletePersona(persona.id);
                if (appState.get("preferences").persona === persona.id) appState.setPreference("persona", DEFAULT_PERSONA_ID);
                refresh();
              } catch (error) { showToast(error.message, { error: true }); }
            },
          }, [icon(ICONS.trash)]),
        ];
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          avatarThumbnail(persona),
          el("span.memory-item-name", { text: `${persona.emoji ? `${persona.emoji} ` : ""}${personaLabel(persona)}` }),
          persona.builtin ? el("span.memory-type", { text: t("built-in") }) : null,
          el("div.memory-item-actions", {}, actions),
        ]),
        persona.description ? el("div.memory-item-description", { text: persona.builtin ? t(persona.description) : persona.description }) : null,
      ]));
    }
    section.append(el("button.button", { style: "margin-top:10px", onclick: () => editPersona(client, null, refresh) }, [icon(ICONS.plus), t("New persona")]));
  };
  await refresh();
}

function slider(value, min, max, step, format = (v) => `${Number(v).toFixed(2)}×`) {
  const input = el("input", { type: "range", min, max, step, value });
  const output = el("output", { text: format(value) });
  input.addEventListener("input", () => { output.textContent = format(input.value); });
  return { input, row: el("div.persona-slider", {}, [input, output]) };
}

export async function editPersona(client, persona, refresh) {
  let cleanup = () => {};
  const { close, body, footer } = openDialog({
    title: persona?.id ? t("Edit persona") : t("New persona"), wide: true, onClose: () => cleanup(),
  });
  let voices = { builtin: appState.get("config")?.voices || [], saved: [] };
  try { voices = await client.personaVoices(); } catch (_) { /* only the Piper voices of the config */ }

  const label = el("input", { value: persona?.label || "", placeholder: t("Name, e.g. Space explorer") });
  const emoji = el("input", { value: persona?.emoji || "", maxlength: "8", placeholder: "🙂" });
  const description = el("input", { value: persona?.description || "" });
  const directives = el("textarea", {
    value: persona?.directives || "",
    placeholder: t("Character, tone and speaking style, e.g. You are a cheerful astronomer who loves comparisons with everyday things."),
  });
  const profiles = appState.get("profiles") || [];
  const profile = el("select", {}, [el("option", { value: "", text: t("The profile chosen in the chat") }),
    ...profiles.map((p) => el("option", { value: p.id, text: p.builtin ? t(p.label) : p.label, selected: persona?.profile === p.id }))]);
  const sampling = samplingFields(persona?.options, ["temperature", "top_k"]);    // on top of the profile's
  const voice = el("select", {}, [
    el("option", { value: "", text: t("The reading voice chosen in the settings") }),
    ...(voices.builtin || []).map((name) => el("option", { value: name, text: name, selected: persona?.voice === name })),
    ...(voices.saved || []).map((item) => el("option", { value: item.id, text: t("Saved voice: {name}", { name: item.name }), selected: persona?.voice === item.id })),
  ]);
  const speed = slider(persona?.speed ?? 1, 0.5, 2, 0.05);
  const pitch = slider(persona?.pitch ?? 1, 0.7, 1.4, 0.01);
  const expressiveness = slider(persona?.expressiveness ?? 0.5, 0, 1, 0.05, (v) => `${Math.round(v * 100)}%`);
  const character = el("select", {}, CHARACTERS.map((name) =>
    el("option", { value: name, text: t(CHARACTER_LABELS[name]), selected: (persona?.avatar?.character || "orb") === name })));
  const color = el("input", { type: "color", value: persona?.avatar?.color || "#10a37f" });

  // Live preview: the avatar follows the choices and can say a sample sentence with the chosen voice
  const canvas = el("canvas");
  const avatar = new CompanionAvatar(canvas, { character: character.value, color: color.value });
  const updateLook = () => avatar.setLook({ character: character.value, color: color.value });
  character.addEventListener("change", updateLook);
  color.addEventListener("input", updateLook);
  const savedVoice = () => voice.value.startsWith("saved:");
  const syncVoiceFields = () => {
    expressiveness.input.disabled = !savedVoice();          // only the saved (Chatterbox) voices have it
    speed.input.disabled = savedVoice();                     // speed and pitch apply to the Piper voices
    pitch.input.disabled = savedVoice();
  };
  voice.addEventListener("change", syncVoiceFields);
  syncVoiceFields();
  const preview = new VoicePreview(client, avatar);
  const tryButton = el("button.button.small", { text: t("Try the voice"), onclick: () => preview.speak({
    text: t("Hello! I am {name}. This is how I sound.", { name: label.value.trim() || t("your companion") }),
    voice: voice.value || appState.get("preferences").voice || appState.get("config")?.default_voice,
    speed: Number(speed.input.value), pitch: Number(pitch.input.value), expressiveness: Number(expressiveness.input.value),
  }) });
  requestAnimationFrame(() => { avatar.resize(); avatar.start(); });

  body.append(el("div.persona-editor", {}, [
    el("div.form-grid", {}, [
      el("div.form-row", {}, [el("label.form-field", {}, [t("Name"), label]), el("label.form-field", {}, [t("Emoji"), emoji])]),
      el("label.form-field", {}, [t("Description"), description]),
      el("label.form-field", {}, [t("Character and speaking style"), directives]),
      el("div.form-row", {}, [
        el("label.form-field", {}, [t("Base behaviour profile"), profile]),
        ...sampling.labels,
      ]),
      el("label.form-field", {}, [t("Voice"), voice]),
      el("div.form-row", {}, [
        el("label.form-field", {}, [t("Speed"), speed.row]),
        el("label.form-field", {}, [t("Pitch"), pitch.row]),
        el("label.form-field", {}, [t("Expressiveness (saved voices)"), expressiveness.row]),
      ]),
      el("div.form-row", {}, [el("label.form-field", {}, [t("Avatar"), character]), el("label.form-field", {}, [t("Colour"), color])]),
      el("p.muted", { text: t("Saved voices are the ones created with your consent (save_voice); the first sentence may take a while.") }),
    ]),
    el("div.persona-preview", {}, [canvas, tryButton]),
  ]));

  cleanup = () => { preview.dispose(); avatar.stop(); };
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
    text: t("Save"),
    onclick: async () => {
      if (!label.value.trim()) return showToast(t("A name is needed"), { error: true });
      const options = { ...(persona?.options || {}), ...sampling.read() };      // other saved keys kept
      for (const key of Object.keys(sampling.inputs)) if (sampling.inputs[key].value === "") delete options[key];
      try {
        await client.savePersona({
          id: persona?.id || null, label: label.value.trim(), emoji: emoji.value.trim(), description: description.value.trim(),
          directives: directives.value, profile: profile.value, options, voice: voice.value,
          speed: Number(speed.input.value), pitch: Number(pitch.input.value), expressiveness: Number(expressiveness.input.value),
          avatar: { character: character.value, color: color.value },
        });
        close();
        refresh();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    },
  }));
}

/** Speaks a sample with the editor's (unsaved) voice settings and lip-syncs the preview avatar. */
class VoicePreview {
  constructor(client, avatar) {
    this.client = client;
    this.avatar = avatar;
    this.audio = null;
    this.context = null;
  }

  async speak({ text, voice, speed, pitch, expressiveness }) {
    this.stop();
    let blob;
    try {
      this.avatar.setState("thinking");
      blob = await this.client.synthesize(text, voice, { language: currentLanguage(), speed, pitch, expressiveness });
    } catch (error) {
      this.avatar.setState("idle");
      showToast(t("Reading aloud failed: {error}", { error: error.message }), { error: true });
      return;
    }
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    this.audio = audio;
    try {
      this.context = this.context || new AudioContext();
      await this.context.resume();
      const analyser = this.context.createAnalyser();
      analyser.fftSize = 1024;
      this.context.createMediaElementSource(audio).connect(analyser);
      analyser.connect(this.context.destination);
      this.avatar.attachAnalyser(analyser);
    } catch (_) { /* plays without lip sync */ }
    this.avatar.setState("speaking");
    this.avatar.setExpression("happy");
    audio.addEventListener("ended", () => { this.avatar.attachAnalyser(null); this.avatar.setState("idle"); URL.revokeObjectURL(url); }, { once: true });
    audio.play().catch(() => this.avatar.setState("idle"));
  }

  stop() {
    if (this.audio) this.audio.pause();
    this.audio = null;
    this.avatar.attachAnalyser(null);
    this.avatar.setState("idle");
  }

  dispose() {
    this.stop();
    if (this.context) this.context.close().catch(() => {});
    this.context = null;
  }
}
