// @ts-check
/**
 * The one-click Fix of a page's runtime error (docs/ARTIFACTS.md §7 "Fix"), beside "Try fixing" on the viewer's error
 * bar. Only the user's click starts it, and only on a kind CarlEgid edits by its source (page, React, code, SVG,
 * Mermaid) when the user may edit the artifact:
 *
 *   1. POST /api/artifacts/{id}/fix {error, where, attempt}: the engine asks the model for a TARGETED change and saves
 *      it as a new version (engine/assistant/artifacts/autofix.py)
 *   2. the viewer loads that version (latest), and the page's errors are watched for RECHECK_MS
 *   3. no error: fixed; another error: shown as usual; the same error: asked again with attempt + 1, up to the
 *      engine's max_attempts (setting interface.artifact_fix_attempts), then it stops and says so
 *
 * Progress and the result are in a status line under the error bar (not inside it: loading a version empties the
 * bar). While a fix runs, the page's errors go to the fix (observe returns true) instead of the error bar.
 *
 *   const fixer = mountAutoFix({ client, anchor: errorBar, artifact: () => state.artifact, latest, onError })
 *   fixer.button(error)   the Fix button, or null where the fix does not apply
 *   fixer.observe(error)  true while a fix runs (the viewer then shows nothing)
 */

import { t, tEngine } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { canEdit } from "./artifacts_api.js";

export const FIXABLE_KINDS = new Set(["page", "react", "code", "svg", "mermaid"]);
export const RECHECK_MS = 4000;
const MAX_ERROR = 4000, MAX_WHERE = 300;

/** The error without what changes from one load to the next (line and column numbers, blob URLs, spaces). */
function normalized(error) {
  const text = String(error?.message ?? error ?? "").split("\n")[0];
  return text.replace(/^uncaught\s+/i, "").replace(/blob:[^\s)]+|https?:[^\s)]+/g, "").replace(/\d+/g, "#")
    .replace(/\s+/g, " ").trim().toLowerCase();
}

/** True when two page errors are the same error (the fix did not remove it). */
export function sameError(a, b) {
  const left = normalized(a);
  return left !== "" && left === normalized(b);
}

/**
 * The loop without the DOM.
 * @param {{ ask: (attempt: number, error: any) => Promise<any>, settle: (version: number) => Promise<any>,
 *           error: any, onStep?: (step: string, attempt: number, answer?: any) => void }} io
 *   ask: one engine call; settle: load the version and answer the page's first error (null: none)
 * @returns {Promise<{state: "fixed"|"other"|"still"|"refused", answer: any, error?: any, attempts: number}>}
 */
export async function runFix({ ask, settle, error, onStep }) {
  let current = error;
  for (let attempt = 1; ; attempt += 1) {
    onStep?.("asking", attempt);
    const answer = await ask(attempt, current);
    if (!answer?.ok) return { state: "refused", answer, error: current, attempts: attempt };
    onStep?.("checking", attempt, answer);
    const seen = await settle(Number(answer.version));
    if (!seen) return { state: "fixed", answer, attempts: attempt };
    if (!sameError(seen, error)) return { state: "other", answer, error: seen, attempts: attempt };
    if (attempt >= Number(answer.max_attempts || 0)) return { state: "still", answer, error: seen, attempts: attempt };
    current = seen;
  }
}

/**
 * @param {{ client: any, anchor: any, artifact: () => any, latest: (version: number) => Promise<any>,
 *           onError: (error: any) => void, wait?: number }} options
 */
export function mountAutoFix({ client, anchor, artifact, latest, onError, wait = RECHECK_MS }) {
  const status = el("div.artifact-fix-status", { hidden: true, role: "status", "aria-live": "polite" });
  anchor?.after?.(status);
  let running = false;
  /** @type {null | ((error: any) => void)} */
  let catcher = null;

  const hide = () => { status.hidden = true; status.replaceChildren(); };
  const show = (tone, text, detail = "", closable = true) => {
    status.className = `artifact-fix-status ${tone}`;
    status.replaceChildren(...[icon(tone === "done" ? LUCIDE.check : LUCIDE.wandSparkles), el("span", { text }),
      detail ? el("span.artifact-fix-detail", { text: detail }) : null,
      closable ? el("button.artifact-tool.compact", { title: t("Dismiss"), "aria-label": t("Dismiss"), onclick: hide },
        [icon(LUCIDE.x)]) : null].filter(Boolean));
    status.hidden = false;
  };
  const id = () => encodeURIComponent(String(artifact()?.id || ""));
  const ask = (attempt, error) => client.request(`/api/artifacts/${id()}/fix`, { method: "POST", body: {
    error: String(error?.message ?? error ?? "").slice(0, MAX_ERROR), where: String(error?.where || "").slice(0, MAX_WHERE),
    attempt } });
  /** Load the version; the page's first error, from the load until `wait` ms after it (null: none). */
  const settle = async (version) => {
    let seen = null;
    catcher = (error) => { seen = seen || error; };
    try {
      await latest(version);
      if (!seen) {
        await new Promise((resolve) => {
          const timer = setTimeout(resolve, wait);
          catcher = (error) => { seen = error; clearTimeout(timer); resolve(null); };
        });
      }
    } finally { catcher = null; }
    return seen;
  };
  const onStep = (step, attempt, answer) => {
    if (step === "asking") show("busy", t("Fixing the error… (attempt {attempt})", { attempt }), "", false);
    else show("busy", t("Version {version} saved: checking that the error is gone…", { version: answer.version }), "", false);
  };

  const start = async (error) => {
    if (running) return;
    running = true;
    let outcome = null;
    try {
      outcome = await runFix({ ask, settle, error, onStep });
    } catch (failure) {
      running = false;
      show("failed", t("Not fixed: {reason}", { reason: /** @type {any} */ (failure)?.message || String(failure) }));
      onError(error);
      return;
    }
    running = false;
    const { state, answer } = outcome;
    if (state === "fixed") show("done", t("Fixed in version {version}", { version: answer.version }), String(answer.changed || ""));
    else if (state === "refused") {
      show("failed", t("Not fixed: {reason}", { reason: tEngine(answer?.message || "", answer?.message_key, answer?.message_params) }));
      onError(outcome.error);
    } else if (state === "other") {
      show("failed", t("Version {version} removed that error, but the page now shows another one", { version: answer.version }));
      onError(outcome.error);
    } else {
      show("failed", t("The error is still there after {count} attempts: try fixing it in the chat, or go back to an earlier version in the history",
        { count: outcome.attempts }));
      onError(outcome.error);
    }
  };

  return {
    element: status,
    /** @param {any} error */
    button(error) {
      const record = artifact();
      if (!FIXABLE_KINDS.has(String(record?.kind || "")) || !canEdit(record)) return null;
      return el("button.button.small", { title: t("CarlEgid changes only the lines with the error and checks the page again"),
        disabled: running, onclick: () => start(error) }, [icon(LUCIDE.wandSparkles), el("span", { text: t("Fix") })]);
    },
    /** @param {any} error */
    observe(error) {
      if (!running) return false;
      catcher?.(error);
      return true;
    },
    hide,
  };
}
