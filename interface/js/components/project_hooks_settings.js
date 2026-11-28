/**
 * Project hooks in the project dialog (engine/coding/workspace/project_hooks.py).
 *
 *   After each edit   commands run after every file the agent edits ({file} = the edited file),
 *                     e.g. "ruff format {file}", "prettier -w {file}"
 *   Before finishing  commands run before the final answer when files changed (e.g. the tests);
 *                     a failure is given back to the agent, which fixes it first
 *   Other events      one hook per line in the "## Hooks" format of CarlEgid.md: before_tool / after_tool
 *                     (pattern = tool name; a failing before_tool hook blocks the call), prompt_submit,
 *                     turn_stop, chat_start, e.g. "before_tool (run_shell, timeout 30): ./check.sh"
 *
 * They apply to the chats of the project working on its code folder (CarlEgid.md can define more,
 * in front matter or in a "## Hooks" section). They run like run_shell commands: the first time
 * CarlEgid asks for permission. Owner only: the commands run on this computer.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const DEFAULT_TIMEOUTS = { after_edit: 60, before_finish: 600 };
const OTHER_EVENTS = ["before_tool", "after_tool", "prompt_submit", "turn_stop", "chat_start"];

function parseHooks(raw) {
  try {
    const data = typeof raw === "string" && raw ? JSON.parse(raw) : raw || {};
    return data && typeof data === "object" ? data : {};
  } catch (_) {
    return {};
  }
}

function commandsOf(hooks, event) {
  return (hooks[event] || []).map((hook) => (typeof hook === "string" ? hook : hook.command || "")).filter(Boolean);
}

function timeoutOf(hooks, event) {
  const first = (hooks[event] || [])[0];
  return (first && typeof first === "object" && first.timeout) || DEFAULT_TIMEOUTS[event];
}

/** The hooks of the other events as dialog lines: "event (pattern, timeout N): command". */
function otherLines(hooks) {
  const lines = [];
  for (const event of OTHER_EVENTS) {
    for (const hook of hooks[event] || []) {
      const entry = typeof hook === "string" ? { command: hook } : hook || {};
      if (!entry.command) continue;
      const options = [entry.pattern, entry.timeout ? `timeout ${entry.timeout}` : ""].filter(Boolean).join(", ");
      lines.push(`${event}${options ? ` (${options})` : ""}: ${entry.command}`);
    }
  }
  return lines;
}

/**
 * Builds the hooks section of the project dialog.
 * @param {object|null} project the project being edited (null = new project)
 * @returns {{ element: HTMLElement, value: () => object }}
 */
export function projectHooksFields(project) {
  const hooks = parseHooks(project?.hooks);
  const afterEdit = el("textarea", {
    value: commandsOf(hooks, "after_edit").join("\n"),
    placeholder: t("One command per line, e.g. ruff format {file}"),
  });
  const beforeFinish = el("textarea", {
    value: commandsOf(hooks, "before_finish").join("\n"),
    placeholder: t("One command per line, e.g. pytest -q"),
  });
  const otherEvents = el("textarea", {
    value: otherLines(hooks).join("\n"),
    placeholder: t("One hook per line, e.g. before_tool (run_shell, timeout 30): ./check.sh"),
  });
  const afterTimeout = el("input", { type: "number", min: "1", max: "1800", value: String(timeoutOf(hooks, "after_edit")) });
  const finishTimeout = el("input", { type: "number", min: "1", max: "1800", value: String(timeoutOf(hooks, "before_finish")) });
  const element = el("div.project-hooks", {}, [
    el("h3", { text: t("Project hooks") }),
    el("p.muted", { text: t("Commands run in the code folder of the project: after each file the agent edits ({file} is the edited file) and before the final answer. The first time CarlEgid asks for permission; failures are reported to the agent.") }),
    el("div.form-grid", {}, [
      el("label.form-field", {}, [t("After each edit"), afterEdit]),
      el("label.form-field", {}, [t("Timeout (seconds)"), afterTimeout]),
      el("label.form-field", {}, [t("Before finishing"), beforeFinish]),
      el("label.form-field", {}, [t("Timeout (seconds)"), finishTimeout]),
    ]),
    el("label.form-field", {}, [t("Other events (before_tool, after_tool, prompt_submit, turn_stop, chat_start)"), otherEvents]),
  ]);
  const value = () => ({
    after_edit: afterEdit.value.split("\n").map((line) => line.trim()).filter(Boolean),
    before_finish: beforeFinish.value.split("\n").map((line) => line.trim()).filter(Boolean),
    after_edit_timeout: Number(afterTimeout.value) || DEFAULT_TIMEOUTS.after_edit,
    before_finish_timeout: Number(finishTimeout.value) || DEFAULT_TIMEOUTS.before_finish,
    more: otherEvents.value.split("\n").map((line) => line.trim()).filter(Boolean),
  });
  return { element, value };
}
