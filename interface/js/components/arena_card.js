/**
 * Arena card: the attempts of an arena (or of an isolated delegation) shown in the chat.
 *
 * Every attempt worked in an isolated copy of the project; the card shows them ranked by
 * score with status, tests, lint, judge summary and a diff viewer. "Apply this attempt" writes
 * the changes into the project after the usual permission dialog (with a restore point that
 * "Undo changes" reverts); "Discard all" forgets them. The state is read from the engine, so
 * the card is correct also when the chat is reloaded later.
 * Best-of-N cards (kind "best_of_n") and tree-search cards (kind "tree_search", nodes of the search): attempt 1 is
 * the turn itself, one attempt is always applied and the automatic pick is marked; "Apply this attempt" switches the
 * project to another attempt.
 * A ready isolated run whose chat holds other ready runs for the same project also offers "Merge with the other ready
 * runs" (arena_merge.js): one at a time, conflicts resolved keeping both changes, the report shown in the card.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { renderMergeReport } from "./arena_merge.js";
import { PermissionDialog } from "./permission_dialog.js";
import { commentableLine, diffLineReader } from "./review_comments.js";
import { showToast } from "./toast.js";

const POLL_INTERVAL_MS = 4000;
const SWITCHABLE_KINDS = ["best_of_n", "tree_search"];
const SCORED_KINDS = ["arena", ...SWITCHABLE_KINDS];
const STATUS_LABELS = {
  running: mark("running"), ready: mark("waiting for your choice"), applied: mark("applied"),
  discarded: mark("discarded"), failed: mark("no usable attempt"),
};
const FILE_STATUS_LABELS = { added: mark("added"), modified: mark("modified"), deleted: mark("deleted") };
const ATTEMPT_STATUS_LABELS = {
  pending: mark("waiting"), running: mark("running"), done: mark("completed"), timeout: mark("time budget exhausted"),
  failed: mark("failed"),
};

/**
 * Renders a unified diff with coloured lines. options.commentable ({ prefix }): a click on a line writes an inline
 * comment sent with the next message (review_comments.js; prefix goes before the diff's paths).
 */
export function renderDiff(diff, options = {}) {
  const pre = el("pre.arena-diff");
  const reader = options.commentable ? diffLineReader(options.commentable.prefix || "") : null;
  for (const line of (diff || "").split("\n")) {
    let kind = "";
    if (line.startsWith("+++") || line.startsWith("---")) kind = ".file";
    else if (line.startsWith("@@")) kind = ".hunk";
    else if (line.startsWith("+")) kind = ".added";
    else if (line.startsWith("-")) kind = ".removed";
    const span = el(`span.diff-line${kind}`, { text: line || " " });
    pre.append(span);
    const where = reader ? reader(line) : null;
    if (where) commentableLine(span, where);
  }
  return pre;
}

export class ArenaCard {
  constructor(attachment, client) {
    this.client = client;
    this.arenaId = attachment.arena_id;
    this.kind = attachment.arena_kind || "arena";
    this.permissions = new PermissionDialog(client);
    this.openDiffs = new Set();
    this.busy = false;
    this.mergeStatus = "";
    this.mergeReport = null;
    this.title = el("strong", {
      text: this.kind === "team" ? t("Team task: changes")
        : this.kind === "delegate" ? t("Isolated work: changes to review")
          : this.kind === "best_of_n" ? t("Best of N: attempts compared")
            : this.kind === "tree_search" ? t("Tree search: partial attempts explored") : t("Arena: attempts to compare"),
    });
    this.status = el("span.arena-status");
    this.body = el("div.arena-body", {}, [el("p.muted", { text: t("Loading...") })]);
    this.root = el("div.arena-card", {}, [
      el("div.arena-header", {}, [icon(ICONS.bolt), this.title, this.status]),
      this.body,
    ]);
    this.load();
  }

  async load() {
    try {
      this.render(await this.client.arena(this.arenaId));
    } catch (error) {
      this.body.replaceChildren(el("p.muted", { text: t("Arena not available: {error}", { error: error.message }) }));
    }
  }

  render(arena) {
    this.arena = arena;
    this.status.textContent = t(STATUS_LABELS[arena.status] || arena.status);
    this.status.className = `arena-status ${arena.status}`;
    const actionable = (arena.status === "ready" || arena.switchable) && !this.busy;
    const rows = arena.attempts.map((attempt) => this.renderAttempt(attempt, arena, actionable));
    const notes = [];
    if (arena.baseline_tests) {
      notes.push(t("Tests before the attempts: {passed} passed, {failed} failed, {errors} errors",
        { passed: arena.baseline_tests.passed, failed: arena.baseline_tests.failed, errors: arena.baseline_tests.errors }));
    }
    const totalSeconds = arena.attempts.reduce((sum, attempt) => sum + (Number(attempt.duration_s) || 0), 0);
    if (SCORED_KINDS.includes(arena.kind) && arena.status !== "running" && totalSeconds > 0) {
      notes.push(t("{count} attempts in {seconds} s", { count: arena.attempts.length, seconds: Math.round(totalSeconds) }));
    }
    if (arena.auto_pick) {
      notes.push(t("CarlEgid picked attempt {number} automatically", { number: arena.auto_pick }));
    } else if (arena.validated === false && arena.status !== "running") {
      notes.push(t("No attempt passed the mandatory checks (no new failing test, the reproduction test, a run without errors): none is validated."));
    }
    if (arena.status === "applied" && SWITCHABLE_KINDS.includes(arena.kind)) {
      notes.push(t("Attempt {number} is applied to the project; you can apply another attempt instead.",
        { number: arena.applied_attempt }));
    } else if (arena.status === "applied" && arena.message === "merged") {
      notes.push(t("Merged with the other runs (restore point {checkpoint}): \"Undo changes\" reverts the whole merge.",
        { checkpoint: arena.checkpoint_id ?? "-" }));
    } else if (arena.status === "applied") {
      notes.push(t("Attempt {number} was applied (restore point {checkpoint}): \"Undo changes\" reverts it.",
        { number: arena.applied_attempt, checkpoint: arena.checkpoint_id ?? "-" }));
    }
    if (arena.status === "discarded") notes.push(t("All the attempts were discarded: the project is unchanged."));
    const others = arena.merge_with?.length || 0;
    const footer = el("div.arena-footer", {}, [
      actionable && arena.status === "ready" && others
        ? el("button.button.small.accent", { text: t("Merge with the other ready runs ({count})", { count: others }),
          title: t("One at a time: conflicts resolved keeping both changes, the tests after each run"),
          onclick: () => this.merge() }) : null,
      actionable && arena.status === "ready"
        ? el("button.button.small.danger", { text: t("Discard all"), onclick: () => this.discard() }) : null,
    ]);
    this.body.replaceChildren(
      el("p.arena-task", { text: arena.task.length > 280 ? `${arena.task.slice(0, 280)}...` : arena.task }),
      ...notes.map((text) => el("p.muted", { text })),
      el("div.arena-attempts", {}, rows),
      footer,
      ...(this.mergeStatus ? [el("p.muted.arena-merge-status", { text: this.mergeStatus })] : []),
      ...(this.mergeReport ? [renderMergeReport(this.mergeReport)] : []),
    );
    clearTimeout(this.pollTimer);
    if (arena.status === "running") this.pollTimer = setTimeout(() => this.root.isConnected && this.load(), POLL_INTERVAL_MS);
  }

  renderAttempt(attempt, arena, actionable) {
    const best = arena.best_attempt === attempt.number && arena.attempts.length > 1;
    const applied = arena.applied_attempt === attempt.number;
    const tests = attempt.tests_ran
      ? t("tests {passed}/{total}", {
        passed: attempt.tests_passed, total: attempt.tests_passed + attempt.tests_failed + attempt.tests_errors })
      : t("tests not run");
    const facts = [
      t(ATTEMPT_STATUS_LABELS[attempt.status] || attempt.status),
      tests,
      t("lint errors {count}", { count: attempt.lint_errors }),
      t("{count} diff lines", { count: attempt.diff_lines }),
      t("{seconds} s", { seconds: Math.round(attempt.duration_s) }),
    ];
    if (attempt.cross_ran) {
      facts.splice(2, 0, t("other attempts' tests {passed}/{total}",
        { passed: attempt.cross_passed, total: attempt.cross_passed + attempt.cross_failed }));
    }
    if (attempt.critic_rating != null) facts.push(t("critic {rating}/10", { rating: attempt.critic_rating }));
    if (attempt.not_eligible && attempt.files?.length && arena.status !== "running") facts.push(t("not verified"));
    const diffHost = el("div.arena-diff-host");
    const toggle = el("button.button.small", {
      text: t("Show diff"),
      disabled: !attempt.diff,
      onclick: () => {
        if (this.openDiffs.has(attempt.number)) this.openDiffs.delete(attempt.number);
        else this.openDiffs.add(attempt.number);
        this.fillDiff(diffHost, toggle, attempt);
      },
    });
    this.fillDiff(diffHost, toggle, attempt);
    const files = (attempt.files || []).map((file) => `${file.path} (${t(FILE_STATUS_LABELS[file.status] || file.status)})`).join(", ");
    return el(`div.arena-attempt${best ? ".best" : ""}${applied ? ".applied" : ""}`, {}, [
      el("div.arena-attempt-head", {}, [
        el("span.arena-number", {
          text: SWITCHABLE_KINDS.includes(arena.kind) && attempt.number === 1 ? t("This turn's changes")
            : !SCORED_KINDS.includes(arena.kind) ? t("Changes") : t("Attempt {number}", { number: attempt.number }),
        }),
        !SCORED_KINDS.includes(arena.kind) ? null
          : el("span.arena-score", { text: t("score {score}", { score: attempt.score }) }),
        best ? el("span.arena-badge", { text: t("best") }) : null,
        applied ? el("span.arena-badge.applied", { text: t("applied") }) : null,
      ]),
      el("div.arena-facts.muted", { text: facts.join(" · ") }),
      files ? el("div.arena-files.muted", { text: files }) : null,
      attempt.skipped_files?.length
        ? el("div.arena-files.muted", { text: t("Not included (binary or too large): {files}", { files: attempt.skipped_files.join(", ") }) })
        : null,
      attempt.judge_summary
        ? el("p.arena-judge", { text: t("Judge {rating}/10: {summary}", { rating: attempt.judge_rating ?? "?", summary: attempt.judge_summary }) })
        : null,
      attempt.error ? el("p.arena-error", { text: attempt.error }) : null,
      el("div.arena-actions", {}, [
        toggle,
        actionable && attempt.files?.length && !applied
          ? el("button.button.small.accent", { text: t("Apply this attempt"), onclick: () => this.apply(attempt.number) })
          : null,
      ]),
      diffHost,
    ]);
  }

  fillDiff(host, toggle, attempt) {
    const open = this.openDiffs.has(attempt.number);
    toggle.textContent = open ? t("Hide diff") : t("Show diff");
    host.replaceChildren(open ? renderDiff(attempt.diff, { commentable: {} }) : "");
  }

  setBusy(busy) {
    this.busy = busy;
    if (this.arena) this.render(this.arena);
  }

  /** Apply through the normal permission system: the engine sends a permission request in the stream. */
  async apply(number) {
    this.setBusy(true);
    const requestIds = new Set();      // only the dialogs of this request are closed at the end (not the chat's)
    try {
      await this.client.applyArena(this.arenaId, number, (event) => {
        switch (event.type) {
          case "permission_request":
            event.summary = tEngine(event.summary, event.summary_key, event.summary_params);
            event.warning = event.warning ? tEngine(event.warning, event.warning_key, event.warning_params) : "";
            requestIds.add(event.request_id);
            this.permissions.show(event);
            break;
          case "permission_resolved":
            requestIds.delete(event.request_id);
            this.permissions.dismiss(event.request_id);
            break;
          case "arena_update":
            this.arena = event.arena;
            if (event.denied) showToast(t("Permission denied: nothing was applied"));
            if (event.applied) showToast(t("Attempt applied: {count} files changed", { count: event.applied.length }));
            break;
          case "error":
            showToast(tEngine(event.text, event.key, event.params), { error: true });
            break;
          default:
            break;
        }
      });
    } catch (error) {
      showToast(t("Attempt not applied: {error}", { error: error.message }), { error: true });
    } finally {
      requestIds.forEach((id) => this.permissions.dismiss(id));
      this.busy = false;
      await this.load();
    }
  }

  /** Merges this run with the chat's other ready runs (the permission dialog first), then shows the report. */
  async merge() {
    this.mergeStatus = t("Merging the runs...");
    this.mergeReport = null;
    this.setBusy(true);
    const requestIds = new Set();
    try {
      await this.client.mergeArena(this.arenaId, [], (event) => {
        switch (event.type) {
          case "permission_request":
            event.summary = tEngine(event.summary, event.summary_key, event.summary_params);
            event.warning = event.warning ? tEngine(event.warning, event.warning_key, event.warning_params) : "";
            requestIds.add(event.request_id);
            this.permissions.show(event);
            break;
          case "permission_resolved":
            requestIds.delete(event.request_id);
            this.permissions.dismiss(event.request_id);
            break;
          case "status":
            this.mergeStatus = tEngine(event.text, event.key, event.params);
            this.render(this.arena);
            break;
          case "arena_update":
            if (event.denied) showToast(t("Permission denied: nothing was applied"));
            if (event.merge) this.mergeReport = event.merge;
            break;
          case "error":
            showToast(tEngine(event.text, event.key, event.params), { error: true });
            break;
          default:
            break;
        }
      });
    } catch (error) {
      showToast(t("Runs not merged: {error}", { error: error.message }), { error: true });
    } finally {
      requestIds.forEach((id) => this.permissions.dismiss(id));
      this.mergeStatus = "";
      this.busy = false;
      await this.load();
    }
  }

  async discard() {
    this.setBusy(true);
    try {
      this.arena = await this.client.discardArena(this.arenaId);
    } catch (error) {
      showToast(t("Attempts not discarded: {error}", { error: error.message }), { error: true });
    }
    this.setBusy(false);
  }
}

/** Element of the card for an "arena" chat attachment. */
export function renderArenaCard(attachment, client) {
  return new ArenaCard(attachment, client).root;
}
