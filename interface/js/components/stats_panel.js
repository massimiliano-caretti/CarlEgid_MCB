/**
 * Usage statistics: how much CarlEgid is used, how long answers take, which tools
 * are used and fail, and (for the owner) the history of the coding benchmark.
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

function table(headers, rows) {
  return el("table.audit-table", {}, [
    el("thead", {}, [el("tr", {}, headers.map((header) => el("th", { text: header })))]),
    el("tbody", {}, rows.map((row) => el("tr", {}, row.map((cell) => el("td", { text: String(cell ?? "") }))))),
  ]);
}

export function openStatsPanel(client) {
  const owner = appState.get("config")?.access?.owner !== false;
  const { body } = openDialog({ title: t("Statistics"), wide: true });
  const period = el("select", {}, PERIODS.map((days) => el("option", { value: String(days), text: t("Last {n} days", { n: days }), selected: days === 30 })));
  const scope = el("select", { hidden: !owner }, [
    el("option", { value: "mine", text: t("My usage") }), el("option", { value: "all", text: t("All users + benchmark") }),
  ]);
  const content = el("div");
  body.append(el("div.form-row", {}, [period, scope]), content);

  let requestId = 0;
  const load = async () => {
    const request = ++requestId;
    clear(content).append(el("p.muted", { text: t("Loading...") }));
    let stats;
    try { stats = await client.stats(Number(period.value), scope.value); } catch (error) {
      if (request === requestId) content.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    if (request !== requestId) return;          // another period or scope was chosen meanwhile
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
      ]));
      // Answers per day as simple bars
      const peak = Math.max(...stats.per_day.map((day) => day.turns), 1);
      content.append(el("h3", { text: t("Answers per day") }), el("div.stat-bars", {}, stats.per_day.map((day) =>
        el("div.stat-bar", { title: `${day.day}: ${day.turns}`, style: `height:${Math.max(4, (100 * day.turns) / peak)}%` }))));
      content.append(el("h3", { text: t("Models") }), table(
        [t("Model"), t("Answers"), t("Average time"), t("Tokens per second")],
        stats.per_model.map((m) => [m.model, m.turns, duration(m.avg_seconds), m.tokens_per_second ?? "-"])));
      if (stats.tools.length) {
        content.append(el("h3", { text: t("Most used tools") }), table(
          [t("Tool"), t("Calls"), t("Failures")], stats.tools.map((tool) => [tool.tool, tool.calls, tool.failures])));
      }
    }
    if (stats.benchmark.length) {
      content.append(el("h3", { text: t("Coding benchmark") }),
        el("p.muted", { text: t("Runs of scripts/bench/run_coding_bench.py: tasks solved with hidden tests.") }),
        table([t("Run"), t("Label"), t("Solved"), t("Total time")],
          stats.benchmark.map((run) => [run.run, run.label, `${run.passed}/${run.tasks}`, duration(run.seconds)])));
    }
  };
  period.addEventListener("change", load);
  scope.addEventListener("change", load);
  load();
}
