/**
 * The skills editor's test (UNS-15): a sample request, and whether the turn's own skill search would select this
 * skill today (POST /api/skill-editor/test: the embedding model only, no chat model, the use counts untouched). It
 * tests the SAVED skill: the verdict says so, so an unsaved draft is never mistaken for what the turn sees.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { skillEditorApi } from "./skill_editor_api.js";
import { fieldError } from "../utils/field_error.js";

export const NOTE_LABELS = {
  network_user: mark("A network user's turns never use skill folders"),
  not_model_invocable: mark("Only its /name command loads it: the model never selects it by itself"),
  skill_folders_off: mark("Skill folders are switched off (agent.portable_skills)"),
  no_embeddings: mark("The embedding model is not available now: only skills the request names by their name match"),
};

const score = (value) => (typeof value === "number" ? value.toFixed(2) : "–");

/** The verdict lines of a test answer. */
export function verdictOf(found) {
  const lines = [];
  if (found.selected) {
    lines.push(el("p.skill-editor-verdict.selected", { text: t("Selected: place {rank} of {count}, similarity {score}",
      { rank: found.rank, count: found.candidates.length, score: score(found.score) }) }));
    lines.push(el("p.skill-editor-hint", { text: found.inlined
      ? t("Its body goes in the prompt: it is the best match above {threshold}", { threshold: found.inline_similarity })
      : t("Listed by name and description only: the body goes in the prompt for the best match above {threshold}",
        { threshold: found.inline_similarity }) }));
  } else {
    lines.push(el("p.skill-editor-verdict.missed", { text: typeof found.score === "number"
      ? t("Not selected: similarity {score}, the turn needs {threshold} and a place among the best three",
        { score: score(found.score), threshold: found.min_similarity })
      : t("Not selected") }));
  }
  if (found.candidates.length) {
    lines.push(el("ol.skill-editor-candidates", {}, found.candidates.map((item) =>
      el(`li${item.target ? ".target" : ""}`, { text: `${item.name} · ${score(item.score)}` }))));
  }
  const notes = [...found.notes.map((note) => t(NOTE_LABELS[note] || note)),
    t("The saved skill is tested; skills are looked up only in complex tasks, never with the fast effort")];
  lines.push(el("ul.skill-editor-test-notes", {}, notes.map((text) => el("li", { text }))));
  return lines;
}

/** The test box: an input, a Test button, the verdict. draftOf(): the draft shown (its name for the label). */
export function testPanel(client, ref, draftOf) {
  const input = el("input", { placeholder: t("A sample request, as a user would write it"), "aria-label": t("Sample request") });
  const result = el("div.skill-editor-test-result");
  const run = async () => {
    const text = input.value.trim();
    if (!text) return fieldError(input, t("Write a sample request to test"));
    button.disabled = true;
    try {
      result.replaceChildren(...verdictOf(await skillEditorApi.test(client, ref, text)));
    } catch (error) {
      showToast(error.message, { error: true });
    } finally {
      button.disabled = false;
    }
  };
  const button = el("button.button", { text: t("Test"), onclick: run });
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault?.(); run(); } });
  return el("div.skill-editor-test", {}, [
    el("h4.skill-editor-view-title", { text: t("Would a request select {name}?", { name: draftOf().name }) }),
    el("div.skill-editor-test-row", {}, [input, button]),
    result,
  ]);
}
