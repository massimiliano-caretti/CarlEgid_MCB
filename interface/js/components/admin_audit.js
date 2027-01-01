// @ts-check
/**
 * PC-4.4: the admin panel's Audit log tab: the actions of every account (GET /api/admin/audit, its choices at
 * /api/admin/audit/choices), filtered by person, action, outcome, words and dates, newest first, PAGE rows a page;
 * each row opens to its arguments and who decided it. "Export CSV" downloads the same filter
 * (GET /api/admin/audit.csv, at most 50,000 rows). Each account still sees its own actions in its Activity panel.
 */

import { mark, t } from "../i18n/index.js";
import { downloadBlob, el } from "../utils/dom.js";
import { formatNumber, fullTime, timeAgo } from "./admin_table.js";
import { showToast } from "./toast.js";

const PAGE = 100;
const OUTCOMES = [["", mark("Every outcome")], ["ok", mark("Done")], ["error", mark("Failed")],
  ["denied", mark("Refused")]];
const FIELDS = ["person", "action", "outcome", "text", "since", "until"];

/** @param {HTMLElement} box @param {any} client @param {{filter?: any}} [options] */
export async function renderAudit(box, client, { filter } = {}) {
  const choices = await client.request("/api/admin/audit/choices");
  let offset = 0;
  /** @type {Record<string, HTMLInputElement | HTMLSelectElement>} */
  const inputs = {
    person: /** @type {HTMLSelectElement} */ (el("select.ad-select", { "aria-label": t("Person") }, [
      el("option", { value: "", text: t("Everyone") }),
      ...choices.people.map((/** @type {any} */ row) => el("option", { value: row.id,
        text: row.id === "owner" ? t("This computer (nobody signed in)") : row.name }))])),
    action: /** @type {HTMLSelectElement} */ (el("select.ad-select", { "aria-label": t("Action") }, [
      el("option", { value: "", text: t("Every action") }),
      ...choices.actions.map((/** @type {any} */ row) => el("option", { value: row.action,
        text: `${row.action} (${formatNumber(row.count)})` }))])),
    outcome: /** @type {HTMLSelectElement} */ (el("select.ad-select", { "aria-label": t("Outcome") },
      OUTCOMES.map(([value, label]) => el("option", { value, text: t(label) })))),
    text: /** @type {HTMLInputElement} */ (el("input.ad-search", { type: "search",
      placeholder: t("Words in the action or its details"),
      "aria-label": t("Words in the action or its details") })),
    since: /** @type {HTMLInputElement} */ (el("input.ad-date", { type: "date", "aria-label": t("From") })),
    until: /** @type {HTMLInputElement} */ (el("input.ad-date", { type: "date", "aria-label": t("To") })),
  };
  const params = () => {
    const query = new URLSearchParams();
    for (const name of FIELDS) if (inputs[name].value) query.set(name, inputs[name].value);
    return query;
  };
  const list = el("ol.ad-audit", { "aria-live": "polite" });
  const status = el("span.ad-count", { role: "status" });
  const previous = el("button.button.small", { type: "button", text: t("Newer"), onclick: () => move(-PAGE) });
  const next = el("button.button.small", { type: "button", text: t("Older"), onclick: () => move(PAGE) });
  const exportButton = el("button.button.small", { type: "button", text: t("Export CSV"), onclick: async () => {
    try {
      const response = await client.request(`/api/admin/audit.csv?${params()}`);
      downloadBlob(await response.blob(), `carlegid-audit-log-${new Date().toISOString().slice(0, 10)}.csv`);
    } catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
  } });

  const row = (/** @type {any} */ item) => {
    const who = item.person === "owner" ? t("this computer") : item.person || t("a deleted account");
    return el(`li.ad-audit-row.${item.outcome}`, {}, [
      el("details", {}, [
        el("summary", {}, [
          el("time", { datetime: item.created_at, title: fullTime(item.created_at), text: timeAgo(item.created_at) }),
          el("span.ad-audit-who", { text: who }),
          el("code.ad-audit-action", { text: item.action }),
          el(`span.ad-outcome.${item.outcome}`, { text: t(OUTCOMES.find(([value]) => value === item.outcome)?.[1]
            || item.outcome) }),
          el("span.ad-audit-summary", { text: item.summary || "" }),
        ]),
        el("dl.ad-audit-details", {}, [
          el("dt", { text: t("When") }), el("dd", { text: fullTime(item.created_at) }),
          item.agent ? el("dt", { text: t("By") }) : null, item.agent ? el("dd", { text: item.agent }) : null,
          item.decided_by ? el("dt", { text: t("Decided by") }) : null,
          item.decided_by ? el("dd", { text: item.decided_by }) : null,
          item.conversation_id ? el("dt", { text: t("Chat") }) : null,
          item.conversation_id ? el("dd", {}, [el("code", { text: item.conversation_id })]) : null,
          el("dt", { text: t("Details") }), el("dd", {}, [el("pre", { text: item.arguments || "" })]),
        ]),
      ]),
    ]);
  };

  async function load() {
    const query = params();
    query.set("limit", String(PAGE));
    query.set("offset", String(offset));
    list.setAttribute("aria-busy", "true");
    try {
      const page = await client.request(`/api/admin/audit?${query}`);
      list.replaceChildren(...(page.rows.length ? page.rows.map(row)
        : [el("li.ad-empty-row", { text: t("Nothing matches these filters.") })]));
      status.textContent = page.total ? t("{first}–{last} of {total}", { first: formatNumber(offset + 1),
        last: formatNumber(offset + page.rows.length), total: formatNumber(page.total) }) : "";
      previous.toggleAttribute("disabled", offset === 0);
      next.toggleAttribute("disabled", offset + page.rows.length >= page.total);
    } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
    } finally { list.removeAttribute("aria-busy"); }
  }
  const move = (/** @type {number} */ step) => { offset = Math.max(0, offset + step); load(); };
  let typing = 0;
  for (const name of FIELDS) {
    inputs[name].addEventListener(name === "text" ? "input" : "change", () => {
      clearTimeout(typing);
      typing = window.setTimeout(() => { offset = 0; load(); }, name === "text" ? 300 : 0);
    });
  }
  const apply = (/** @type {any} */ values) => {
    for (const name of FIELDS) inputs[name].value = values?.[name] ?? "";
    offset = 0;
    load();
  };

  box.append(
    el("div.ad-filters", {}, [inputs.person, inputs.action, inputs.outcome, inputs.text,
      el("label.ad-date-field", {}, [el("span", { text: t("From") }), inputs.since]),
      el("label.ad-date-field", {}, [el("span", { text: t("To") }), inputs.until]),
      el("button.button.small.ghost", { type: "button", text: t("Clear"), onclick: () => apply({}) }),
      exportButton]),
    list,
    el("div.ad-pager", {}, [previous, status, next]));
  if (filter) apply(filter);
  else await load();
  return { filter: apply, reload: load };
}
