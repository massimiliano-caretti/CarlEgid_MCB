/**
 * Redo and compare (SG-4): the dialog that starts a replay of a past answer's request, and the side-by-side card of the
 * two results (before | after) with a verdict per dimension. Loaded on demand (replay_button.js, and turn_views.js for
 * the "replay_comparison" card the engine puts on the replay's answer), with its own stylesheet and translations.
 *
 *   start      permission requests: "Ask me" (the default: the new chat shows them) or "Same as the original turn"
 *              (anything new is refused); irreversible actions only with their own box ticked; the model judges the
 *              answers only where code cannot decide. The new chat opens and the turn is followed there; when it
 *              ends the comparison opens in a dialog (and stays on the replay's answer as a card)
 *   compare    the quality and cost verdicts, one row per dimension (before, after, verdict; "judged by the model"
 *              where a model decided), the two answers side by side, the files (pictures, a video's contact sheet),
 *              the permission decisions and the notes; "Pin as a conquered case" adds the replay's turn to the
 *              personal regression suite (engine/agents/replay/suite.py); when the replay did better, the card offers
 *              it (LAB-1: a better replay becomes a permanent case only by this click, never silently)
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const STYLE_ID = "replay-style";
const POLL_MS = 3000;
const POLL_LIMIT_MS = 6 * 3600 * 1000;
const SHOWN_CHARS = 4000;
const DIMENSIONS = {
  status: () => t("Result"), answer: () => t("Answer"), tools: () => t("Tool calls"), files: () => t("Files"),
  visual: () => t("Visual check"), checks: () => t("Checks"), problems: () => t("Problems"),
  first_token: () => t("First token"), total_time: () => t("Total time"), tokens: () => t("Tokens"),
};
const VERDICTS = { better: () => t("better"), same: () => t("same"), worse: () => t("worse"),
  not_comparable: () => t("not comparable") };
const REASONS = {
  left_to_person: () => t("left to you"), reapplied: () => t("as in the original turn"),
  new_denied: () => t("new: refused"), irreversible_refused: () => t("irreversible: refused"),
  confirmation_left: () => t("explicit confirmation: left to you"),
};
const NOTES = {
  earlier_messages: () => t("The original turn had earlier messages: the replay starts from an empty chat"),
  attachments_missing: () => t("A file of the request no longer exists"),
  options_unknown: () => t("An older turn: its options were not recorded, the chat's are used"),
  project_files_current: () => t("The project files are as they are now, not as they were"),
};

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/replay.css", onload: resolve, onerror: resolve }));
  });
}

const ready = () => Promise.all([loadStyle(), loadPageCatalog("replay")]);
const verdictWord = (verdict) => (VERDICTS[verdict] || VERDICTS.not_comparable)();
const chip = (verdict) => el(`span.replay-verdict.${verdict || "not_comparable"}`, { text: verdictWord(verdict) });
const openChat = (conversationId) => { window.location.hash = `#/c/${conversationId}`; };

// ---------------------------------------------------------------------------
// Starting a replay
// ---------------------------------------------------------------------------

/** The start dialog of a replay of the turn holding `messageId`. */
export async function openReplayDialog(client, conversationId, messageId) {
  await ready();
  const { close, body, footer } = openDialog({ title: t("Redo and compare") });
  const radio = (value, checked) => el("input", { type: "radio", name: "replay-policy", value, checked });
  const option = (input, label) => el("label.replay-option", {}, [input, el("span", { text: label })]);
  const ask = radio("ask", true);
  const same = radio("same_as_original", false);
  const irreversible = el("input", { type: "checkbox" });
  const judge = el("input", { type: "checkbox", checked: true });
  body.append(
    el("p", { text: t("The same request runs again in a new chat with the same model, options and files; then the two results are compared side by side.") }),
    el("fieldset.replay-policy", {}, [el("legend", { text: t("Permission requests") }), option(ask, t("Ask me")),
      option(same, t("Same as the original turn (anything new is refused)"))]),
    option(irreversible, t("Allow irreversible actions in this replay (sending, purchases, deletions, installs)")),
    option(judge, t("Let the model judge the two answers when code cannot decide")),
  );
  footer.append(
    el("button.button", { text: t("Cancel"), onclick: () => close() }),
    el("button.button.primary", { text: t("Start"), onclick: async () => {
      const chosen = same.checked ? "same_as_original" : "ask";
      try {
        const record = await client.request(`/api/chat/${encodeURIComponent(conversationId)}/turns/${encodeURIComponent(messageId)}/replay`,
          { method: "POST", body: { policy: chosen, allow_irreversible: !!irreversible.checked, judge: !!judge.checked } });
        close();
        showToast(t("Replay started: the new chat opens"));
        openChat(record.conversation_id);
        followReplay(client, record.id);
      } catch (error) {
        showToast(t("Replay failed: {error}", { error: error.message }), { error: true });
      }
    } }),
  );
}

/** Polls the replay until it ends, then shows its comparison. */
export async function followReplay(client, replayId, wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))) {
  const started = Date.now();
  while (Date.now() - started < POLL_LIMIT_MS) {
    await wait(POLL_MS);
    let record;
    try {
      record = await client.request(`/api/replay/runs/${encodeURIComponent(replayId)}`);
    } catch {
      continue;                                       // the engine restarting: try again
    }
    if (record.status === "running") continue;
    if (record.status === "failed") showToast(t("Replay failed: {error}", { error: (record.errors || []).join("; ") }), { error: true });
    else showComparison(client, record);
    return record;
  }
  return null;
}

/** The comparison in a dialog. */
export function showComparison(client, record) {
  const { body } = openDialog({ title: t("Before and after"), wide: true });
  body.append(renderComparison(client, record));
}

// ---------------------------------------------------------------------------
// The comparison
// ---------------------------------------------------------------------------

function cell(value) {
  if (value === null || value === undefined || value === "") return "–";
  return Array.isArray(value) ? value.join(", ") : String(value);
}

function dimensionRow(row) {
  const name = (DIMENSIONS[row.dimension] || (() => row.dimension))();
  const verdict = el("td", {}, [chip(row.verdict)]);
  if (row.by === "model") verdict.append(el("span.replay-by-model", { text: t("judged by the model") }));
  return el("tr", {}, [el("th", { text: name }), el("td", { text: cell(row.before) }), el("td", { text: cell(row.after) }), verdict]);
}

function answerColumn(label, snapshot) {
  const text = String(snapshot?.answer || "");
  return el("div.replay-answer", {}, [el("h4", { text: label }),
    el("div.replay-answer-text", { text: text.length > SHOWN_CHARS ? `${text.slice(0, SHOWN_CHARS)} …` : text || "–" })]);
}

function filesColumn(client, snapshot, sheet) {
  const box = el("div.replay-files");
  for (const file of snapshot?.files || []) {
    const source = file.url ? client.withToken(client.url(file.url)) : "";
    if (file.kind === "image" && source && file.exists) box.append(el("img.replay-thumb", { src: source, alt: file.name, loading: "lazy" }));
    box.append(el("div.muted", { text: `${file.name} · ${Math.round((file.size || 0) / 1024)} KB${file.exists ? "" : " ✗"}` }));
  }
  if (sheet?.image) box.append(el("img.replay-sheet", { src: `data:image/png;base64,${sheet.image}`, alt: sheet.file || "" }));
  return box;
}

/** The side-by-side comparison of a finished replay record. */
export function renderComparison(client, record) {
  const comparison = record.comparison || {};
  const root = el("div.replay-comparison");
  root.append(el("div.replay-summary", {}, [
    el("span", { text: t("Quality:") }), chip(comparison.verdict), el("span", { text: t("Cost:") }), chip(comparison.cost)]));
  root.append(el("table.replay-table", {}, [
    el("thead", {}, [el("tr", {}, [el("th"), el("th", { text: t("Before") }), el("th", { text: t("After") }), el("th")])]),
    el("tbody", {}, (comparison.dimensions || []).map(dimensionRow)),
  ]));
  const answer = (comparison.dimensions || []).find((row) => row.dimension === "answer")?.evidence || {};
  if (answer.similarity !== undefined && answer.similarity < 1) {
    root.append(el("p.muted", { text: t("{percent}% similar, {added} words added, {removed} removed",
      { percent: Math.round(answer.similarity * 100), added: answer.added_words || 0, removed: answer.removed_words || 0 }) }));
  }
  if (answer.judge?.reason) root.append(el("p.muted", { text: `${t("judged by the model")}: ${answer.judge.reason}` }));
  root.append(el("div.replay-sides", {}, [answerColumn(t("Before"), record.before), answerColumn(t("After"), record.after)]));
  const sheets = record.sheets || {};
  if ((record.before?.files || []).length || (record.after?.files || []).length) {
    root.append(el("div.replay-sides", {}, [filesColumn(client, record.before, sheets.before), filesColumn(client, record.after, sheets.after)]));
  }
  const permissions = (record.permissions || []).map((item) => el("li", { text: `${item.tool}: ${(REASONS[item.reason] || (() => item.reason))()}` }));
  if (permissions.length) root.append(el("h4", { text: t("Permissions") }), el("ul.replay-notes", {}, permissions));
  const notes = (record.notes || []).map((code) => el("li", { text: (NOTES[code] || (() => code))() }));
  if (notes.length) root.append(el("ul.replay-notes", {}, notes));
  const better = comparison.verdict === "better" && record.after?.message_id;
  if (better) root.append(el("p.replay-offer", { text: t("Better than the original: keep it as a conquered case?") }));
  root.append(el("div.choice-chips", {}, [
    record.source?.conversation_id ? el("button.choice-chip", { text: t("Open the original chat"), onclick: () => openChat(record.source.conversation_id) }) : null,
    el("button.choice-chip", { text: t("Open the new chat"), onclick: () => openChat(record.conversation_id) }),
    record.after?.message_id ? el(better ? "button.choice-chip.primary" : "button.choice-chip", { text: t("Pin as a conquered case"), onclick: async () => {
      try {
        await client.request(`/api/chat/${encodeURIComponent(record.conversation_id)}/turns/${encodeURIComponent(record.after.message_id)}/pin`, { method: "POST", body: {} });
        showToast(t("Pinned to your regression suite"));
      } catch (error) {
        showToast(error.message, { error: true });
      }
    } }) : null,
  ]));
  return root;
}

/** The "replay_comparison" card on the replay's answer (turn_views.js lazy cards): the record fetched, then shown. */
export async function fillCard(box, file, client) {
  await ready();
  box.append(el("div.replay-card-header", {}, [el("strong", { text: t("Before and after") }), chip(file.verdict)]));
  try {
    const record = await client.request(`/api/replay/runs/${encodeURIComponent(file.replay_id)}`);
    box.append(renderComparison(client, record));
  } catch (error) {
    box.append(el("p.muted", { text: error.message }));
  }
}
