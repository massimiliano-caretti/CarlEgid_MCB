/**
 * Usage statistics: how much CarlEgid is used, how long answers take, which tools
 * are used and fail, and (for the owner) the history of the coding benchmark.
 * FEAT-21: input / output tokens and the estimated cost per model, one row per account for the owner, a CSV of the
 * models and accounts (raw numbers). A cost shows only where the owner set a price (integrations.usage_prices).
 * By group (owner, all users): one row per group of accounts (an account in several groups counts in each, marked),
 * the groups of each account, a filter that keeps one group's members in every figure, and both in the CSV.
 * Prices of remote models (owner): the integrations.usage_prices lines edited here (GET / PUT /api/stats/prices,
 * saved into config/settings.local.yaml), the figures priced again once saved.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";

const PERIODS = [7, 30, 90];

function duration(seconds) {
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

function card(label, value) {
  return el("div.stat-card", {}, [el("div.stat-value", { text: String(value) }), el("div.stat-label", { text: label })]);
}

const tokens = (value) => Number(value || 0).toLocaleString();
const money = (value) => (value === null || value === undefined ? "-" : `$${Number(value).toFixed(2)}`);

/** Rows as CSV text (RFC 4180: a value with a comma, a quote or a line break is quoted). */
export function csvText(headers, rows) {
  const cell = (value) => {
    const text = String(value ?? "");
    return /[",\r\n]/.test(text) ? `"${text.split('"').join('""')}"` : text;
  };
  return [headers, ...rows].map((row) => row.map(cell).join(",")).join("\r\n") + "\r\n";
}

/** The browser saves `text` as `name`. */
function saveFile(name, text) {
  const address = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const anchor = el("a", { href: address, download: name });
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(address), 1000);
}

function table(headers, rows) {
  return el("table.audit-table", {}, [
    el("thead", {}, [el("tr", {}, headers.map((header) => el("th", { text: header })))]),
    el("tbody", {}, rows.map((row) => el("tr", {}, row.map((cell) => el("td", { text: String(cell ?? "") }))))),
  ]);
}

/**
 * The owner's prices of remote models: one line per model name or pattern (claude-* covers every Claude model, the
 * first matching line wins), USD per million tokens read and written; loaded when the section first opens.
 */
export function pricesSection(client, onSaved) {
  const lines = el("div.stat-prices");
  const status = el("p.muted", { role: "status" });
  const line = (pattern = "", pair = ["", ""]) => {
    const row = el("div.form-row", {}, [
      el("input", { type: "text", value: pattern, maxlength: "120", placeholder: "claude-*", "aria-label": t("Model or pattern") }),
      el("input", { type: "number", min: "0", step: "any", value: String(pair[0]), style: "width:8em", "aria-label": t("USD per million tokens read") }),
      el("input", { type: "number", min: "0", step: "any", value: String(pair[1]), style: "width:8em", "aria-label": t("USD per million tokens written") }),
    ]);
    row.append(el("button.button.small", { type: "button", text: t("Remove"), onclick: () => row.remove() }));
    lines.append(row);
  };
  /** {pattern: [input, output]} of the filled lines (a line without a name is left out). */
  const collected = () => {
    const models = {};
    for (const row of lines.children) {
      const [name, input, output] = row.children;
      const pattern = String(name.value || "").trim();
      if (pattern) models[pattern] = [Number(input.value || 0), Number(output.value || 0)];
    }
    return models;
  };
  const save = async () => {
    status.textContent = t("Saving…");
    try {
      const saved = await client.saveUsagePrices(collected());
      lines.replaceChildren();
      Object.entries(saved.models || {}).forEach(([pattern, pair]) => line(pattern, pair));
      status.textContent = t("Prices saved");
      onSaved?.();
    } catch (error) { status.textContent = error.message; }
  };
  let loaded = false;
  const section = el("details.stat-prices-box", {}, [
    el("summary", { text: t("Prices of remote models") }),
    el("p.muted", { text: t("USD per million tokens read and written, from your provider's price list. A name can end with * (claude-* covers every Claude model); the first matching line wins. A local model needs no price.") }),
    lines,
    el("div.form-row", {}, [
      el("button.button.small", { type: "button", text: t("Add a model"), onclick: () => line() }),
      el("button.button.small.primary", { type: "button", text: t("Save prices"), onclick: save }),
    ]),
    status,
  ]);
  section.addEventListener("toggle", async () => {
    if (loaded || !section.open) return;
    loaded = true;
    try {
      const prices = await client.usagePrices();
      Object.entries(prices.models || {}).forEach(([pattern, pair]) => line(pattern, pair));
    } catch (error) { status.textContent = error.message; }
    if (!lines.children.length) line();
  });
  return section;
}

export function openStatsPanel(client) {
  const owner = appState.get("config")?.access?.owner !== false;
  const { body } = openDialog({ title: t("Statistics"), wide: true });
  const period = el("select", {}, PERIODS.map((days) => el("option", { value: String(days), text: t("Last {n} days", { n: days }), selected: days === 30 })));
  const scope = el("select", { hidden: !owner }, [
    el("option", { value: "mine", text: t("My usage") }), el("option", { value: "all", text: t("All users + benchmark") }),
  ]);
  const group = el("select", { hidden: true, "aria-label": t("Group") }, [el("option", { value: "", text: t("All groups") })]);
  const content = el("div");
  body.append(el("div.form-row", {}, [period, scope, group]), content);

  /** The group filter's options: every group of accounts, the chosen one kept while it exists. */
  const fillGroups = (groups) => {
    const chosen = group.value;
    group.replaceChildren(el("option", { value: "", text: t("All groups") }),
      ...groups.map((item) => el("option", { value: item.id, text: item.name })));
    group.value = groups.some((item) => item.id === chosen) ? chosen : "";
    group.hidden = scope.value !== "all" || !groups.length;
  };

  let requestId = 0;
  const load = async () => {
    const request = ++requestId;
    clear(content).append(el("p.muted", { text: t("Loading...") }));
    let stats;
    const filter = scope.value === "all" ? group.value : "";
    try { stats = await client.stats(Number(period.value), scope.value, filter); } catch (error) {
      if (request === requestId) content.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    if (request !== requestId) return;          // another period or scope was chosen meanwhile
    fillGroups(scope.value === "all" ? stats.groups || [] : []);
    const totals = stats.totals;
    clear(content);
    if (!totals.turns) {
      content.append(el("p.muted", { text: t("No answers recorded in this period yet.") }));
    } else {
      const failureRate = totals.tool_calls ? Math.round((100 * totals.tool_errors) / totals.tool_calls) : 0;
      content.append(el("div.stat-cards", {}, [
        card(t("Answers"), totals.turns), card(t("Working time"), duration(totals.seconds)),
        card(t("Average per answer"), duration(totals.seconds / totals.turns)), card(t("Tool calls"), totals.tool_calls),
        card(t("Tool failures"), `${failureRate}%`), card(t("Coding tasks"), totals.coding_turns),
        card(t("Words written (approx.)"), Math.round(totals.output_tokens * 0.7).toLocaleString()),
        card(t("Tokens read"), tokens(totals.prompt_tokens)), card(t("Tokens written"), tokens(totals.output_tokens)),
        totals.cost !== null && totals.cost !== undefined ? card(t("Estimated cost"), money(totals.cost)) : null,
      ]));
      // Answers per day as simple bars
      const peak = Math.max(...stats.per_day.map((day) => day.turns), 1);
      content.append(el("h3", { text: t("Answers per day") }), el("div.stat-bars", {}, stats.per_day.map((day) =>
        el("div.stat-bar", { title: `${day.day}: ${day.turns}`, style: `height:${Math.max(4, (100 * day.turns) / peak)}%` }))));
      const models = stats.per_model;
      content.append(el("h3", { text: t("Models") }), table(
        [t("Model"), t("Answers"), t("Average time"), t("Tokens per second"), t("Tokens read"), t("Tokens written"),
          t("Estimated cost")],
        models.map((m) => [m.model, m.turns, duration(m.avg_seconds), m.tokens_per_second ?? "-", tokens(m.prompt_tokens),
          tokens(m.output_tokens), money(m.cost)])));
      const users = stats.per_user || [];
      const groups = stats.per_group || [];
      const accountName = (u) => u.name || u.user_id || t("This computer");
      const groupNames = (u) => (u.groups || []).join(", ");
      if (groups.length) {
        const members = (g) => (g.shared_members ? `${g.members} (${t("{n} also in other groups", { n: g.shared_members })})` : g.members);
        content.append(el("h3", { text: t("Groups") }), table(
          [t("Group"), t("Members"), t("Active accounts"), t("Chats"), t("Answers"), t("Tokens read"), t("Tokens written"),
            t("Estimated cost")],
          groups.map((g) => [g.name, members(g), g.active_accounts, g.chats, g.turns, tokens(g.prompt_tokens),
            tokens(g.output_tokens), money(g.cost)])));
        if (groups.some((g) => g.shared_members)) {
          content.append(el("p.muted", { text: t("An account in several groups is counted in each of them, so the groups can add up to more than the total.") }));
        }
      }
      if (users.length) {
        const withGroups = users.some((u) => (u.groups || []).length);
        content.append(el("h3", { text: t("Accounts") }), table(
          [t("Account"), ...(withGroups ? [t("Groups")] : []), t("Chats"), t("Answers"), t("Tokens read"),
            t("Tokens written"), t("Estimated cost")],
          users.map((u) => [accountName(u), ...(withGroups ? [groupNames(u)] : []), u.chats, u.turns,
            tokens(u.prompt_tokens), tokens(u.output_tokens), money(u.cost)])));
      }
      if (totals.cost === null || totals.cost === undefined) {
        content.append(el("p.muted", { text: t("Costs appear for the models you give a price to (integrations.usage_prices in the settings): a local model costs no provider money.") }));
      }
      const exportCsv = () => {
        const head = ["model", "answers", "avg_seconds", "tokens_per_second", "prompt_tokens", "output_tokens", "cost_usd"];
        let text = csvText(head, models.map((m) => [m.model, m.turns, m.avg_seconds, m.tokens_per_second ?? "",
          m.prompt_tokens || 0, m.output_tokens || 0, m.cost ?? ""]));
        if (users.length) {
          text += "\r\n" + csvText(["account", "groups", "chats", "answers", "prompt_tokens", "output_tokens", "cost_usd"],
            users.map((u) => [accountName(u), (u.groups || []).join("; "), u.chats, u.turns, u.prompt_tokens || 0,
              u.output_tokens || 0, u.cost ?? ""]));
        }
        if (groups.length) {
          text += "\r\n" + csvText(["group", "members", "shared_members", "active_accounts", "chats", "answers",
            "prompt_tokens", "output_tokens", "cost_usd"],
          groups.map((g) => [g.name, g.members, g.shared_members, g.active_accounts, g.chats, g.turns, g.prompt_tokens || 0,
            g.output_tokens || 0, g.cost ?? ""]));
        }
        const chosen = (stats.groups || []).find((item) => item.id === stats.group);
        const suffix = chosen ? `-${chosen.name.replace(/[^\w.-]+/g, "_")}` : "";
        saveFile(`carlegid-usage-${period.value}d${suffix}.csv`, text);
      };
      content.append(el("div.form-row", {}, [el("button.button.small", { type: "button", text: t("Export CSV"), onclick: exportCsv })]));
      if (stats.tools.length) {
        content.append(el("h3", { text: t("Most used tools") }), table(
          [t("Tool"), t("Calls"), t("Failures")], stats.tools.map((tool) => [tool.tool, tool.calls, tool.failures])));
      }
      const agents = stats.per_agent || [];      // the sub-agents' telemetry: every delegated run
      if (agents.length) {
        content.append(el("h3", { text: t("Agents at work") }),
          el("p.muted", { text: t("The runs delegated to an agent: how many completed, how long they took, their failed tool calls and tokens.") }),
          table([t("Agent"), t("Runs"), t("Completed"), t("Average time"), t("Average steps"), t("Failed calls"), t("Tokens")],
            agents.map((a) => [a.agent, a.runs, `${a.complete_percent ?? 0}%`, duration(a.avg_seconds || 0), a.avg_steps ?? 0,
              `${a.failed_calls || 0}/${a.tool_calls || 0}`, (a.prompt_tokens || 0) + (a.output_tokens || 0)])));
      }
    }
    if (stats.benchmark.length) {
      content.append(el("h3", { text: t("Coding benchmark") }),
        el("p.muted", { text: t("Runs of scripts/bench/run_coding_bench.py: tasks solved with hidden tests.") }),
        table([t("Run"), t("Label"), t("Solved"), t("Total time")],
          stats.benchmark.map((run) => [run.run, run.label, `${run.passed}/${run.tasks}`, duration(run.seconds)])));
    }
  };
  if (owner && client.usagePrices) body.append(pricesSection(client, load));
  period.addEventListener("change", load);
  scope.addEventListener("change", load);
  group.addEventListener("change", load);
  load();
}
