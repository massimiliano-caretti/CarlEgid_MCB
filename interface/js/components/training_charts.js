// @ts-check
/**
 * FEAT-1: the live charts of a fine-tuning run (GET /api/training/runs/{handle}/history, the worker's
 * metrics/history.jsonl): training and validation loss, speed (tokens per second, step time), GPU memory and
 * temperature. Each poll asks only for the points after the last one (`since`), every POLL_MS while the run is active
 * and the dialog is open; the charts redraw without animation. A validation loss rising while the training loss falls
 * is told in words: the model is starting to memorise the examples.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { loadVendor } from "../utils/vendor_loader.js";
import { openDialog } from "./dialog.js";

const POLL_MS = 3000;
/** The three charts: the title and the [history key, legend] of each line (the keys of lora_scalars.py). */
const panels = () => [
  { title: t("Loss"), series: [["train/loss", t("Training")], ["eval/loss", t("Validation")]] },
  { title: t("Speed"), series: [["train/tokens_per_s", t("Tokens per second")], ["train/step_time_s", t("Seconds per step")]] },
  { title: "GPU", gpu: true, series: [["system/vram_device_mb", t("VRAM used (MB)")], ["system/vram_allocated_mb", t("VRAM allocated (MB)")],
    ["system/gpu_temperature_c", t("GPU temperature (°C)")], ["system/cpu_temperature_c", t("CPU temperature (°C)")]] },
];
const COLORS = ["#d97757", "#4f8fdc", "#6aa84f", "#b67ad6"];

/** @param {string} name @param {string} fallback */
const themeColor = (name, fallback) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;

/**
 * The validation loss went up for its last three readings while the training loss kept falling.
 * @param {{x: number, y: number}[]} train @param {{x: number, y: number}[]} evaluation
 */
export function overfitting(train, evaluation) {
  if (evaluation.length < 4 || train.length < 2) return false;
  const last = evaluation.slice(-4).map((point) => point.y);
  const rising = last[1] > last[0] && last[2] > last[1] && last[3] > last[2];
  const since = evaluation[evaluation.length - 4].x;
  const trainSince = train.filter((point) => point.x >= since);
  return rising && trainSince.length >= 2 && trainSince[trainSince.length - 1].y < trainSince[0].y;
}

/**
 * @param {any} client
 * @param {string} handle
 * @param {boolean} active
 */
export async function openCharts(client, handle, active) {
  let open = true, timer = 0;
  /** @type {any[]} */
  let charts = [];
  const stop = () => { open = false; window.clearTimeout(timer); charts.forEach((chart) => chart.destroy()); charts = []; };
  const { body, close } = openDialog(/** @type {any} */ ({ title: t("Live charts of {run}", { run: handle }), wide: true, onClose: stop }));
  const note = el("p.muted", { text: t("Loading…") });
  const warning = el("p.error-box.training-overfit", { hidden: true,
    text: t("The validation loss is rising while the training loss falls: the model is starting to memorise the examples. A checkpoint from before is likely the better one.") });
  const grid = el("div.training-charts");
  body.append(note, warning, grid);
  try { await loadVendor("chart"); } catch (_) { note.textContent = t("The chart library is not available."); return close; }
  if (!open) return close;
  const Chart = /** @type {any} */ (window).Chart;
  const text = themeColor("--text", "#222"), lines = themeColor("--border", "rgba(128,128,128,0.25)");
  /** @type {Record<string, {x: number, y: number}[]>} */
  const data = {};
  charts = panels().map((panel) => {
    const canvas = el("canvas");
    grid.append(el("div.training-chart", {}, [el("h4", { text: panel.title }), el("div.chart-holder", {}, [canvas])]));
    return new Chart(canvas, {
      type: "line",
      data: { datasets: panel.series.map(([key, label], index) => {
        data[key] = data[key] || [];
        return { label, data: data[key], borderColor: COLORS[index], backgroundColor: `${COLORS[index]}33`,
          borderWidth: 2, pointRadius: key === "eval/loss" ? 3 : 0, tension: 0.2, spanGaps: true, yAxisID: key.endsWith("_c") ? "heat" : "y" };
      }) },
      options: {
        animation: false, parsing: false, normalized: true, responsive: true, maintainAspectRatio: false,
        interaction: { mode: "nearest", intersect: false },
        plugins: { legend: { labels: { color: text } }, decimation: { enabled: true, algorithm: "lttb", samples: 800 } },
        scales: {
          x: { type: "linear", title: { display: true, text: t("step"), color: text }, ticks: { color: text }, grid: { color: lines } },
          y: { ticks: { color: text }, grid: { color: lines } },
          heat: { display: Boolean(panel.gpu), position: "right", ticks: { color: text }, grid: { drawOnChartArea: false } },
        },
      },
    });
  });
  let since = 0, total = 0;
  const poll = async () => {
    if (!open) return;
    try {
      const page = await client.request(`/api/training/runs/${encodeURIComponent(handle)}/history?since=${since}`);
      since = page.next;
      for (const point of page.points) {
        for (const key of Object.keys(data)) {
          if (typeof point[key] === "number") data[key].push({ x: point.step, y: point[key] });
        }
      }
      total += page.points.length;
      if (!open) return;
      if (page.points.length) charts.forEach((chart) => chart.update("none"));
      note.textContent = total ? t("{count} readings, step {step}", { count: total, step: page.points.length
        ? page.points[page.points.length - 1].step : (data["train/loss"].at(-1)?.x ?? 0) }) : t("No reading yet: the first ones arrive with the first steps.");
      warning.hidden = !overfitting(data["train/loss"], data["eval/loss"]);
    } catch (error) {
      note.textContent = /** @type {Error} */ (error).message;
    }
    if (open && active) timer = window.setTimeout(poll, POLL_MS);
  };
  poll();
  return close;
}
