/**
 * Pull request reviews (owner only): the forge watcher of the engine (engine/integrations/forge/watcher.py,
 * /api/forge-watch). The owner adds the repositories to watch; CarlEgid reviews each new pull / merge request (or a
 * new push to one) locally while it is idle and keeps the result as a DRAFT. Nothing is written on the forge until
 * the owner picks the findings, clicks "Post to the pull request" and confirms: then one review with line comments.
 *
 * With integrations.forge_watch.auto_merge a card also says what the repository's merge policy decided (RG-6).
 * Shown in Settings > Integrations and in the "/pr-reviews" dialog. PR titles are other people's text: shown as text.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const BASE = "/api/forge-watch";
const STATUS_LABELS = { draft: mark("draft"), posted: mark("posted"), dismissed: mark("dismissed") };

const action = (label, handler, danger = false) => el(danger ? "button.button.small.danger" : "button.button.small", {
  text: label,
  onclick: async () => { try { await handler(); } catch (error) { showToast(error.message, { error: true }); } },
});

function prLabel(draft) {
  return `${draft.repo_name} ${draft.pr_word === "MR" ? "!" : "#"}${draft.number}`;
}

/** RG-6: the merge policy's decision on the reviewed head (null while integrations.forge_watch.auto_merge is off). */
function approvalLine(approval) {
  if (!approval) return null;
  const label = approval.merged ? t("Merged by policy (rule {rule})", { rule: approval.rule })
    : approval.action === "refuse" ? t("Merge policy: never merged automatically")
      : t("Merge policy: left to you");
  const reasons = (approval.reasons || []).join("; ");
  return el(approval.merged ? "div" : "div.muted", { text: reasons ? `${label}: ${reasons}` : label });
}

/** One draft: its findings with a checkbox each, "Post to the pull request" (confirmed) and "Dismiss". */
export function draftCard(draft, client, refresh) {
  const boxes = [];
  const rows = (draft.findings || []).map((finding) => {
    const box = el("input", { type: "checkbox", checked: true, disabled: draft.status !== "draft" });
    boxes.push([finding.id, box]);
    const where = finding.path ? `${finding.path}${finding.line ? `:${finding.line}` : ""}` : "";
    const verified = finding.verification === "confirmed" ? t("confirmed") : t("not checked");
    return el("label.verification-finding", {}, [
      box,
      el(`span.severity-badge.severity-${finding.severity}`, { text: t(finding.severity) }),
      el("span.verification-finding-text", { text: finding.message }),
      where ? el("code.verification-location", { text: where }) : null,
      el("span.verification-note.muted", { text: `${(finding.reviewers || []).join(", ")} · ${verified}` }),
    ]);
  });
  const link = /^https:\/\//.test(draft.url || "")
    ? el("a", { href: draft.url, target: "_blank", rel: "noopener noreferrer", text: prLabel(draft) })
    : el("strong", { text: prLabel(draft) });
  const notes = [t(STATUS_LABELS[draft.status] || draft.status), draft.created_at?.slice(0, 16).replace("T", " ")];
  if (draft.below_threshold) notes.push(t("{count} findings below {severity} not shown", { count: draft.below_threshold, severity: t(draft.min_severity) }));
  if (draft.status === "posted") notes.push(t("{count} line comments", { count: draft.posted_comments || 0 }));
  if (draft.error) notes.push(draft.error);
  const buttons = [];
  if (draft.status === "draft" && rows.length) {
    buttons.push(action(t("Post to the pull request"), async () => {
      const chosen = boxes.filter(([, box]) => box.checked).map(([id]) => id);
      if (!chosen.length) { showToast(t("Choose at least one finding to post"), { error: true }); return; }
      const ok = await confirmDialog(t("Post the review"),
        t("Post {count} findings as comments on {pr}? Everyone who can see the pull request will read them.",
          { count: chosen.length, pr: prLabel(draft) }), t("Post"));
      if (!ok) return;
      const posted = await client.request(`${BASE}/drafts/${draft.id}/post`, { method: "POST", body: { confirm: true, finding_ids: chosen } });
      showToast(t("Review posted: {count} line comments", { count: posted.posted_comments || 0 }));
      refresh();
    }));
  }
  if (draft.status === "draft") {
    buttons.push(action(t("Dismiss"), async () => {
      await client.request(`${BASE}/drafts/${draft.id}/dismiss`, { method: "POST" });
      refresh();
    }, true));
  }
  if (draft.posted_url && /^https:\/\//.test(draft.posted_url)) {
    buttons.push(el("a", { href: draft.posted_url, target: "_blank", rel: "noopener noreferrer", text: t("Open on the forge") }));
  }
  return el("div.memory-item.forge-review-card", {}, [
    el("div", {}, [
      link, el("span", { text: ` ${draft.title || ""}` }),
      el("div.muted", { text: notes.filter(Boolean).join(" · ") }),
      approvalLine(draft.approval),
      rows.length ? el("div", {}, rows) : el("p.muted", { text: draft.ran ? t("No findings at this severity.") : t("The review did not run: {error}", { error: draft.error || draft.note || "-" }) }),
    ]),
    el("div.memory-item-actions", {}, buttons),
  ]);
}

/** The watched repositories, the form to add one and the drafts. */
export async function renderForgeWatch(section, client) {
  const refresh = async () => {
    clear(section);
    let state;
    try { state = await client.request(BASE); } catch (error) { section.append(el("p.error-box", { text: error.message })); return; }
    if (!state.enabled) {
      section.append(el("p.muted", { text: t("Pull request reviews are turned off: nothing is polled or reviewed until integrations.forge_watch.enabled is true.") }));
    }
    for (const repo of state.repos) {
      const notes = [repo.forge, repo.last_error || ""].filter(Boolean);
      section.append(el("div.memory-item", {}, [
        el("div", {}, [el("code", { text: repo.path }), el("div.muted", { text: notes.join(" · ") })]),
        el("div.memory-item-actions", {}, [action(t("Stop watching"), async () => {
          await client.request(`${BASE}/repos?path=${encodeURIComponent(repo.path)}`, { method: "DELETE" });
          refresh();
        }, true)]),
      ]));
    }
    const path = el("input", { placeholder: t("Repository folder (e.g. ~/code/project)") });
    const open = el("input", { type: "checkbox", checked: true });
    section.append(el("div.form-grid", { style: "margin-top:8px" }, [
      el("label.form-field", {}, [t("Repository"), path]),
      el("label.weekday", {}, [open, t("Also review the pull requests open now")]),
      el("div.form-row", {}, [
        action(t("Watch this repository"), async () => {
          await client.request(`${BASE}/repos`, { method: "POST", body: { path: path.value.trim(), review_open: open.checked } });
          refresh();
        }),
        state.enabled && state.repos.length ? action(t("Check now"), async () => {
          await client.request(`${BASE}/check`, { method: "POST" });
          showToast(t("Checked: the new pull requests are reviewed when CarlEgid is idle"));
          refresh();
        }) : null,
      ]),
    ]));
    if (state.queue.length) section.append(el("p.muted", { text: t("{count} pull requests waiting for a review", { count: state.queue.length }) }));
    for (const draft of state.drafts) section.append(draftCard(draft, client, refresh));
  };
  await refresh();
}

/** Settings > Integrations (owner only). */
export async function renderForgeWatchSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Pull request reviews") }),
    el("p.muted", { text: t("CarlEgid reviews the new pull requests of the repositories you watch, on this computer and only while it runs. The result is a draft here: it is posted as comments only when you click Post.") }),
    section);
  await renderForgeWatch(section, client);
}

/** The "/pr-reviews" dialog. */
export function openForgeReviewsDialog(client) {
  const dialog = openDialog({ title: t("Pull request reviews"), wide: true });
  const section = el("div");
  dialog.body.append(section);
  renderForgeWatch(section, client);
  return dialog;
}
