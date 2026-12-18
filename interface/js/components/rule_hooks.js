/**
 * Rules that became automatic checks (SG-5, engine/memory/rule_hooks): what a hook enforces in plain words, the row of
 * a rule in the memory panel (its check with when it last fired, an on / off switch and Remove; or what it could
 * enforce with "Make it a check"; or, honestly, why it stays a sentence), and the body of the "rule_hook" proposal
 * card (proposal_card.js) with the command field of a "run" hook, which the user types or confirms as it is.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { showToast } from "./toast.js";

const CHECK_LABELS = {
  py_type_hints: mark("type hints on every function"),
  py_docstrings: mark("a docstring on every function"),
};
const REASONS = {
  not_a_rule: mark("It is not a rule of the kind \"every time ... / never ...\"."),
  about_answers: mark("It is about how CarlEgid answers or writes: only the model can follow it."),
  no_action: mark("It names nothing code can watch (a command, a folder, a tool or a kind of file)."),
};
const GUARD_TEXTS = {
  deny: { command: mark("Blocks the command {target}"), tool: mark("Blocks the tool {target}"),
    web: mark("Blocks web searches and web pages"), Edit: mark("Blocks changes in {target}"),
    Read: mark("Blocks reading in {target}"), both: mark("Blocks reading and changes in {target}") },
  ask: { command: mark("Asks you before the command {target}"), tool: mark("Asks you before the tool {target}"),
    web: mark("Asks you before web searches and web pages"), Edit: mark("Asks you before changes in {target}"),
    Read: mark("Asks you before reading in {target}"), both: mark("Asks you before reading or changing {target}") },
};

/** The kind of path rule a guard holds: Edit, Read or both. */
function pathScope(rules) {
  const edit = rules.some((rule) => rule.startsWith("Edit(")), read = rules.some((rule) => rule.startsWith("Read("));
  return edit && read ? "both" : read ? "Read" : "Edit";
}

/** Which files a check or a command speaks of, in words. */
function filesText(spec) {
  const files = spec.files || "";
  if (spec.folder && files) return t("{files} in {folder}", { files, folder: spec.folder });
  if (spec.folder) return t("the files in {folder}", { folder: spec.folder });
  return files || t("any file");
}

/** What a hook enforces, in one sentence of the interface's language. */
export function hookSummary(spec) {
  if (!spec) return "";
  if (spec.kind === "guard") {
    const texts = GUARD_TEXTS[spec.effect === "ask" ? "ask" : "deny"];
    const key = spec.target_kind === "path" ? pathScope(spec.rules || []) : spec.target_kind;
    return t(texts[key] || texts.command, { target: spec.target || "" });
  }
  if (spec.kind === "check") {
    const what = (spec.checks || []).map((name) => (name === "text_absent"
      ? t("never \"{text}\"", { text: spec.text || "" }) : t(CHECK_LABELS[name] || name)));
    return t("Checks every written file ({files}): {what}", { files: filesText(spec), what: what.join(", ") });
  }
  if (spec.event === "before_finish") {
    return t("Runs {command} before the final answer of a turn that changed files", { command: spec.command || "…" });
  }
  return t("Runs {command} after every edit of {files}", { command: spec.command || "…", files: filesText(spec) });
}

/** Why a rule stays a sentence of the instructions. */
export function sentenceReason(reason) {
  return t(REASONS[reason] || REASONS.no_action);
}

/** The card's body: what the hook will do and, for a command to run, the field the user types or confirms. */
export function ruleHookBody(proposal) {
  const spec = proposal?.spec || {};
  const body = [el("p.rule-hook-summary", { text: t("What it will do: {summary}", { summary: hookSummary(spec) }) })];
  let input = null;
  if (spec.kind === "run" && proposal?.status === "pending") {
    input = el("input.rule-hook-command", { value: spec.command || "", placeholder: t("e.g. pytest -q"),
      "aria-label": t("Command to run"), spellcheck: false });
    const sandbox = t("It runs in the sandbox of the project hooks and asks permission like any shell command.");
    body.push(el("label.form-field", {}, [t("Command to run, exactly as you type it"), input]), el("p.muted", { text: sandbox }));
  }
  return { body, command: () => (input ? input.value.trim() : null) };
}

/** Runs an action of a row, then refreshes the panel (an error is a toast). */
async function act(action, refresh, done = "") {
  try {
    await action();
    if (done) showToast(done);
    refresh();
  } catch (error) {
    showToast(error.message, { error: true });
  }
}

/** The on / off switch of a hook: a real button with role=switch, its text says the state. */
function hookSwitch(client, hook, refresh) {
  return el(`button.rule-hook-switch${hook.enabled ? ".on" : ""}`, {
    role: "switch", "aria-checked": hook.enabled ? "true" : "false", title: t("Switch the automatic check on or off"),
    onclick: () => act(() => client.switchRuleHook(hook.id, !hook.enabled), refresh),
  }, [el("span.rule-hook-knob"), hook.enabled ? t("On") : t("Off")]);
}

/** When a hook acted, in words. */
function firedText(hook) {
  const when = hook.last_fired_at ? formatTime(hook.last_fired_at * 1000) : "";
  if (!hook.fired) return t("Never fired yet");
  return hook.fired === 1 ? t("Fired once, last {when}", { when })
    : t("Fired {count} times, last {when}", { count: hook.fired, when });
}

/** The row of a rule in the memory panel (null: the hooks could not be read, or the rule is not listed). */
export function renderRuleHookRow(client, memory, states, refresh, onOffer) {
  const state = states?.rules?.find((rule) => rule.memory_id === memory.id);
  if (!state) return null;
  const hook = state.hook_id ? states.hooks.find((item) => item.id === state.hook_id) : null;
  if (hook) {
    return el(`div.rule-hook-row.installed${hook.enabled ? "" : ".off"}`, {}, [
      el("span.rule-hook-badge", { text: t("Automatic check") }),
      el("span.rule-hook-text", { text: hookSummary(hook.spec) }),
      el("span.rule-hook-meta", { text: firedText(hook) }),
      hookSwitch(client, hook, refresh),
      el("button.button.small", { text: t("Remove the check"),
        onclick: () => act(() => client.removeRuleHook(hook.id), refresh, t("The rule stays a sentence")) }),
    ]);
  }
  if (state.spec) {
    const summary = hookSummary(state.spec);
    return el("div.rule-hook-row.possible", {}, [
      el("span.rule-hook-text", { text: t("Can become an automatic check: {summary}", { summary }) }),
      el("button.button.small.primary", { text: t("Make it a check"), onclick: async () => {
        try { onOffer(await client.offerRuleHook(memory.id)); } catch (error) { showToast(error.message, { error: true }); }
      } }),
    ]);
  }
  const reason = sentenceReason(state.reason);
  return el("div.rule-hook-row.sentence", {}, [el("span.rule-hook-text", { text: t("Stays a sentence: {reason}", { reason }) })]);
}
