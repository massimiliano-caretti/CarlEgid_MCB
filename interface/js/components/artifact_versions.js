/**
 * The version history of the artifact panel ("…" > Version history): every version (newest first) with its author
 * and date, View and Restore, and the comparison of two versions (the text diff of the source file).
 * The header's "‹ v2 of 3 ›" steps through the same list (versionStep).
 */

import { mark, t, currentLocale } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { artifactsApi, canEdit } from "./artifacts_api.js";
import { appState } from "../state/app_state.js";

const AUTHORS = { assistant: mark("assistant"), user: mark("you"), page: mark("the page"),
  kernel: mark("a run on this machine") };

/** The rows of a unified diff text with their class (add, del, hunk, meta, context). */
export function diffRows(text) {
  return String(text || "").split("\n").map((line) => {
    if (/^(\+\+\+|---)( |$)/.test(line)) return { cls: "meta", text: line };
    if (line.startsWith("@@")) return { cls: "hunk", text: line };
    if (line.startsWith("+")) return { cls: "add", text: line };
    if (line.startsWith("-")) return { cls: "del", text: line };
    return { cls: "context", text: line };
  });
}

/**
 * The version a step leads to from the one shown (versions newest first; -1 = older, +1 = newer), or null at an end.
 * @param {{version: number}[]} versions
 * @param {number} shown the version number shown
 * @param {number} step
 */
export function versionStep(versions, shown, step) {
  const index = versions.findIndex((entry) => Number(entry.version) === Number(shown));
  const next = versions[index - step];          // newer is towards the start of the list
  return index >= 0 && next ? Number(next.version) : null;
}

/** "v2 of 3": the position of the version shown, counted from the first. */
export function versionPosition(versions, shown) {
  const index = versions.findIndex((entry) => Number(entry.version) === Number(shown));
  return { position: index >= 0 ? versions.length - index : versions.length, count: versions.length };
}

export function versionLine(entry) {
  const parts = [t("Version {version}", { version: entry.version })];
  if (entry.created_at) parts.push(new Date(entry.created_at).toLocaleString(currentLocale()));
  const me = appState.get("user")?.id;
  const someoneElse = entry.author !== "assistant" && entry.author_id && me && String(entry.author_id) !== String(me);
  if (someoneElse) parts.push(t("another account"));
  else if (AUTHORS[entry.author]) parts.push(t(AUTHORS[entry.author]));
  return parts.join(" · ");
}

/**
 * Draws the history into `side`.
 * @param {HTMLElement} side
 * @param {{client: any, artifact: any, versions: any[], onView: (v: number) => void, onRestore: (v: number) => void}} options
 */
export function renderVersionsSide(side, { client, artifact, versions, onView, onRestore }) {
  const current = Number(artifact.current_version);
  const options = (selected) => versions.map((v) => el("option", { value: String(v.version), selected: Number(v.version) === selected,
    text: t("Version {version}", { version: v.version }) }));
  const older = el("select", { "aria-label": t("Older version") }, options(versions[1] ? Number(versions[1].version) : current));
  const newer = el("select", { "aria-label": t("Newer version") }, options(current));
  const output = el("pre.artifact-diff", { hidden: true });
  const compare = async () => {
    output.hidden = false;
    output.replaceChildren(el("span.muted", { text: t("Comparing...") }));
    try {
      const rows = diffRows(await artifactsApi.diff(client, artifact.id, newer.value, older.value));
      output.replaceChildren(...(rows.some((row) => row.text) ? rows.map((row) => el(`span.diff-${row.cls}`, { text: `${row.text}\n` }))
        : [el("span.muted", { text: t("No difference in the entry file.") })]));
    } catch (error) { output.replaceChildren(el("span.error-box", { text: error.message })); }
  };
  side.replaceChildren(
    el("div.artifact-side-header", {}, [el("h3", { text: t("Version history") }),
      el("button.icon-button", { title: t("Close"), "aria-label": t("Close"), onclick: () => { side.hidden = true; } }, [icon(LUCIDE.x)])]),
    el("ol.artifact-versions", {}, versions.map((entry) => {
      const isCurrent = Number(entry.version) === current;
      return el(`li${isCurrent ? ".current" : ""}`, {}, [
        el("div", {}, [el("strong", { text: versionLine(entry) }), isCurrent ? el("span.artifact-badge", { text: t("current") }) : null,
          entry.label ? el("div.muted", { text: entry.label }) : null]),
        el("div.artifact-version-actions", {}, [
          el("button.button.small", { type: "button", text: t("View"), "aria-label": t("View version {version}", { version: entry.version }),
            onclick: () => onView(entry.version) }),
          isCurrent || !canEdit(artifact) ? null : el("button.button.small", { type: "button", text: t("Restore"),
            "aria-label": t("Restore version {version}", { version: entry.version }), onclick: () => onRestore(entry.version) }),
        ]),
      ]);
    })),
    versions.length > 1 ? el("div.artifact-compare", {}, [
      el("h3", { text: t("Compare two versions") }),
      el("div.form-row", {}, [older, el("span.muted", { text: "→" }), newer, el("button.button.small", { text: t("Compare"), onclick: compare })]),
      output,
    ]) : el("p.muted", { text: t("Only one version so far.") }),
  );
}
