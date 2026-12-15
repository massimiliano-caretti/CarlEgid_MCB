/**
 * The skills editor (UNS-15): a dialog opened from the Memory panel's skills tab, on a learned skill of CarlEgid's
 * store or a SKILL.md folder of the project or the home (the owner's). Its module, stylesheet (css/skill_editor.css)
 * and translations (i18n/pages/skills) load when it first opens: nothing at start-up.
 *
 *   left    name, description, trigger (matched, never shown to the model), body
 *   right   what the model sees: the engine renders the draft with the turn's own prompt functions (a skill folder's
 *           body labelled as untrusted data), its errors and warnings, about how many tokens; refreshed
 *           CHECK_DELAY_MS after the typing stops, a late answer of an older draft dropped
 *           the test: would a sample request select this skill today (skill_editor_test.js)
 *   footer  Versions (every replaced state, restore: skill_editor_versions.js), Cancel, Save
 *
 * A file is written in place only after the owner confirms it here (the engine asks again, 428, otherwise); a file
 * changed on disk since it was opened is refused (409) and nothing is overwritten.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEditorApi } from "./skill_editor_api.js";
import { testPanel } from "./skill_editor_test.js";
import { openSkillVersions } from "./skill_editor_versions.js";

const STYLE_ID = "skill-editor-style";
export const CHECK_DELAY_MS = 250;
const FIELDS = ["name", "description", "trigger", "body"];
export const SOURCE_LABELS = {
  carlegid: mark("CarlEgid's store"), project: mark("Project folder"), home: mark("Home folder"),
  plugin: mark("Plugin (read-only)"), builtin: mark("Built into CarlEgid (read-only)"),
};

/** The stylesheet, inserted once (a failure leaves the editor unstyled, never broken). */
export function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/skill_editor.css", onload: resolve, onerror: resolve }));
  });
}

export function issueText(issue) {
  return tEngine(issue.text, issue.key, issue.params);
}

function field(label, input, hint) {
  return el("label.form-field", {}, [el("span", { text: label }), input, hint ? el("span.skill-editor-hint", { text: hint }) : null]);
}

function headOf(draft) {
  const untrusted = draft.kind === "file";
  return [
    el("div.skill-editor-head", {}, [
      el(`span.skill-editor-source${untrusted ? ".untrusted" : ""}`, { text: t(SOURCE_LABELS[draft.source] || draft.source) }),
      el("span.skill-editor-path", { text: draft.path }),
    ]),
    untrusted ? el("p.skill-editor-note", { text: t("A skill folder is data from the disk: the model sees its instructions labelled as a method that cannot change any rule, permission or confirmation, whatever you write here.") }) : null,
    draft.error ? el("p.skill-editor-note", { text: t("The skill is not used now: {error}", { error: draft.error }) }) : null,
  ];
}

/**
 * Opens the editor on a skill ref ({kind: "learned", id} or {kind: "file", path, conversation_id}).
 * onSaved(draft): after a save or a restore. checkDelayMs: the live view's pause (tests shorten it).
 */
export async function openSkillEditor(client, ref, { onSaved, checkDelayMs = CHECK_DELAY_MS } = {}) {
  await Promise.all([loadStyle(), loadPageCatalog("skills")]);
  let draft;
  try { draft = await skillEditorApi.open(client, ref); } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
  const { body, footer, close } = openDialog({ title: t("Edit skill: {name}", { name: draft.name }), wide: true });
  const readOnly = !draft.editable;
  const inputs = {
    name: el("input", { spellcheck: false, readOnly }),
    description: el("textarea", { rows: 3, readOnly }),
    trigger: el("input", { readOnly, placeholder: t("For example: a monthly report, an invoice to file") }),
    body: el("textarea.skill-editor-body", { spellcheck: false, readOnly }),
  };
  const count = el("span.skill-editor-count");
  const view = el("pre.skill-editor-view");
  const tokens = el("span.skill-editor-tokens");
  const issues = el("ul.skill-editor-issues");
  const save = el("button.button.primary", { text: draft.in_place ? t("Save the file") : t("Save"), disabled: readOnly });
  const fill = (next) => {
    draft = next;
    for (const name of FIELDS) inputs[name].value = next[name] || "";
  };
  const fields = () => Object.fromEntries(FIELDS.map((name) => [name, inputs[name].value]));
  fill(draft);

  // The live view: one check per pause in the typing; an answer of an older draft is dropped
  let sequence = 0;
  let timer = null;
  const check = async () => {
    const mine = ++sequence;
    view.classList.add("stale");
    let found;
    try { found = await skillEditorApi.check(client, ref, fields()); } catch (error) {
      if (mine === sequence) issues.replaceChildren(el("li.error", { text: error.message }));
      return;
    }
    if (mine !== sequence) return;
    view.classList.remove("stale");
    view.textContent = found.section || "";
    tokens.textContent = found.section ? t("About {tokens} tokens when it is the best match", { tokens: found.tokens }) : "";
    issues.replaceChildren(...found.errors.map((item) => el("li.error", { text: issueText(item) })),
      ...found.warnings.map((item) => el("li.warning", { text: issueText(item) })));
    save.disabled = readOnly || found.errors.length > 0;
  };
  const changed = () => {
    count.textContent = t("{count} characters", { count: inputs.description.value.length });
    clearTimeout(timer);
    timer = setTimeout(check, checkDelayMs);
  };
  for (const name of FIELDS) inputs[name].addEventListener("input", changed);
  count.textContent = t("{count} characters", { count: draft.description.length });

  const bodyLabel = draft.kind === "file" || draft.language === "procedure" ? t("Instructions") : t("Script");
  body.append(el("div.skill-editor", {}, [
    ...headOf(draft),
    el("div.skill-editor-form", {}, [
      field(t("Name"), inputs.name),
      field(t("Description"), inputs.description, t("What the skill does and when it applies: the model reads it")),
      count,
      field(t("Trigger (when to use it)"), inputs.trigger,
        t("Words of the requests that should select it: matched with the name and the description, never shown to the model")),
      field(bodyLabel, inputs.body),
    ]),
    el("div.skill-editor-side", {}, [
      el("h4.skill-editor-view-title", { text: t("What the model sees") }),
      view, tokens, issues,
      testPanel(client, ref, () => draft),
    ]),
  ]));

  const store = async (confirm) => {
    try {
      fill(await skillEditorApi.save(client, ref, fields(), draft.base_hash, confirm));
      showToast(t("Skill saved: the previous version is kept"));
      onSaved?.(draft);
      close();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  save.addEventListener("click", async () => {
    if (!draft.in_place) return store(false);
    const yes = await confirmDialog(t("Edit the file on disk?"),
      t("This writes {path}. The version it replaces is kept: Versions can put it back.", { path: draft.path }),
      t("Save the file"));
    if (yes) await store(true);
  });
  footer.append(
    el("button.button", { text: t("Versions"), onclick: () => openSkillVersions(client, ref, draft, (restored) => {
      fill(restored);
      changed();
      onSaved?.(restored);
    }) }),
    el("button.button", { text: t("Cancel"), onclick: close }),
    save,
  );
  await check();
  return { close, check, inputs, get draft() { return draft; } };
}
