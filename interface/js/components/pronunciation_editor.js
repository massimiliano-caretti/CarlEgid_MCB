// @ts-check
/**
 * Settings > Voice personalities > Pronunciation dictionary (UNS-24): how the voice says words, names and acronyms.
 * Loaded with its translations (i18n/pages/pronunciation) the first time the section opens: nothing at start-up.
 *
 *   GET / PUT /api/speech/pronunciation       the shared entries (the owner edits them) and the reader's own
 *   POST /api/speech/pronunciation/preview    the sentence as a respelling voice reads it
 *   POST /api/speech/synthesize               "listen": the usual reading, with the unsaved entries in `pronunciation`
 *
 * Only the audio changes: the chat text, its memories and its search keep the words as written.
 */

import { LANGUAGES, currentLanguage, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { entryRow, newEntry } from "./pronunciation_rows.js";

const BASE = "/api/speech/pronunciation";
const SHOWN = 200;                    // rows drawn at once: a filter finds the others

/** @param {HTMLElement} container @param {any} client */
export async function renderPronunciationEditor(container, client) {
  await loadPageCatalog("pronunciation");
  const editor = new PronunciationEditor(container, client);
  await editor.load();
}

class PronunciationEditor {
  /** @param {HTMLElement} container @param {any} client */
  constructor(container, client) {
    this.container = container;
    this.client = client;
    this.state = { everyone: [], mine: [], owner: false, limits: {} };
    this.scope = "mine";
    /** @type {Record<string, any[]>} */
    this.drafts = { everyone: [], mine: [] };
    this.dirty = { everyone: false, mine: false };
    this.filter = "";
    this.audio = /** @type {HTMLAudioElement | null} */ (null);
    this.status = /** @type {HTMLElement | null} */ (null);
    this.body = el("div");
    this.container.append(
      el("p.muted", { text: t("How the voice says words, names and acronyms: the word as written, how it is said, and optional phonemes (IPA) for the voices that read them (Piper, Kokoro in English). A * stands for any letters (Qwen*). Only the voice changes: the chat keeps the words as written.") }),
      this.body);
  }

  async load() {
    this.body.replaceChildren();
    this.body.append(el("p.muted", { text: t("Loading...") }));
    try {
      this.state = await this.client.request(BASE);
    } catch (error) {
      this.body.replaceChildren();
      this.body.append(el("p.error-box", { text: error.message }));
      return;
    }
    this.drafts = { everyone: this.state.everyone.map((entry) => ({ ...entry })), mine: this.state.mine.map((entry) => ({ ...entry })) };
    this.dirty = { everyone: false, mine: false };
    if (this.state.owner && !this.state.mine.length && this.state.everyone.length) this.scope = "everyone";
    this.render();
  }

  editable() { return this.scope === "mine" || this.state.owner; }

  render() {
    this.body.replaceChildren();
    const scopes = el("div.form-row", {}, [["mine", t("Only for me")], ["everyone", t("For everyone")]].map(([scope, label]) =>
      el("label.checkbox-row", {}, [
        el("input", { type: "radio", name: "pronunciation-scope", checked: this.scope === scope, onchange: () => { this.scope = scope; this.render(); } }),
        `${label} (${this.drafts[scope].length})`,
      ])));
    const hint = this.scope === "mine"
      ? t("Your own entries: they apply only to what is read to you, and win over the shared ones with the same word.")
      : this.state.owner ? t("Shared entries: they apply to every reading, for every user. Regular expressions are allowed here.")
        : t("Shared entries, set by the owner: they apply to every reading.");
    const filter = el("input", { type: "search", placeholder: t("Filter"), value: this.filter, style: "max-width:220px" });
    filter.addEventListener("input", () => { this.filter = filter.value; this.drawRows(rows); });
    const rows = el("div.pronunciation-rows");
    this.status = el("span.muted", { text: this.dirty[this.scope] ? t("Unsaved changes") : "" });
    const actions = this.editable() ? el("div.form-row", { style: "margin-top:8px" }, [
      el("button.button.small", { onclick: () => this.add() }, [icon(ICONS.plus), t("Add a word")]),
      el("button.button.small.primary", { onclick: () => this.save() }, [t("Save")]),
      this.status,
    ]) : null;
    this.body.append(...[scopes, el("p.muted", { text: hint }), filter, rows, actions, this.trySentence()].filter(Boolean));
    this.drawRows(rows);
  }

  /** @param {HTMLElement} rows */
  drawRows(rows) {
    rows.replaceChildren();
    const entries = this.drafts[this.scope];
    const needle = this.filter.trim().toLowerCase();
    const matching = entries.filter((entry) => !needle || `${entry.word} ${entry.say}`.toLowerCase().includes(needle));
    if (!matching.length) rows.append(el("p.muted", { text: t("No words yet.") }));
    matching.slice(0, SHOWN).forEach((entry) => rows.append(entryRow(entry, {
      editable: this.editable(),
      regexAllowed: this.scope === "everyone" && this.state.owner,
      changed: () => this.touch(),
      listen: () => this.listen(entry.word, entry.language),
      remove: async () => {
        if (!(await confirmDialog(t("Remove entry"), t("Remove the word \"{word}\" from the dictionary? It is gone only after Save.", { word: entry.word || "?" }), t("Remove"), true))) return;
        entries.splice(entries.indexOf(entry), 1);
        this.touch();
        this.drawRows(rows);
      },
    })));
    if (matching.length > SHOWN) rows.append(el("p.muted", { text: t("{shown} of {total} words shown: filter to find the others", { shown: SHOWN, total: matching.length }) }));
  }

  /** An edit: marked unsaved without drawing the rows again (the field being typed in keeps its focus). */
  touch() {
    this.dirty[this.scope] = true;
    if (this.status) this.status.textContent = t("Unsaved changes");
  }

  add() {
    const limit = this.state.limits?.[this.scope] || 0;
    if (limit && this.drafts[this.scope].length >= limit) { showToast(t("At most {limit} words", { limit }), { error: true }); return; }
    this.filter = "";
    this.drafts[this.scope].unshift(newEntry());
    this.dirty[this.scope] = true;
    this.render();
    /** @type {HTMLInputElement | null} */ (this.body.querySelector(".pronunciation-rows input[type=text]"))?.focus();
  }

  async save() {
    const scope = this.scope;
    const entries = this.drafts[scope].filter((entry) => entry.word.trim() || entry.say.trim());
    try {
      this.state = await this.client.request(BASE, { method: "PUT", body: { scope, entries } });
    } catch (error) { showToast(error.message, { error: true }); return; }
    this.drafts[scope] = this.state[scope].map((entry) => ({ ...entry }));
    this.dirty[scope] = false;
    showToast(t("Saved"));
    this.render();
  }

  /** The draft of the scope shown, for "listen" and the preview (only the filled-in rows). */
  draft() {
    const entries = this.drafts[this.scope].filter((entry) => entry.word.trim() && entry.say.trim());
    return this.dirty[this.scope] && this.editable() ? { scope: this.scope, entries } : null;
  }

  trySentence() {
    const sentence = el("input", { type: "text", placeholder: t("A sentence to try"), style: "flex:1;min-width:200px" });
    const said = el("p.muted");
    const run = async () => {
      const text = sentence.value.trim();
      if (!text) return;
      try {
        const preview = await this.client.request(`${BASE}/preview`, { method: "POST", body: { text, language: currentLanguage(), pronunciation: this.draft() } });
        said.textContent = t("Said as: {text}", { text: preview.spoken });
      } catch (error) { said.textContent = error.message; }
      await this.listen(text, "");
    };
    sentence.addEventListener("keydown", (event) => { if (event.key === "Enter") run(); });
    return el("div", { style: "margin-top:10px" }, [
      el("div.form-row", {}, [sentence, el("button.button.small", { onclick: run }, [icon(ICONS.speaker), t("Listen")])]), said]);
  }

  /** Speaks `text` with the reading voice of this browser and the unsaved entries (the usual synthesis). */
  async listen(text, language) {
    if (!text.trim()) return;
    const preferences = appState.get("preferences") || {};
    const config = appState.get("config") || {};
    const known = LANGUAGES.some((item) => item.code === language);
    const body = { text, voice: preferences.voice || config.default_voice || null, persona: preferences.persona || null,
      language: known ? language : currentLanguage(), pronunciation: this.draft() };
    if (this.audio) this.audio.pause();
    try {
      const response = await this.client.request("/api/speech/synthesize", { method: "POST", body });
      const url = URL.createObjectURL(await response.blob());
      const audio = new Audio(url);
      this.audio = audio;
      audio.addEventListener("ended", () => URL.revokeObjectURL(url), { once: true });
      await audio.play();
    } catch (error) { showToast(t("Reading aloud failed: {error}", { error: error.message }), { error: true }); }
  }
}
