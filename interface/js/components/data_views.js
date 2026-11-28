/**
 * Interactive data views shown in the side panel (tool show_data):
 *
 *  - table: a CSV / Excel / JSON file the user can sort (click on a column), filter
 *    (search box) and page through; rows are fetched from the engine page by page
 *  - chart: bar, line, area, scatter or pie chart drawn with Chart.js (tooltips,
 *    series that can be hidden from the legend), following the light/dark theme
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { loadVendor } from "../utils/vendor_loader.js";

const PAGE_SIZE = 100;
const SEARCH_DEBOUNCE_MS = 300;
const SERIES_COLORS = ["#10a37f", "#4f8cff", "#f59e0b", "#ef4444", "#8b5cf6", "#14b8a6", "#ec4899", "#84cc16"];

// ---------------------------------------------------------------------------
// Table
// ---------------------------------------------------------------------------

export function renderTable(preview, client) {
  const state = { offset: 0, sort: "", descending: false, search: "", sheet: preview.sheet || "" };
  const info = el("span.muted");
  const search = el("input.data-search", { type: "search", placeholder: t("Filter rows...") });
  const sheets = el("select", { hidden: true, title: t("Sheet") });
  const previous = el("button.button.small", { text: "‹" });
  const next = el("button.button.small", { text: "›" });
  const holder = el("div.data-table-holder");
  const root = el("div.data-view", {}, [el("div.data-toolbar", {}, [search, sheets, info, previous, next]), holder]);
  let searchTimer = null;
  let requestId = 0;

  const load = async () => {
    const request = ++requestId;
    let page;
    try {
      page = await client.fileTable(preview.file.id, { ...state, limit: PAGE_SIZE });
    } catch (error) {
      if (request === requestId) holder.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    if (request !== requestId) return;          // a newer page, sort or filter was asked for meanwhile
    if (page.sheets.length > 1 && !sheets.childElementCount) {
      page.sheets.forEach((name) => sheets.append(el("option", { value: name, text: name, selected: name === page.sheet })));
      sheets.hidden = false;
    }
    const first = page.total ? page.offset + 1 : 0;
    info.textContent = t("{first}-{last} of {total} rows", { first, last: page.offset + page.rows.length, total: page.total })
      + (page.total !== page.all_rows ? ` (${t("filtered from {all}", { all: page.all_rows })})` : "")
      + (page.truncated ? ` · ${t("file truncated")}` : "");
    previous.disabled = page.offset === 0;
    next.disabled = page.offset + page.rows.length >= page.total;

    const head = el("tr", {}, page.columns.map((column) => {
      const arrow = state.sort === column ? (state.descending ? " ▼" : " ▲") : "";
      return el("th", {
        text: column + arrow, title: t("Click to sort"),
        onclick: () => {
          state.descending = state.sort === column ? !state.descending : false;
          state.sort = column;
          state.offset = 0;
          load();
        },
      });
    }));
    const body = page.rows.map((row) => el("tr", {}, row.map((cell) =>
      el(typeof cell === "number" ? "td.number" : "td", { text: typeof cell === "number" ? cell.toLocaleString() : String(cell) }))));
    holder.replaceChildren(el("table.data-table", {}, [el("thead", {}, [head]), el("tbody", {}, body)]));
  };

  search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { state.search = search.value; state.offset = 0; load(); }, SEARCH_DEBOUNCE_MS);
  });
  sheets.addEventListener("change", () => { state.sheet = sheets.value; state.offset = 0; state.sort = ""; load(); });
  previous.addEventListener("click", () => { state.offset = Math.max(0, state.offset - PAGE_SIZE); load(); });
  next.addEventListener("click", () => { state.offset += PAGE_SIZE; load(); });
  load();
  return root;
}

// ---------------------------------------------------------------------------
// Chart
// ---------------------------------------------------------------------------

function themeColor(name, fallback) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

export function renderChart(preview) {
  const spec = preview.chart || {};
  const root = el("div.data-view.chart-view");
  if (!window.Chart) {
    // Chart.js is loaded on demand: the chart is drawn in this same box when the library arrives
    loadVendor("chart").then(() => root.replaceChildren(...renderChart(preview).childNodes),
      () => root.append(el("p.error-box", { text: t("The chart library is not available.") })));
    return root;
  }
  const canvas = el("canvas");
  root.append(el("div.chart-holder", {}, [canvas]));
  const textColor = themeColor("--text", "#222");
  const gridColor = themeColor("--border", "rgba(128,128,128,0.25)");
  const pie = spec.type === "pie";
  const scatter = spec.type === "scatter";
  const numericLabels = spec.labels.every((label) => label !== "" && !Number.isNaN(Number(label)));

  const datasets = spec.series.map((series, index) => {
    const color = SERIES_COLORS[index % SERIES_COLORS.length];
    const data = scatter
      ? series.values.map((value, i) => ({ x: numericLabels ? Number(spec.labels[i]) : i + 1, y: value })).filter((point) => point.y !== null)
      : series.values;
    return {
      label: series.name, data,
      backgroundColor: pie ? spec.labels.map((_, i) => SERIES_COLORS[i % SERIES_COLORS.length]) : `${color}${spec.type === "bar" ? "cc" : "33"}`,
      borderColor: pie ? themeColor("--bg-app", "#fff") : color,
      borderWidth: pie ? 2 : 2, fill: spec.type === "area", tension: 0.25, pointRadius: scatter ? 3 : spec.labels.length > 80 ? 0 : 2,
      spanGaps: true,
    };
  });
  const axis = (title) => ({
    ticks: { color: textColor, maxTicksLimit: 14 }, grid: { color: gridColor },
    title: { display: Boolean(title), text: title, color: textColor },
  });
  // The chart is created when the canvas is in the page (it needs its size)
  requestAnimationFrame(() => {
    new window.Chart(canvas, {
      type: spec.type === "area" ? "line" : spec.type,
      data: { labels: scatter ? undefined : spec.labels, datasets },
      options: {
        responsive: true, maintainAspectRatio: false, animation: { duration: 250 },
        interaction: pie ? undefined : { mode: scatter ? "nearest" : "index", intersect: false },
        plugins: {
          legend: { display: pie || spec.series.length > 1, labels: { color: textColor } },
          title: { display: Boolean(preview.title), text: preview.title, color: textColor, font: { size: 15 } },
        },
        scales: pie ? {} : { x: { ...axis(spec.x_label), type: scatter ? "linear" : "category" }, y: axis(spec.y_label) },
      },
    });
  });
  return root;
}
