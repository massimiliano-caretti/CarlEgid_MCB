// @ts-check
/**
 * The live metrics page's line of the coding sessions' containers (PC-3.1), in the Machine group
 * (metrics_sections.js), from the monitor's "containers" part (engine/sandbox/session/report.py monitor_part):
 * how many run and how many run a command now, then one row per container (project, image, runtime, idle time,
 * network, commands run). Hidden while sandbox.session_container is off and none runs. Read only.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { duration } from "./metrics_format.js";

/** One running container. @param {any} item */
function row(item) {
  const state = item.busy ? t("running a command")
    : t("idle for {time}", { time: duration((item.idle_s || 0) * 1000) });
  return el("li", {}, [
    el("span.metrics-container-icon", { "aria-hidden": "true", text: item.busy ? "▶" : "📦" }),
    el("strong", { text: item.project || item.name }),
    ` · ${[item.image, item.runtime, state, item.network ? t("network on") : t("network off"),
      t("commands: {count}", { count: item.runs || 0 })].filter(Boolean).join(" · ")}`]);
}

/** The line: {node, update(part)}. */
export function containersLine() {
  const summary = el("p.metrics-containers-summary", { role: "status" });
  const list = el("ul.metrics-jobs", { "aria-label": t("Session containers running now") });
  const node = el("div.metrics-containers", { hidden: true }, [
    el("h3.metrics-subtitle", { text: t("Session containers") }), summary, list]);

  /** @param {any} part */
  function update(part) {
    node.hidden = !part;
    if (!part) return;
    const running = Array.isArray(part.containers) ? part.containers : [];
    summary.textContent = running.length
      ? t("Running: {count} · running a command now: {busy}", { count: running.length, busy: part.busy || 0 })
      : t("None running now: a coding session starts its container at its first command.");
    list.replaceChildren(...running.map(row));
  }
  return { node, update };
}
