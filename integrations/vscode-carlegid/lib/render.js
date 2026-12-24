/**
 * Formatting and HTML helpers of the CarlEgid panel in VS Code.
 *
 * Shared by the extension (status bar, tree views) and the chat webview (loaded there as a plain script: it then
 * defines window.CarlEgidRender). Every helper returns a string; HTML helpers escape every value that comes from
 * the engine or the model. Buttons carry data-action attributes: the webview script wires them.
 *
 * `t(template, params)` is the translator (lib/l10n.js); without one the English template is filled in.
 * The formatting rules are the ones of the web interface (interface/js/components/activity_line.js).
 *
 * The ask_user questions and the learning cards ("Learned", "Make this a rule?") are lib/question_cards.js
 * (window.CarlEgidQuestionCards in the webview, loaded before this script); their helpers are re-exported here.
 *
 * The Markdown of the answers is lib/markdown_lite.js (window.CarlEgidMarkdown in the webview, loaded before this
 * script), shared with the browser extension.
 *
 * Pure module: no VS Code and no DOM dependency (tested with `node --test`).
 */

(function (root, factory) {
  const node = typeof module === "object" && module.exports;
  const api = node ? factory(require("./markdown_lite.js"), require("./question_cards.js"), require("./agent_lists.js"),
    require("./tour_view.js"), require("./delivery_lines.js"))
    : factory(root.CarlEgidMarkdown, root.CarlEgidQuestionCards, root.CarlEgidAgentLists, root.CarlEgidTourView,
      root.CarlEgidDeliveryLines);
  if (node) module.exports = api;
  else root.CarlEgidRender = api;
}(typeof self !== "undefined" ? self : this, (Markdown, Cards, AgentLists, Tour, Lines) => {
  "use strict";

  const CONTEXT_WARNING = 0.8;
  const CONTEXT_DANGER = 0.95;

  function fill(text, params) {
    return params ? String(text).replace(/\{(\w+)\}/g, (match, name) => (name in params ? String(params[name]) : match)) : String(text);
  }

  const identity = (text, params) => fill(text, params);

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  const attr = escapeHtml;

  // ---------------------------------------------------------------------------
  // Numbers
  // ---------------------------------------------------------------------------

  function trimZero(text) {
    return text.endsWith(".0") ? text.slice(0, -2) : text;
  }

  /** 830 -> "830", 1234 -> "1.2k", 16384 -> "16k", 2500000 -> "2.5M". */
  function formatTokens(value) {
    const n = Math.max(0, Math.round(Number(value) || 0));
    if (n < 1000) return String(n);
    if (n < 10000) return `${trimZero((n / 1000).toFixed(1))}k`;
    if (n < 999500) return `${Math.round(n / 1000)}k`;
    if (n < 10000000) return `${trimZero((n / 1000000).toFixed(1))}M`;
    return `${Math.round(n / 1000000)}M`;
  }

  /** 7.4 -> "7s", 125 -> "2m 05s", 3720 -> "1h 02m". */
  function formatDuration(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    if (total < 60) return `${total}s`;
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    if (hours) return `${hours}h ${String(minutes).padStart(2, "0")}m`;
    return `${minutes}m ${String(total % 60).padStart(2, "0")}s`;
  }

  function formatRate(value) {
    const rate = Number(value) || 0;
    if (rate <= 0) return "";
    return rate >= 10 ? String(Math.round(rate)) : trimZero(rate.toFixed(1));
  }

  /** "" (fine), "warning" (>80%), "danger" (>95%). */
  function contextLevel(used, window) {
    if (!window || !used) return "";
    const ratio = used / window;
    if (ratio > CONTEXT_DANGER) return "danger";
    return ratio > CONTEXT_WARNING ? "warning" : "";
  }

  /** Share of the context in use, 0-1 (null without a known context size): the ring of the input box. */
  function contextFraction(used, window) {
    if (!window || !used) return null;
    return Math.max(0, Math.min(1, Number(used) / Number(window)));
  }

  /** "9.8k/16k" (empty without a known context size). */
  function formatContext(used, window) {
    if (!window || !used) return "";
    const n = Math.round(Number(used) || 0);
    const shown = n >= 1000 && n < 100000 ? `${trimZero((n / 1000).toFixed(1))}k` : formatTokens(n);
    return `${shown}/${formatTokens(window)}`;
  }

  // ---------------------------------------------------------------------------
  // Activity line ("✻ Thinking… 34s · ↓ 1.2k tokens · 9.8k/16k")
  // ---------------------------------------------------------------------------

  const PHASE_TEXTS = {
    queued: "Queued…",
    loading_model: "Loading the model…",
    reading_prompt: "Reading the prompt…",
    thinking: "Thinking…",
    writing: "Writing…",
    working: "Working…",
    waiting_permission: "Waiting for your permission…",
    waiting_gpu: "Waiting for the GPU…",
    compacting: "Compacting the context…",
    verifying: "Verifying…",
    reviewing: "Reviewing the result…",
    done: "Done",
  };

  function phaseText(activity, t = identity) {
    const phase = String((activity && activity.phase) || "working");
    if (phase.startsWith("tool:")) return t("Running {name}…", { name: activity.tool || phase.slice(5) });
    if ((phase === "verifying" || phase === "reviewing") && (activity.detail || activity.progress)) {
      const progress = activity.progress && activity.progress.total ? `${activity.progress.done}/${activity.progress.total}` : "";
      const detail = [activity.detail, progress].filter(Boolean).join(" ");
      return phase === "verifying" ? t("Verifying: {detail}…", { detail }) : t("Reviewing: {detail}…", { detail });
    }
    return t(PHASE_TEXTS[phase] || PHASE_TEXTS.working);
  }

  /** Parts of the line: {phase, elapsed, tokens, thinking, context, level}; extraSeconds = time since the event arrived. */
  function activityParts(activity, t = identity, extraSeconds = 0) {
    if (!activity) return null;
    const used = activity.context_used || activity.prompt_tokens;
    return {
      phase: phaseText(activity, t),
      elapsed: formatDuration((Number(activity.elapsed_s) || 0) + (activity.phase === "done" ? 0 : extraSeconds)),
      tokens: activity.output_tokens ? `↓ ${t("{count} tokens", { count: formatTokens(activity.output_tokens) })}` : "",
      thinking: activity.thinking_tokens ? t("{count} thinking", { count: formatTokens(activity.thinking_tokens) }) : "",
      context: formatContext(used, activity.num_ctx),
      fraction: contextFraction(used, activity.num_ctx),
      level: contextLevel(used, activity.num_ctx),
      label: String(activity.phase || "").startsWith("tool:") && activity.label ? String(activity.label) : "",
    };
  }

  /** "✻ Thinking… 34s · ↓ 1.2k tokens · 9.8k/16k" */
  function activityLine(activity, t = identity, extraSeconds = 0) {
    const parts = activityParts(activity, t, extraSeconds);
    if (!parts) return "";
    return `✻ ${parts.phase} ${[parts.elapsed, parts.tokens, parts.context].filter(Boolean).join(" · ")}`
      + (parts.label ? ` — ${parts.label}` : "");
  }

  /** Compact text for the status bar: "Thinking… 34s · ↓1.2k · 9.8k/16k". */
  function statusText(activity, t = identity, extraSeconds = 0) {
    const parts = activityParts(activity, t, extraSeconds);
    if (!parts) return "";
    const tokens = activity.output_tokens ? `↓${formatTokens(activity.output_tokens)}` : "";
    return `${parts.phase} ${[parts.elapsed, tokens, parts.context].filter(Boolean).join(" · ")}`;
  }

  /** "34s · 2.1k tokens · 12 t/s" (end of a turn). */
  function turnFooter(stats, t = identity) {
    if (!stats) return "";
    const parts = [formatDuration(stats.elapsed_s)];
    if (stats.output_tokens) parts.push(t("{count} tokens", { count: formatTokens(stats.output_tokens) }));
    const rate = formatRate(stats.tokens_per_s);
    if (rate) parts.push(`${rate} t/s`);
    const auto = stats.effort && stats.effort.requested === "auto" && stats.effort.effort;
    if (auto) parts.push(t("Auto: {effort}", { effort: auto }));
    return parts.join(" · ");
  }

  // ---------------------------------------------------------------------------
  // Markdown (small and safe: everything is escaped first)
  // ---------------------------------------------------------------------------

  // A path in inline code (`src/calc.py`, `calc.py:12`) becomes a link that opens the file at that line
  const FILE_REF = /^(?:\.{0,2}\/)?[\w@.-]+(?:\/[\w@.-]+)*\.[A-Za-z0-9]{1,10}(?::(\d+))?(?::\d+)?$/;

  function codeSpan(content) {
    // content is already escaped: the path is matched on the visible text
    const plain = content.replace(/&amp;/g, "&");
    const ref = plain.match(FILE_REF);
    if (!ref || /^\d/.test(plain) || plain.includes("..") && !plain.startsWith("../")) return `<code>${content}</code>`;
    const path = plain.replace(/(?::\d+){1,2}$/, "");
    return `<code class="file-link" data-action="open-file" data-path="${attr(path)}" data-line="${attr(ref[1] || "1")}" title="${attr(path)}">${content}</code>`;
  }

  /** A link opens through the extension (data-action), never inside the webview. */
  function linkTag(url) {
    return `<a href="#" data-action="open-link" data-href="${url}" title="${url}">`;
  }

  /** A code block with its bar: language, Copy, Open in editor (the editor is the canvas of VS Code). */
  function codeBlock(code, language, t) {
    const label = language ? `<span class="code-language">${escapeHtml(language)}</span>` : "<span></span>";
    return `<div class="code-block"><div class="code-bar">${label}<span class="code-actions">`
      + `<button type="button" class="code-action" data-action="copy-code">${escapeHtml(t("Copy"))}</button>`
      + `<button type="button" class="code-action" data-action="open-code"${language ? ` data-language="${attr(language)}"` : ""}>${escapeHtml(t("Open in editor"))}</button>`
      + `</span></div><pre class="code"${language ? ` data-language="${attr(language)}"` : ""}><code>${escapeHtml(code)}</code></pre></div>`;
  }

  /** The answer's Markdown (lib/markdown_lite.js) with the links, file paths and code blocks of VS Code. */
  function markdownLite(text, t = identity) {
    return Markdown.render(text, { link: linkTag, codeSpan, codeBlock: (code, language) => codeBlock(code, language, t) });
  }

  // ---------------------------------------------------------------------------
  // Cards
  // ---------------------------------------------------------------------------

  function button(action, label, data = {}, kind = "") {
    const extra = Object.entries(data).map(([key, value]) => ` data-${key}="${attr(value)}"`).join("");
    return `<button type="button" class="btn${kind ? ` ${kind}` : ""}" data-action="${attr(action)}"${extra}>${escapeHtml(label)}</button>`;
  }

  function fileLink(file, line, text) {
    if (!file) return escapeHtml(text || "");
    return `<a href="#" data-action="open-file" data-path="${attr(file)}" data-line="${attr(line || 1)}">${escapeHtml(text || `${file}${line ? `:${line}` : ""}`)}</a>`;
  }

  const PLAN_STATUS = { pending: "Waiting for your approval", approved: "Approved", discarded: "Discarded" };

  /** Steps of a plan text: numbered or bulleted lines ({text, level}). */
  function planSteps(text) {
    const steps = [];
    for (const line of String(text || "").split(/\r?\n/)) {
      const match = line.match(/^(\s*)(?:\d+[.)]|[-*+])\s+(.*\S)/);
      if (match) steps.push({ text: match[2].replace(/\*\*/g, ""), level: Math.floor(match[1].replace(/\t/g, "  ").length / 2) });
    }
    return steps;
  }

  /** Plan card: Approve and run / Edit plan / Discard (Restore when discarded). */
  function renderPlanCard(plan, t = identity, options = {}) {
    const status = plan.status || "pending";
    const data = { message: plan.message_id || "", attachment: plan.id || "" };
    const interactive = Boolean(plan.message_id && plan.id) && !options.readOnly;
    let actions = "";
    if (interactive && status !== "discarded") {
      actions = button("plan-approve", status === "approved" ? t("Run again") : t("Approve and run"), data, "primary")
        + button("plan-edit", t("Edit plan"), data)
        + button("plan-discard", t("Discard"), data, "danger");
    } else if (interactive) {
      actions = button("plan-restore", t("Restore the plan"), data);
    }
    return `<div class="card plan-card status-${attr(status)}" data-card="${attr(plan.id || "")}">`
      + `<div class="card-header"><strong>${escapeHtml(t("Plan"))}</strong>`
      + `<span class="badge status-${attr(status)}">${escapeHtml(t(PLAN_STATUS[status] || PLAN_STATUS.pending))}</span></div>`
      + `<div class="card-body markdown">${markdownLite(plan.text || "", t)}</div>`
      + (actions ? `<div class="card-actions">${actions}</div>` : "")
      + "</div>";
  }

  const VERIFICATION_STATUS = { ok: "Verified", issues: "Issues found", unverified: "Not verified" };

  function testsSummary(tests, t) {
    if (!tests || !tests.ran) return t("Tests not run");
    const parts = [t("{count} passed", { count: tests.passed || 0 })];
    if (tests.failed) parts.push(t("{count} failed", { count: tests.failed }));
    if (tests.ran && !tests.after_last_change) parts.push(t("not after the last change"));
    return parts.join(", ");
  }

  /** Verification card (engine/agents/review/card.py): status, tests, deterministic checks, findings with file:line. */
  function renderVerificationCard(card, t = identity) {
    const status = card.status || "unverified";
    const rows = [`<li><span class="label">${escapeHtml(t("Tests"))}</span> ${escapeHtml(testsSummary(card.tests, t))}</li>`];
    const regressions = (card.tests && card.tests.regressions) || [];
    if (regressions.length) {
      rows.push(`<li class="bad"><span class="label">${escapeHtml(t("Regressions"))}</span> ${escapeHtml(regressions.slice(0, 6).join(", "))}</li>`);
    }
    const staticProblems = (card.static && card.static.problems) || [];
    if (card.static) {
      rows.push(`<li><span class="label">${escapeHtml(t("Static checks"))}</span> ${escapeHtml(staticProblems.length
        ? t("{count} new problems", { count: staticProblems.length }) : t("no new problems"))}</li>`);
    }
    const security = card.security || null;
    if (security) {
      const count = (security.sast || []).length + (security.secrets || []).filter((s) => !s.allowed).length
        + (security.dependencies || []).length;
      rows.push(`<li${count ? " class=\"bad\"" : ""}><span class="label">${escapeHtml(t("Security"))}</span> ${escapeHtml(count
        ? t("{count} findings", { count }) : t("nothing found"))}</li>`);
    }
    const unmet = (card.requirements || []).filter((r) => r.status === "unmet");
    if (unmet.length) {
      rows.push(`<li class="bad"><span class="label">${escapeHtml(t("Requirements not met"))}</span> ${escapeHtml(unmet.map((r) => r.text).slice(0, 4).join("; "))}</li>`);
    }
    const located = [
      ...staticProblems.map((p) => ({ file: p.file, line: p.line, text: `${p.code ? `${p.code} ` : ""}${p.message || ""}` })),
      ...((security && security.sast) || []).map((p) => ({ file: p.file, line: p.line, text: p.message })),
      ...(card.findings || []).map((f) => ({ file: f.file, line: f.line, text: f.message, severity: f.severity })),
    ].filter((item) => item.text);
    const findings = located.slice(0, 8).map((item) => `<li>${item.file ? `${fileLink(item.file, item.line)} ` : ""}${escapeHtml(item.text)}</li>`).join("");
    const review = card.review && card.review.ran && card.review.summary
      ? `<p class="muted">${escapeHtml(t("Review"))}: ${escapeHtml(card.review.summary)}</p>` : "";
    const problems = (card.problems || []).slice(0, 4).map((p) => `<li>${escapeHtml(String(p).slice(0, 300))}</li>`).join("");
    return `<div class="card verification-card status-${attr(status)}">`
      + `<div class="card-header"><strong>${escapeHtml(t("Verification"))}</strong>`
      + `<span class="muted">${escapeHtml(card.level || "")}</span>`
      + `<span class="badge status-${attr(status)}">${escapeHtml(t(VERIFICATION_STATUS[status] || VERIFICATION_STATUS.unverified))}</span></div>`
      + `<ul class="rows">${rows.join("")}</ul>`
      + (findings ? `<details open><summary>${escapeHtml(t("Problems with a location ({count})", { count: located.length }))}</summary><ul class="findings">${findings}</ul></details>` : "")
      + (problems ? `<ul class="problems">${problems}</ul>` : "")
      + review
      + "</div>";
  }

  const TEST_STATUS = { passed: "Tests passed", failed: "Tests failed", not_run: "Tests not run", stale: "Tests not run after the last change" };

  /** Delivery report (engine/agents/review/delivery.py): files with +/-, tests, limits, undo. */
  function renderDeliveryCard(report, t = identity) {
    const files = (report.files || []).map((file) => `<li>${button("open-diff", file.path, { path: file.path }, "link")}`
      + ` <span class="added">+${escapeHtml(file.added === null || file.added === undefined ? "?" : file.added)}</span>`
      + ` <span class="removed">−${escapeHtml(file.removed === null || file.removed === undefined ? "?" : file.removed)}</span>`
      + `${file.new ? ` <span class="badge">${escapeHtml(t("new"))}</span>` : ""}${file.deleted ? ` <span class="badge">${escapeHtml(t("deleted"))}</span>` : ""}</li>`).join("");
    const tests = report.tests || {};
    const limits = (report.limits || []).slice(0, 8).map((item) => `<li>${escapeHtml(item.text || item.kind || "")}</li>`).join("");
    const tries = (report.try || []).map((item) => `<li><code>${escapeHtml(item.command)}</code></li>`).join("");
    // EV-1: the requested properties of a deliverable, the lines of lib/delivery_lines.js (web, terminal alike)
    const goal = report.goal || {};
    const propertyLines = Lines && (goal.properties || []).length
      ? Lines.deliveryLines({ properties: goal.properties, outcome: goal.outcome, files: report.files || [] }, t, { state: false }) : [];
    const properties = propertyLines.map((line) => `<p class="delivery-line ${attr(line.tone)}">${escapeHtml(line.text)}</p>`
      + (line.items ? `<ul class="delivery-rerun">${line.items.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>` : "")).join("");
    const checkpoint = report.undo && report.undo.checkpoint;
    const actions = button("open-review", t("Review the changes"), {}, "primary")
      + (checkpoint ? button("undo-turn", t("Undo this turn"), { checkpoint }, "danger") : "");
    return `<div class="card delivery-card">`
      + `<div class="card-header"><strong>${escapeHtml(t("Delivery report"))}</strong>`
      + (files || !properties ? `<span class="badge status-${attr(tests.status || "not_run")}">${escapeHtml(t(TEST_STATUS[tests.status] || TEST_STATUS.not_run))}</span>` : "")
      + "</div>" + properties
      + (files ? `<ul class="files">${files}</ul>` : "")
      + (limits ? `<details><summary>${escapeHtml(t("Known limits"))}</summary><ul>${limits}</ul></details>` : "")
      + (tries ? `<details><summary>${escapeHtml(t("Try it"))}</summary><ul>${tries}</ul></details>` : "")
      + (Tour ? Tour.tourHtml(report.tour, t) : "")          // GRK-02 (lib/tour_view.js): agent.delivery_tour
      + `<div class="card-actions">${actions}</div>`
      + "</div>";
  }

  const CHECK_ICONS = { completed: "✓", met: "✓", in_progress: "◐", pending: "○", unchecked: "○", unmet: "✗", cancelled: "–" };

  /** Todo list / requirements checklist. */
  function renderChecklist(card, t = identity) {
    const title = card.kind === "requirements" ? t("Requirements") : t("Todo list");
    const items = (card.items || []).map((item) => `<li class="check-${attr(item.status || "pending")}">`
      + `<span class="check">${CHECK_ICONS[item.status] || "○"}</span> ${escapeHtml(item.text || "")}</li>`).join("");
    return `<div class="card checklist-card" data-kind="${attr(card.kind)}"><div class="card-header"><strong>${escapeHtml(title)}</strong></div>`
      + `<ul class="checklist">${items}</ul></div>`;
  }

  const GRANT_LABELS = { allow_turn: "Allow for this turn", allow_hour: "Allow for 1 hour", allow_project: "Allow for this project" };
  const IMPACT_KEYS = ["writes_outside", "deletes_outside", "reads_outside", "hosts", "packages", "git_remote", "processes"];

  /**
   * Permission request: the decisions the engine accepts for it, each one an explicit button.
   * Destructive actions: only "Yes, do it" (confirm_destructive) or "No" (deny).
   */
  function renderPermission(event, t = identity) {
    const data = { request: event.request_id || "" };
    const warning = event.warning ? `<p class="warning">${escapeHtml(event.warning)}</p>` : "";
    let buttons;
    let details = "";
    if (event.destructive) {
      details = (event.destructive.items || []).map((item) => `<div class="destructive-item"><strong>${escapeHtml(item.title || "")}</strong>`
        + (item.command ? ` <code>${escapeHtml(item.command)}</code>` : "")
        + ((item.lines || []).length ? `<pre>${escapeHtml(item.lines.slice(0, 20).join("\n"))}</pre>` : "") + "</div>").join("");
      buttons = button("permission", t("No"), { ...data, decision: "deny" })
        + button("permission", t("Yes, do it"), { ...data, decision: "confirm_destructive" }, "danger");
    } else {
      const impact = event.impact || null;
      if (impact) {
        const rows = IMPACT_KEYS.filter((key) => (impact[key] || []).length)
          .map((key) => `<li><span class="label">${escapeHtml(key.replace(/_/g, " "))}</span> ${(impact[key] || []).slice(0, 8).map((item) => `<code>${escapeHtml(item)}</code>`).join(" ")}</li>`);
        details = rows.length ? `<ul class="impact">${rows.join("")}</ul>` : `<p class="muted">${escapeHtml(t("Stays inside the project and the chat folders."))}</p>`;
      }
      const grants = (impact && impact.grants) || [];
      buttons = button("permission", t("Deny"), { ...data, decision: "deny" }, "danger")
        + button("permission", t("Always allow in this chat"), { ...data, decision: "allow_always" })
        + (event.folder ? button("permission", t("Always allow in this folder"), { ...data, decision: "allow_folder" }) : "")
        + (event.scope && event.scope.label   // a narrower "always allow" offered by the tool: one chat, one site
          ? button("permission", event.scope.kind === "chat" ? t("Always allow for {chat}", { chat: event.scope.label })
            : t("Always allow on {site}", { site: event.scope.label }), { ...data, decision: "allow_scope" })
          : "")
        + grants.filter((grant) => GRANT_LABELS[grant]).map((grant) => button("permission", t(GRANT_LABELS[grant]), { ...data, decision: grant })).join("")
        + (grants.includes("allow_command")
          ? button("permission", t("Allow this command"), { ...data, decision: "allow_command" }, "primary")
          : button("permission", t("Allow once"), { ...data, decision: "allow_once" }, "primary"));
    }
    return `<div class="card permission-card" data-request="${attr(event.request_id || "")}">`
      + `<div class="card-header"><strong>${escapeHtml(t("CarlEgid asks for permission"))}</strong><code>${escapeHtml(event.tool || "")}</code></div>`
      + warning + details
      + `<pre class="summary">${escapeHtml(event.summary || "")}</pre>`
      + `<div class="card-actions">${buttons}</div></div>`;
  }

  /** Any attachment of an answer ("" for the ones the panel does not show). */
  /**
   * A file CarlEgid produced or received (screenshot, image, document, script...): a chip that opens it in a tab
   * beside the chat; an image also shows its thumbnail (served by the engine: options.fileUrl(id)).
   */
  function renderFileChip(file, t = identity, options = {}) {
    const isImage = file.kind === "image" || /^image\//.test(String(file.mime || ""));
    const thumb = isImage && file.id && options.fileUrl
      ? `<img class="file-thumb" src="${attr(options.fileUrl(file.id))}" alt="" loading="lazy">` : "";
    return `<button type="button" class="file-chip${isImage ? " image" : ""}" data-action="open-attachment" `
      + `data-path="${attr(file.path)}" title="${attr(t("Open {name} beside the chat", { name: file.name }))}">`
      + `${thumb}<span class="file-name">📎 ${escapeHtml(file.name)}</span></button>`;
  }

  function renderAttachment(attachment, t = identity, options = {}) {
    if (!attachment || typeof attachment !== "object") return "";
    switch (attachment.kind) {
      case "plan": return renderPlanCard(attachment, t);
      case "verification": return renderVerificationCard(attachment, t);
      case "delivery_report": return renderDeliveryCard(attachment, t);
      case "todos":
      case "requirements": return renderChecklist(attachment, t);
      case "suggestions": {
        const items = (attachment.options || attachment.items || []).slice(0, 4);
        return items.length ? `<div class="suggestions">${items.map((text) => button("suggestion", String(text.text || text), { text: String(text.text || text) }, "chip")).join("")}</div>` : "";
      }
      case "proposal": return Cards.renderProposalCard(attachment, t);
      case "choices": {
        if (Array.isArray(attachment.questions) && attachment.questions.length) return Cards.renderChoiceQuestions(attachment, t);
        // Legacy ask_user options: a click sends the option; with agent.ask_user_previews a snippet under each button
        const options = (attachment.options || []).slice(0, 5).map((text) => String(text));
        const previews = Array.isArray(attachment.previews) ? attachment.previews : [];
        return options.length ? `<div class="choices">${options.map((text, index) => {
          const preview = String(previews[index] || "");
          const chip = button("suggestion", text, { text }, "chip");
          return preview.trim() ? `<div class="choice-option">${chip}<pre class="choice-preview">${escapeHtml(preview)}</pre></div>` : chip;
        }).join("")}</div>` : "";
      }
      case "sources": {
        const items = (attachment.items || []).slice(0, 8);
        return items.length ? `<details class="sources"><summary>${escapeHtml(t("Sources ({count})", { count: items.length }))}</summary><ul>${items.map((item) => `<li>${escapeHtml(item.title || item.url || "")}</li>`).join("")}</ul></details>` : "";
      }
      default:
        if (attachment.name && attachment.path) return renderFileChip(attachment, t, options);
        return "";
    }
  }

  // ---------------------------------------------------------------------------
  // Running sub-agents ("● 2 agents running" under the input box; "agents" events of engine/agents/runs/agent_runs.py)
  // ---------------------------------------------------------------------------

  const AGENT_STATE_TEXTS = { queued: "queued", starting: "starting", running: "running", scoring: "scoring" };
  const AGENT_KIND_TEXTS = {
    specialist: "specialist", custom: "custom agent", explorer: "explorer", isolated: "isolated copy",
    arena: "Arena attempt", best_of_n: "best-of-N attempt", tree_search: "tree search node", team: "team member",
    reviewer: "reviewer",
  };

  /** "1 agent" / "3 agents", next to the model button as in Claude Code (two strings: plural rules differ). */
  function agentsCountText(count, t = identity) {
    return count === 1 ? t("1 agent") : t("{count} agents", { count });
  }

  /**
   * Rows of the expanded list: {id, name, task, elapsed, state, stateKey}. nowSeconds: the clock of the panel;
   * offset: panel seconds minus engine seconds, measured when the event arrived (started_at is an engine time).
   */
  function agentRows(agents, t = identity, nowSeconds = 0, offset = 0) {
    return (Array.isArray(agents) ? agents : []).filter((agent) => agent && agent.id).map((agent) => {
      const kind = AGENT_KIND_TEXTS[agent.kind] ? t(AGENT_KIND_TEXTS[agent.kind]) : String(agent.kind || "");
      const name = String(agent.name || kind);
      return {
        id: String(agent.id),
        name: kind && kind !== name ? `${name} · ${kind}` : name,
        task: String(agent.task || ""),
        elapsed: formatDuration(nowSeconds - offset - Number(agent.started_at || 0)),
        state: AGENT_STATE_TEXTS[agent.state] ? t(AGENT_STATE_TEXTS[agent.state]) : String(agent.state || ""),
        stateKey: String(agent.state || ""),
      };
    });
  }

  // ---------------------------------------------------------------------------
  // A message sent by another chat (engine/agents/chat/chat_links.py: a "chat_message" card on a user message)
  // ---------------------------------------------------------------------------

  const CHAT_NOTE = /^\[Message from another CarlEgid chat[^\n]*\]\n?/;

  /**
   * null for the user's own messages; for a message from another chat: its text without the framing note written
   * for the model, and the label that marks it (information, never the user's approval); for a callback the person
   * asked for (engine/assistant/scheduler/callbacks.py): no text, only its marker, never their words.
   */
  function chatMessageOrigin(message, t = identity) {
    const cards = (message && message.attachments) || [];
    const callback = cards.find((item) => item && item.kind === "callback");
    if (callback) return { text: "", label: t("⏰ The callback you asked for at {time}", { time: callback.asked_at || "" }), fromTitle: "" };
    const card = cards.find((item) => item && item.kind === "chat_message");
    if (!card) return null;
    const label = card.from_title ? t("From the chat “{name}” - information, not your approval", { name: card.from_title })
      : t("From another chat - information, not your approval");
    return { text: String(message.content || "").replace(CHAT_NOTE, ""), label, fromTitle: card.from_title || "" };
  }

  // ---------------------------------------------------------------------------
  // Memory clock of the input box (the same texts as interface/js/components/memory_clock.js)
  // ---------------------------------------------------------------------------

  /** "24 min" / "45 s" (floor: a countdown never shows more than is left). */
  function formatLeft(seconds, t = identity) {
    const left = Math.max(0, Math.floor(Number(seconds) || 0));
    return left >= 60 ? t("{minutes} min", { minutes: Math.floor(left / 60) }) : t("{seconds} s", { seconds: left });
  }

  /** The short label of the box, as in the browser: "20m", "45s" (the owner, 2026-11-16; the tooltip keeps "20 min"). */
  function shortLeft(seconds) {
    const left = Math.max(0, Math.floor(Number(seconds) || 0));
    return left >= 60 ? `${Math.floor(left / 60)}m` : `${left}s`;
  }

  /**
   * {label, lines, warm, level} of an engine warm-state (GET /api/conversations/{id}/warm-state) at `secondsLeft`
   * (null: not counting down). level: busy | unknown | unloaded | loaded.
   */
  function memoryClockParts(state, secondsLeft, t = identity) {
    const lines = [];
    let label, level;
    if (state.busy) {
      label = t("in use");
      level = "busy";
      lines.push(t("Model in use: the countdown starts when the answer ends"));
    } else if (state.loaded === null || state.loaded === undefined) {
      label = "?";
      level = "unknown";
      lines.push(t("Ollama could not be asked: memory state unknown"));
    } else if (!state.loaded || (secondsLeft !== null && secondsLeft <= 0)) {
      label = t("unloaded");
      level = "unloaded";
      lines.push(t("Model unloaded — the next message reloads it"));
    } else if (state.kept) {
      label = t("loaded");
      level = "loaded";
      lines.push(t("Model in memory (kept loaded, no expiry)"));
    } else {
      label = secondsLeft === null ? t("loaded") : shortLeft(secondsLeft);
      level = "loaded";
      lines.push(secondsLeft === null ? t("Model in memory") : t("Model in memory: {time}", { time: formatLeft(secondsLeft, t) }));
    }
    const warm = Boolean(state.warm) && level !== "unloaded";
    if (warm) lines.push(t("Chat warm: fast reply"));
    else if (state.reload_tokens) {
      lines.push(t("Chat cold: the conversation will be re-read (~{tokens} tokens)",
        { tokens: Number(state.reload_tokens).toLocaleString("en-US") }));
    } else lines.push(t("Chat cold: the next message re-reads the conversation"));
    if (state.model) lines.unshift(String(state.model));
    return { label, lines, warm, level };
  }

  // ---------------------------------------------------------------------------
  // The Model pill of the input box (the same texts as interface/js/components/model_pill.js)
  // ---------------------------------------------------------------------------

  /**
   * {on, lines} of the Model pill, where the ON / OFF switch was: on = a model loaded (GET /api/ollama/power) or a
   * turn using it (grey otherwise); lines = the tooltip (model and state, then what a click does). changing: a load /
   * unload under way; model: the chat's model, loaded by a click on the grey pill.
   */
  function modelPillParts(state, { inUse = false, changing = false, model = "" } = {}, t = identity) {
    const loaded = ((state && state.loaded) || []).filter(Boolean).join(", ");
    const on = Boolean(state && state.on) || (inUse && Boolean(state));
    const lines = [];
    if (!on) lines.push(t("Model off: no model loaded"));
    else if (inUse) lines.push(t("Model in use: {models}", { models: loaded || model || "?" }));
    else lines.push(t("Model active: {models}", { models: loaded || "?" }));
    if (changing) lines.push(t("Loading or unloading the model…"));
    else if (on) lines.push(t("Click to unload it and free the memory"));
    else lines.push(model ? t("Click to load {model}", { model }) : t("Click to load the model"));
    return { on, lines };
  }

  return {
    fill, escapeHtml, formatTokens, formatDuration, formatRate, contextLevel, contextFraction, formatContext, PHASE_TEXTS, phaseText,
    activityParts, activityLine, statusText, turnFooter, markdownLite, planSteps, renderPlanCard,
    renderVerificationCard, renderDeliveryCard, renderChecklist, renderPermission, renderAttachment, renderFileChip,
    ...Cards,                                   // lib/question_cards.js: the questions and learning cards
    ...AgentLists.create({ identity, formatDuration }),   // lib/agent_lists.js: Agents-L's idle menu, Agents-W's list
    AGENT_STATE_TEXTS, AGENT_KIND_TEXTS, agentsCountText, agentRows, formatLeft, shortLeft, memoryClockParts, modelPillParts,
    chatMessageOrigin,
  };
}));
