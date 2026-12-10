/**
 * PC-8.11: the environment a green check ran in (proof.environment, engine/coding/verification/environment_record.py),
 * shown under the proof of the delivery report and of the Run page, and "Run again in the same environment"
 * (POST /api/chat/{id}/environment-records/{record}/rerun after a confirmation; the engine refuses, with the reasons,
 * when this computer no longer offers that environment).
 *
 *   environmentRows(environment, { client, conversationId })   rows for the Proof section ([] without a record)
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

function summaryText(env) {
  const sandbox = env.sandbox || {};
  const container = sandbox.container || {};
  const parts = [sandbox.kind || "?"];
  if (container.image) parts.push(`${container.runtime || ""} ${container.image}`.trim());
  if (sandbox.url) parts.push(sandbox.url);
  if (env.python?.version) parts.push(`Python ${env.python.version}`);
  parts.push(...(env.managers || []).slice(0, 2));
  return parts.join(" · ");
}

function resultRow(row) {
  const counts = t("exit {code} · {passed} passed, {failed} failing",
    { code: row.exit_code ?? "?", passed: row.passed, failed: row.failed + (row.errors || 0) });
  return el("details.delivery-repo", {}, [
    el("summary", {}, [el("code", { text: row.command }), " ", el("span.muted", { text: counts })]),
    el("pre.run-command", { text: row.output || "" }),
  ]);
}

function showResults(result) {
  const { body, footer, close } = openDialog({ title: t("Check run again") });
  const verdict = result.ok
    ? t("Passed again in the same environment ({seconds} s)", { seconds: result.seconds })
    : t("Did not pass again in the same environment");
  body.append(
    el(`div.verification-row${result.ok ? ".ok" : ".bad"}`, { text: verdict }),
    result.same_files ? null : el("div.verification-row.warn", {
      text: t("The project files changed since the recorded check: this run checked them as they are now") }),
    ...(result.results || []).map(resultRow),
  );
  footer.append(el("button.button", { text: t("Close"), onclick: close }));
}

async function rerun(env, client, conversationId) {
  const question = t("Run the recorded tests again in {project}, same sandbox ({environment})? Nothing else runs.",
    { project: env.project || "", environment: summaryText(env) });
  if (!await confirmDialog(t("Run again in the same environment"), question, t("Run again"))) return;
  const path = `/api/chat/${conversationId}/environment-records/${encodeURIComponent(env.id)}/rerun`;
  try {
    showResults(await client.request(path, { method: "POST", body: { confirm: true } }));
  } catch (error) {
    showToast(t("Not run again: {reason}", { reason: error.message }), { error: true });
  }
}

/**
 * @param {object|undefined} env proof.environment
 * @param {{client?: object, conversationId?: string}} options
 */
export function environmentRows(env, { client, conversationId } = {}) {
  if (!env || !env.id) return [];
  const locks = Object.keys(env.lock_files || {});
  const setup = (env.setup || []).flatMap((row) => row.commands || []);
  const canRun = client && conversationId && (env.commands || []).length;
  return [
    el("div.verification-row.ok", {
      text: t("Environment of this green: {environment}", { environment: summaryText(env) }) }),
    locks.length ? el("div.verification-row.muted", {
      text: t("Lock files: {files}", { files: locks.join(", ") }) }) : null,
    setup.length ? el("div.verification-row.muted", {
      text: t("Setup commands: {commands}", { commands: setup.join(" ; ") }) }) : null,
    canRun ? el("button.button.small", {
      text: t("Run again in the same environment"),
      title: t("The recorded tests, same sandbox; refused if this computer no longer offers that environment"),
      onclick: () => rerun(env, client, conversationId),
    }) : null,
  ];
}
