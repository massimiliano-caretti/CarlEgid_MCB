/**
 * Verification card at the end of a coding turn (engine/agents/review/card.py).
 *
 * A compact, collapsible summary of what was actually verified:
 *   tests before / after (pre-existing failures vs regressions), impact and full-suite status,
 *   new tests proven red -> green (or ineffective), flaky tests, uncovered changed lines,
 *   findings of the independent reviewer with severity and location (file:line opens the code view),
 *   corrections of the final report (claims the evidence does not support),
 *   unfinished todo items, the requirements checklist of the request (met / not met / not checked, with the
 *   evidence of each check), the ripple checklist (dependent tests, docs, translations, sample config, changelog,
 *   stubs/schemas and dependency manifests that may still need updating: engine/coding/analysis/ripple/),
 *   NEW problems of the static checks of the changed files (linters, type checkers, parsers), the run-and-observe
 *   check of the web app (uncaught errors, console errors, failed requests, blank page; the screenshot thumbnail
 *   opens full size), the deterministic security gate (new secrets — always masked —, insecure code patterns,
 *   vulnerable dependencies, licenses of new dependencies), the mutation testing of the changed lines (score and
 *   the changes the tests do not catch), and what was skipped and why.
 * Deterministic results (tests, static checks, security, mutation, findings with source "verification") are grouped
 * under "Deterministic checks", the model's judgement (independent reviewer findings) under "Review".
 * Every text the engine sends carries its msg() template (key + params): translated here with t().
 *
 * Also exports verificationLevelField(): the level selector of Settings > Programming and of the project dialog.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

export const VERIFICATION_LEVELS = [
  ["off", mark("Off: no automatic verification")],
  ["light", mark("Light: quick self-check by the same model")],
  ["standard", mark("Standard: tests and an independent reviewer")],
  ["thorough", mark("Thorough: full test suite and a deeper review")],
];

const STATUS_LABELS = {
  ok: mark("Verified"),
  partial: mark("Partially verified"),          // nothing failed, but some checks were skipped or not run
  issues: mark("Problems found"),
  unverified: mark("Not verified"),
};
const SEVERITY_LABELS = { high: mark("high"), medium: mark("medium"), low: mark("low") };
const SUITE_LABELS = {
  passed: mark("passed"), failed: mark("failed"), not_run: mark("not run"),
  only_pre_existing_failures: mark("only pre-existing failures"),
};

/** Engine text with its template ({text, key, params}) translated, or a plain string. */
function engineText(item) {
  if (!item) return "";
  if (typeof item === "string") return item;
  return tEngine(item.text || "", item.key, item.params);
}

function section(title, children) {
  const items = children.filter(Boolean);
  if (!items.length) return null;
  return el("div.verification-section", {}, [el("div.verification-section-title", { text: title }), ...items]);
}

function list(values, max = 8) {
  const shown = values.slice(0, max);
  const more = values.length > shown.length ? t("and {count} more", { count: values.length - shown.length }) : "";
  return el("ul.verification-list", {}, [
    ...shown.map((value) => el("li", {}, [el("code", { text: String(value) })])),
    more ? el("li.muted", { text: more }) : null,
  ].filter(Boolean));
}

function testsSection(tests) {
  const rows = [];
  if (!tests.ran) {
    rows.push(el("div.verification-row.warn", {
      text: tests.available === false ? t("The project has no tests that CarlEgid recognizes") : t("Tests not run in this turn"),
    }));
  } else {
    const state = tests.ok ? t("passed") : t("failed");
    rows.push(el(`div.verification-row${tests.ok ? ".ok" : ".bad"}`, {
      text: t("Last run: {passed} passed, {failed} failing ({state})", { passed: tests.passed, failed: tests.failed, state }),
    }));
    if (!tests.after_last_change) rows.push(el("div.verification-row.warn", { text: t("Files changed after the last test run") }));
  }
  if (tests.regressions?.length) rows.push(el("div.verification-row.bad", { text: t("Regressions (passed before, fail now)") }), list(tests.regressions));
  if (tests.pre_existing?.length) rows.push(el("div.verification-row.muted", { text: t("Already failing before the changes") }), list(tests.pre_existing));
  if (tests.failing?.length && !tests.regressions?.length) rows.push(list(tests.failing));
  if (tests.impact) rows.push(el("div.verification-row", { text: t("Tests of the changed code: {state}", { state: t(SUITE_LABELS[tests.impact] || tests.impact) }) }));
  if (tests.full_suite) rows.push(el("div.verification-row", { text: t("Full test suite: {state}", { state: t(SUITE_LABELS[tests.full_suite] || tests.full_suite) }) }));
  if (tests.selection?.length) {
    // Why these tests were chosen (changed file, import, name, git co-change): the reasons of the selection
    rows.push(el("details.verification-selection", {}, [
      el("summary.muted", { text: t("Why these tests ({count})", { count: tests.selection.length }) }),
      ...tests.selection.map((item) => el("div.verification-row.muted", {}, [el("code", { text: item.test }), ` — ${item.reason}`])),
    ]));
  }
  return section(t("Tests"), rows);
}

function findingRow(finding, context) {
  const location = finding.file && finding.line ? `${finding.file}:${finding.line}` : finding.evidence;
  const canOpen = Boolean(finding.snippet && context.onOpenCanvas);
  const link = canOpen
    ? el("button.verification-location", { text: location, title: t("Show the code"), onclick: () => context.onOpenCanvas(finding.snippet, languageOf(finding.file)) })
    : el("code.verification-location", { text: location });
  const message = finding.key ? t(finding.key, finding.params) : finding.message;
  return el(`div.verification-finding.severity-${finding.severity}`, {}, [
    el(`span.severity-badge.severity-${finding.severity}`, { text: t(SEVERITY_LABELS[finding.severity] || finding.severity) }),
    el("span.verification-finding-text", { text: message }),
    link,
    finding.sent_to_fix ? el("span.muted.verification-note", { text: t("sent back to the agent to fix") }) : null,
    // Re-check of the reviewer's findings (engine/agents/review/finding_check.py)
    finding.verification === "unverified" ? el("span.muted.verification-note", { text: t("not confirmed by the re-check: not sent to fix"), title: finding.verification_note || "" }) : null,
    finding.verification === "confirmed" ? el("span.muted.verification-note", { text: t("confirmed by the re-check"), title: finding.verification_note || "" }) : null,
  ]);
}

const REQUIREMENT_ROWS = {
  met: [".ok", "●", mark("met")], unmet: [".bad", "✕", mark("not met")], unchecked: [".muted", "?", mark("not checked")],
};

function requirementRow(item) {
  const [tone, symbol, label] = REQUIREMENT_ROWS[item.status] || REQUIREMENT_ROWS.unchecked;
  return el(`div.verification-row.verification-requirement${tone}`, { title: t(label) }, [
    el("span.todo-mark", { text: symbol }), " ",
    el("span", { text: `${item.id}. ${engineText(item)}` }),   // a property check row is translated (LAB-3)
    item.evidence ? el("div.muted.verification-quote", {
      text: item.method === "model" ? t("Judged by the model: {reason}", { reason: engineText(item.evidence) }) : engineText(item.evidence),
    }) : null,
  ]);
}

const RIPPLE_KINDS = {
  dependencies: mark("Dependencies"), i18n: mark("Translations"), tests: mark("Tests"), docs: mark("Documentation"),
  config: mark("Sample configuration"), schema: mark("Types and schemas"), changelog: mark("Changelog"),
  scope: mark("Outside the request"),
};

// Rows of kind "scope" (files changed outside the request: engine/coding/assist/scope_check.py) travel with the
// ripple rows but are shown in their own section
function dependentRows(card) { return (card.ripple || []).filter((item) => item.kind !== "scope"); }
function scopeRows(card) { return (card.ripple || []).filter((item) => item.kind === "scope"); }

function rippleRow(item) {
  return el(`div.verification-row.verification-ripple${item.blocking ? ".bad" : ".warn"}`, {}, [
    el("span.severity-badge", { text: t(RIPPLE_KINDS[item.kind] || item.kind) }), " ",
    el("span", { text: engineText(item) }),
    item.blocking ? el("span.muted.verification-note", { text: t("required") }) : null,
    item.sent_to_agent ? el("span.muted.verification-note", { text: t("sent to the agent once") }) : null,
  ]);
}

function languageOf(path) {
  const extension = (path || "").split(".").pop();
  return { py: "python", js: "javascript", ts: "typescript", go: "go", rs: "rust", java: "java", rb: "ruby", sh: "bash" }[extension] || "";
}

function staticSection(data) {
  if (!data) return null;
  const problems = data.problems || [];
  const rows = [];
  if (!problems.length) {
    if (!(data.checked || []).length) return null;
    rows.push(el("div.verification-row.ok", { text: t("No new problems ({tools})", { tools: data.checked.join(", ") }) }));
  } else {
    rows.push(el("ul.verification-list", {}, problems.slice(0, 12).map((item) => el(`li.${item.severity === "error" ? "bad" : "warn"}`, {}, [
      el("code", { text: `${item.file}:${item.line}` }), " ",
      el("span", { text: `[${item.tool}${item.code ? " " + item.code : ""}] ${item.message}` }),
    ]))));
    if (problems.length > 12) rows.push(el("div.verification-row.muted", { text: t("and {count} more", { count: problems.length - 12 }) }));
  }
  if (data.pre_existing) rows.push(el("div.verification-row.muted", { text: t("{count} pre-existing problems not counted", { count: data.pre_existing }) }));
  return section(t("Static checks of the changed files"), rows);
}

function appSection(app, context) {
  if (!app) return null;
  const rows = [];
  if (app.url) rows.push(el("div.verification-row.muted", {}, [el("code", { text: app.url })]));
  if (app.not_run) rows.push(el("div.verification-row.muted", { text: t("Not checked: {reason}", { reason: app.not_run }) }));
  else if (app.failure) rows.push(el("div.verification-row.bad", { text: t("The app did not start: {reason}", { reason: app.failure }) }));
  else if (app.ok && !(app.console_errors || []).length && !(app.failed_requests || []).length) rows.push(el("div.verification-row.ok", { text: t("The page renders without errors") }));
  if (app.blank) rows.push(el("div.verification-row.bad", { text: t("The page of the app is blank") }));
  const groups = [["exceptions", mark("Uncaught JavaScript errors"), "bad"], ["console_errors", mark("Console errors"), "warn"],
    ["failed_requests", mark("Failed requests"), "warn"]];
  for (const [key, label, tone] of groups) {
    if ((app[key] || []).length) rows.push(el(`div.verification-row.${tone}`, { text: t(label) }), list(app[key], 6));
  }
  const shot = app.screenshot;
  if (shot && shot.url && context.client) {
    const url = context.client.fileUrl(shot);
    const image = el("img.verification-screenshot", { src: url, alt: t("Screenshot of the app"), title: t("Open the screenshot") });
    image.addEventListener("click", () => (context.onImageClick ? context.onImageClick(url) : window.open(url, "_blank", "noopener")));
    rows.push(image);
  }
  return section(t("App check in the browser"), rows);
}

const SECURITY_SEVERITY_TONE = { critical: "bad", high: "bad", medium: "warn", low: "muted", unknown: "warn" };

function securitySection(data) {
  if (!data) return null;
  const rows = [];
  const secrets = data.secrets || [];
  if (secrets.length) {
    rows.push(el("div.verification-row.bad", { text: t("Secrets written into the project (values masked)") }));
    rows.push(el("ul.verification-list", {}, secrets.slice(0, 10).map((item) => el(`li.${item.allowed ? "muted" : "bad"}`, {}, [
      el("code", { text: `${item.file}:${item.line}` }), " ",
      el("span", { text: `${item.description} (${item.masked})` }),
      item.allowed ? el("span.muted.verification-note", { text: t("kept in a gitignored .env file") }) : null,
    ]))));
  }
  const sast = data.sast || [];
  if (sast.length) {
    rows.push(el("div.verification-row.warn", { text: t("Possible security issues in the changed code") }));
    rows.push(el("ul.verification-list", {}, sast.slice(0, 12).map((item) => el(`li.${item.blocking ? "bad" : "warn"}`, {}, [
      el("code", { text: `${item.file}:${item.line}` }), " ",
      el("span", { text: `[${item.tool} ${item.rule}] ${item.message}` }),
      item.advice ? el("div.muted.verification-quote", { text: item.advice }) : null,
    ]))));
  }
  const dependencies = data.dependencies || [];
  if (dependencies.length) {
    rows.push(el("div.verification-row.warn", { text: t("Known vulnerabilities in the dependencies") }));
    rows.push(el("ul.verification-list", {}, dependencies.slice(0, 12).map((item) => el(`li.${SECURITY_SEVERITY_TONE[item.severity] || "warn"}`, {}, [
      el("code", { text: `${item.package} ${item.version}` }), " ",
      el("span", { text: `${item.id} [${item.severity}]${item.fix ? " → " + item.fix : ""}` }),
      item.new ? el("span.muted.verification-note", { text: t("added in this turn") }) : null,
    ]))));
  }
  const licenses = (data.licenses || []).filter((row) => row.verdict !== "allowed");
  if (licenses.length) {
    rows.push(el("div.verification-row.warn", { text: t("Licenses of new dependencies to check") }));
    rows.push(el("ul.verification-list", {}, licenses.slice(0, 12).map((item) => el(`li.${item.blocking ? "bad" : "warn"}`, {}, [
      el("code", { text: `${item.package} ${item.version}` }), " ",
      el("span", { text: item.license || t("license unknown") }),
    ]))));
  }
  if (!rows.length && (data.checked || []).length) {
    rows.push(el("div.verification-row.ok", { text: t("No new security problems ({tools})", { tools: data.checked.join(", ") }) }));
  }
  for (const item of data.not_run || []) {
    rows.push(el("div.verification-row.muted", { text: t("Not run: {what} ({why})", { what: item.what, why: item.why }) }));
  }
  return section(t("Security"), rows);
}

function mutationSection(data) {
  if (!data) return null;
  const rows = [];
  if (data.not_run) {
    rows.push(el("div.verification-row.muted", { text: t("Not run: {what} ({why})", { what: t("mutation testing"), why: data.not_run }) }));
  } else {
    const score = data.score === null || data.score === undefined ? "?" : `${Math.round(data.score * 100)}%`;
    rows.push(el(`div.verification-row${data.survived ? ".warn" : ".ok"}`, {
      text: t("Mutation score {score}: {killed} of {total} changes of the code caught by the tests", { score, killed: data.killed, total: data.total }),
    }));
    if (data.timeouts) {
      rows.push(el("div.verification-row.muted", {
        text: t("{count} of them caught by a timeout (the tests did not finish on the changed code)", { count: data.timeouts }),
      }));
    }
    if ((data.surviving || []).length) {
      rows.push(el("div.verification-row.warn", { text: t("The tests do not catch:") }));
      rows.push(el("ul.verification-list", {}, data.surviving.slice(0, 10).map((item) => el("li.warn", {}, [
        el("code", { text: `${item.file}:${item.line}` }), " ", el("span", { text: item.mutation }),
      ]))));
    }
  }
  return section(t("Mutation testing of the changed lines"), rows);
}

function group(title, children) {
  const items = children.filter(Boolean);
  if (!items.length) return null;
  return el("div.verification-group", {}, [el("div.verification-group-title", { text: title }), ...items]);
}

function summaryLine(card) {
  const parts = [];
  const tests = card.tests || {};
  if (tests.ran) parts.push(tests.ok ? t("tests pass") : t("{count} tests fail", { count: tests.failed }));
  else parts.push(t("tests not run"));
  const blocking = (card.findings || []).filter((f) => f.severity !== "low").length;
  if ((card.findings || []).length) parts.push(t("{count} findings ({blocking} important)", { count: card.findings.length, blocking }));
  if ((card.corrections || []).length) parts.push(t("report corrected"));
  const staticProblems = (card.static?.problems || []).length;
  if (staticProblems) parts.push(t("{count} new lint problems", { count: staticProblems }));
  const secrets = (card.security?.secrets || []).filter((item) => !item.allowed).length;
  if (secrets) parts.push(t("{count} secrets in the code", { count: secrets }));
  const security = (card.security?.sast || []).length + (card.security?.dependencies || []).length;
  if (security) parts.push(t("{count} security warnings", { count: security }));
  if (card.mutation && !card.mutation.not_run && card.mutation.score !== null && card.mutation.score !== undefined) {
    parts.push(t("mutation score {score}", { score: `${Math.round(card.mutation.score * 100)}%` }));
  }
  if (card.app && !card.app.not_run) parts.push(card.app.ok ? t("app renders") : t("app has errors"));
  const unmet = (card.requirements || []).filter((item) => item.status === "unmet").length;
  if (unmet) parts.push(t("{count} requirements not met", { count: unmet }));
  if (dependentRows(card).length) parts.push(t("{count} dependent files to check", { count: dependentRows(card).length }));
  if (scopeRows(card).length) parts.push(t("{count} files changed outside the request", { count: scopeRows(card).length }));
  if (card.rounds) parts.push(t("{count} fix rounds", { count: card.rounds }));
  return parts.join(" · ");
}

/**
 * @param {object} card attachment of kind "verification"
 * @param {{ onOpenCanvas?: Function }} context
 */
export function renderVerificationCard(card, context = {}) {
  const status = card.status || "unverified";
  const details = el(`details.verification-card.status-${status}`, { open: status === "issues" });
  details.append(el("summary", {}, [
    icon(ICONS.shield),
    el("strong", { text: t("Verification") }),
    el(`span.verification-status.status-${status}`, { text: t(STATUS_LABELS[status] || status) }),
    el("span.verification-summary.muted", { text: summaryLine(card) }),
  ]));

  const body = el("div.verification-body");
  body.append(...[
    el("div.verification-level.muted", { text: t("Level: {level}", { level: t((VERIFICATION_LEVELS.find(([v]) => v === card.level) || [card.level, card.level])[1]) }) }),
    section(t("Requirements"), (card.requirements || []).map(requirementRow)),
    group(t("Deterministic checks"), [
      testsSection(card.tests || {}),
      section(t("New tests"), (card.red_green || []).map((item) => el(`div.verification-row${item.status === "proven" ? ".ok" : ".bad"}`, {}, [
        el("code", { text: item.test || "" }), " ",
        item.status === "proven" ? t("fails on the old code, passes on the new one") : t("passes even without the change: it does not test it"),
      ]))),
      section(t("Flaky tests"), card.flaky?.length ? [list(card.flaky)] : []),
      section(t("Changed lines not executed by any test"), card.uncovered?.length ? [list(card.uncovered)] : []),
      section(t("Problems found by the automatic check"), (card.problems || []).map((text) => el("pre.verification-problem", { text }))),
      staticSection(card.static),
      securitySection(card.security),
      mutationSection(card.mutation),
      appSection(card.app, context),
      section(t("Problems found by the checks"), (card.findings || []).filter((finding) => finding.source === "verification")
        .map((finding) => findingRow(finding, context))),
    ]),
    group(t("Review"), [
      section(t("Review findings"), (card.findings || []).filter((finding) => finding.source !== "verification")
        .map((finding) => findingRow(finding, context))),
      card.review?.ran ? el("div.verification-level.muted", {
        text: t("Independent review by {model} in {seconds} s", { model: card.review.model || "?", seconds: card.review.seconds ?? "?" }),
      }) : null,
    ]),
    section(t("Corrections to the report"), (card.corrections || []).map((item) => el("div.verification-row.bad", {}, [
      el("span", { text: engineText(item) }),
      item.sentence ? el("div.muted.verification-quote", { text: `“${item.sentence}”` }) : null,
    ]))),
    section(t("May need updating too"), dependentRows(card).map(rippleRow)),
    section(t("Changed outside the request"), scopeRows(card).map(rippleRow)),
    section(t("Todo items not finished"), (card.todos_unfinished || []).map((item) => el("div.verification-row.warn", { text: item.text }))),
    section(t("Skipped"), (card.skipped || []).map((item) => el("div.verification-row.muted", { text: engineText(item) }))),
    el("div.verification-actions", {}, [
      context.onOpenRun ? el("button.button.small", { text: t("Run details"), onclick: () => context.onOpenRun({}) }) : null,
      context.onOpenChanges ? el("button.button.small", { text: t("Review the changes"), title: t("Accept or reject every change of this turn"),
        onclick: () => context.onOpenChanges() }) : null,
    ].filter(Boolean)),
  ].filter(Boolean));
  details.append(body);
  return details;
}

/**
 * Select of the verification level.
 * @param {string|null} value current value
 * @param {{ inherit?: boolean, onChange?: Function }} options inherit: first option "same as my settings" (project dialog)
 * @returns {{ element: HTMLElement, value: () => string }}
 */
// Settings > Programming's cloud step section, beside the verification level (settings_panel.js imports it here)
export { renderCloudStepSettings } from "./cloud_step_settings.js";
export { renderProgrammingSections } from "./session_container_settings.js";   // + the session container (PC-3.1)

export function verificationLevelField(value, { inherit = false, onChange } = {}) {
  const options = inherit ? [["", mark("Same as my settings")], ...VERIFICATION_LEVELS] : VERIFICATION_LEVELS;
  const current = value || (inherit ? "" : "standard");
  const select = el("select", {}, options.map(([level, label]) => el("option", { value: level, text: t(label), selected: level === current })));
  if (onChange) select.addEventListener("change", () => onChange(select.value));
  const element = el("label.form-field", {}, [t("Verification of code changes"), select]);
  return { element, value: () => select.value };
}
