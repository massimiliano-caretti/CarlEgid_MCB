// @ts-check
/**
 * PC-8.13: a project's integrated patch hunk by hunk on the agents board, and its undo (the patch section of
 * agents_map_patch.js calls these).
 *
 *   openHunks(detail, panel)   GET /api/projects/agents/{id}/patch: each file with its hunks (the lines removed and
 *                              added), one box per hunk, all ticked. "Apply the chosen hunks…" asks first: every hunk
 *                              of a verified patch is the verified apply; anything less is not what the checks ran
 *                              on, so it goes only as an unverified patch, and the confirmation says so
 *                              ({confirm, unverified, hunks: {path: [hunk ids]}})
 *   undoPatch(detail, panel)   the applied patch undone from its restore point after a confirmation
 *                              (POST .../undo {confirm}); the patch is ready again
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const ROUTE = "/api/projects/agents";

/** The lines of one hunk, "-" removed and "+" added @param {any} hunk @returns {string} */
export function hunkText(hunk) {
  const strip = (/** @type {string} */ line) => String(line).replace(/\r?\n$/, "");
  return [...(hunk.removed || []).map((/** @type {string} */ line) => `-${strip(line)}`),
    ...(hunk.added || []).map((/** @type {string} */ line) => `+${strip(line)}`)].join("\n");
}

/** {path: [ids]} of the ticked boxes, and how many of how many @param {HTMLInputElement[]} boxes */
export function chosenHunks(boxes) {
  /** @type {Record<string, string[]>} */
  const hunks = {};
  for (const box of boxes) {
    if (!box.checked) continue;
    const path = String(box.getAttribute("data-path") || "");
    (hunks[path] = hunks[path] || []).push(String(box.getAttribute("data-hunk") || ""));
  }
  return { hunks, chosen: boxes.filter((box) => box.checked).length, total: boxes.length };
}

/** @param {any} detail @param {any} panel */
export async function openHunks(detail, panel) {
  let files = [];
  try {
    files = (await panel.client.request(`${ROUTE}/${detail.id}/patch`))?.files || [];
  } catch (error) {
    showToast(String(/** @type {any} */ (error)?.message || error), { error: true });
    return;
  }
  const options = /** @type {any} */ ({ title: t("Choose the hunks to apply"), wide: true });
  const { body, footer, close } = openDialog(options);
  /** @type {HTMLInputElement[]} */
  const boxes = [];
  body.append(el("p.muted", { text: t("Only the ticked hunks are written into {folder}, with a restore point first",
    { folder: detail.folder || "" }) }));
  for (const file of files) {
    body.append(el("details.delivery-repo", { open: true }, [
      el("summary", {}, [el("code", { text: file.path }), " ", el("span.muted", { text: file.status || "" })]),
      ...(file.hunks || []).map((/** @type {any} */ hunk) => {
        const box = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox",
          "data-path": file.path, "data-hunk": hunk.id, "aria-label": `${file.path} @${hunk.old_start}` }));
        box.checked = true;                                   // every hunk ticked at first: the whole patch
        boxes.push(box);
        return el("label.agp-hunk", {}, [box, el("pre.run-command", { text: hunkText(hunk) })]);
      }),
    ]));
  }
  footer.append(
    el("button.button", { text: t("Close"), onclick: close }),
    el("button.button.primary", { text: t("Apply the chosen hunks…"), onclick: async () => {
      const { hunks, chosen, total } = chosenHunks(boxes);
      if (!chosen) return showToast(t("No hunk chosen: nothing to apply"), { error: true });
      const verified = detail.integration?.checks?.state === "verified";
      const unverified = chosen < total || !verified;
      const question = t("{chosen} of {total} hunks will be written into {folder}, with a restore point first",
        { chosen, total, folder: detail.folder || "" });
      const yes = unverified
        ? await confirmDialog(t("Apply an UNVERIFIED patch"),
          `${t("The checks ran on the whole patch, not on this part: you decide")}. ${question}`, t("Apply unverified"))
        : await confirmDialog(t("Apply the integrated patch"), question, t("Apply"));
      if (!yes) return;
      close();
      await panel.act(detail.id, "apply", { confirm: true, unverified, hunks });
    } }),
  );
}

/** @param {any} detail @param {any} panel */
export async function undoPatch(detail, panel) {
  const files = (detail.integration?.written || []).join(", ");
  const question = t("The files of the applied patch go back to restore point #{id}: {files}",
    { id: detail.integration?.checkpoint || "?", files });
  if (await confirmDialog(t("Undo the applied patch"), question, t("Undo"), true)) {
    await panel.act(detail.id, "undo", { confirm: true });
  }
}
