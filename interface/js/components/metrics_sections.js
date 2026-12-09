// @ts-check
/**
 * The live metrics page's "Cache and drafting" and "Machine" groups (metrics_page.js):
 *
 *   buildCache()     the prompt cache (hits over queried tokens, from every call and from llama-server's own counters),
 *                    the KV cache per llama-server slot, then speculative decoding per drafter: drafted, accepted,
 *                    acceptance and the speed it bought against the same model without a drafter; the drafters'
 *                    totals saved across restarts
 *   buildMachine()   each GPU card of every vendor (use, VRAM or shared memory, temperature, power, clocks), who
 *                    holds the GPU, the resident models
 *                    (CarlEgid's or another program's), CPU, RAM, CarlEgid's processes, the jobs running and the
 *                    coding sessions' containers (metrics_containers.js)
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { meter, ring, sparkline } from "./metrics_charts.js";
import { containersLine } from "./metrics_containers.js";
import { count, duration, explain, judge, known, megabytes, number, rate, share } from "./metrics_format.js";
import { badge, engineName, group, table, tile, tokensLine } from "./metrics_view.js";

/** The acceptance with its state, as a cell. @param {any} value */
function acceptanceCell(value) {
  const judged = judge("acceptance", value);
  return el("span.metrics-cell-state", {}, [share(value), judged.state !== "none" ? badge(judged.state) : null]);
}

/** "1.29×" or unknown. @param {any} value */
const times = (value) => (known(value) ? `${number(value, 2)}×` : t("unknown"));

// ---------------------------------------------------------------- Cache and drafting

export function buildCache() {
  const hitRing = ring({ size: 64 });
  const hits = tile({ key: "cacheHit", label: t("Prompt cache hits"), chart: hitRing });
  const llamaHits = tile({ key: "cacheHit", label: t("llama-server prefix cache") });
  const kv = tile({ key: "kv", label: t("KV cache in use") });
  const acceptance = tile({ key: "acceptance", label: t("Drafting acceptance") });
  const drafted = tile({ key: "drafted", label: t("Drafted tokens") });
  const accepted = tile({ key: "accepted", label: t("Accepted tokens") });
  const slots = el("ul.metrics-slots", { "aria-label": t("llama-server slots") });
  const slotsEmpty = el("p.metrics-empty", { text: t("No llama-server running, or it does not say its slots.") });
  const drafters = table([
    { label: t("Engine"), cell: (row) => engineName(row.engine) },
    { label: t("Model"), cell: (row) => el("span.metrics-model", { text: row.model, title: row.model }) },
    { label: t("Drafter"), cell: (row) => (row.drafter === "none" ? t("none") : row.drafter) },
    { label: t("Calls"), cell: (row) => count(row.requests), number: true },
    { label: t("Drafted"), tip: explain("drafted"), cell: (row) => count(row.drafted), number: true },
    { label: t("Accepted"), tip: explain("accepted"), cell: (row) => count(row.accepted), number: true },
    { label: t("Acceptance"), tip: explain("acceptance"), cell: (row) => acceptanceCell(row.acceptance) },
    { label: t("Speed"), tip: explain("turnSpeed"), cell: (row) => rate(row.tokens_per_s), number: true },
    { label: t("Speed-up"), tip: explain("speedup"), cell: (row) => times(row.speedup), number: true },
  ], { caption: t("Speculative decoding per drafter"), empty: t("No call measured yet") });
  const saved = table([
    { label: t("Model"), cell: (row) => el("span.metrics-model", { text: row.model, title: row.model }) },
    { label: t("Kind of request"), cell: (row) => row.kind || "-" },
    { label: t("Drafter"), cell: (row) => row.drafter || "-" },
    { label: t("Drafted"), cell: (row) => count(row.drafted), number: true },
    { label: t("Accepted"), cell: (row) => count(row.accepted), number: true },
    { label: t("Acceptance"), cell: (row) => acceptanceCell(row.acceptance) },
    { label: t("Speed"), cell: (row) => rate(row.tokens_per_s), number: true },
  ], { caption: t("Drafters saved across restarts"), empty: t("Nothing saved yet.") });

  const node = group("metrics-cache", t("Cache and drafting"),
    t("What the engines did not have to compute again, and what speculative decoding guessed right."), [
      el("div.metrics-tiles", {}, [hits.node, llamaHits.node, kv.node, acceptance.node, drafted.node,
        accepted.node]),
      el("h3.metrics-subtitle", { text: t("KV cache per llama-server slot") }), slots, slotsEmpty,
      el("h3.metrics-subtitle", { text: t("Speculative decoding per drafter") }), drafters.node,
      el("details.metrics-more", {}, [el("summary", { text: t("Saved across restarts") }), saved.node])]);

  /** @param {any} snap */
  function update(snap) {
    const totals = snap.inference?.totals || {};
    const llama = snap.servers?.llama_server || null;
    const counters = llama?.metrics || {};
    const cache = judge("cache", totals.cache_hit_rate);
    hitRing.update(totals.cache_hit_rate, cache.state);
    hits.set({ value: totals.cache_hit_rate, format: (v) => share(v), ...cache,
      sub: totals.queried_tokens ? tokensLine(totals.cached_tokens, totals.queried_tokens)
        : t("No engine said what its cache held yet") });
    const prefix = judge("cache", counters.prefix_hit_rate);
    llamaHits.set({ value: counters.prefix_hit_rate ?? null, format: (v) => share(v), ...prefix,
      sub: !llama ? t("llama-server is not running") : llama.metrics ? tokensLine(
        counters.prompt_tokens_cached_total, counters.prompt_tokens_total) : t("Its /metrics is off or not read") });
    const slotRows = llama?.slots || [];
    const fullest = slotRows.reduce((top, row) => Math.max(top, row.fill ?? 0), 0);
    const usage = llama?.kv_cache_usage ?? (slotRows.length ? fullest : null);
    const kvJudged = judge("kv", usage);
    kv.set({ value: usage, format: (v) => share(v), ...kvJudged,
      sub: slotRows.length ? t("Slots: {count}", { count: slotRows.length }) : "" });
    const value = totals.acceptance ?? counters.acceptance ?? null;
    const accept = judge("acceptance", value);
    acceptance.set({ value, format: (v) => share(v), ...accept });
    drafted.set({ value: totals.drafted || counters.spec_decode_num_draft_tokens_total || 0, format: count });
    accepted.set({ value: totals.drafted ? totals.accepted : counters.spec_decode_num_accepted_tokens_total ?? 0,
      format: count });
    slots.replaceChildren(...slotRows.map((row) => {
      const bar = meter(t("Slot {id}", { id: row.id }));
      const judged = judge("kv", row.fill);
      bar.update(row.fill, judged.state, t("{used} of {total} tokens", { used: count(row.tokens),
        total: count(row.n_ctx) }));
      return el("li.metrics-slot", { "data-tip": explain("kv") }, [
        el("span.metrics-slot-name", { text: t("Slot {id}", { id: row.id }) }), bar.node,
        el("span.metrics-slot-meta", { text: [t("{used} of {total} tokens", { used: count(row.tokens),
          total: count(row.n_ctx) }), row.processing ? t("working") : t("idle"),
        row.speculative ? t("drafting on") : ""].filter(Boolean).join(" · ") })]);
    }));
    slotsEmpty.hidden = slotRows.length > 0;
    drafters.update(snap.inference?.drafters || []);
    saved.update(snap.saved || []);
  }
  return { node, update };
}

// ---------------------------------------------------------------- Machine

/** One GPU's card: its tiles, kept while the GPU list does not change. @param {any} device */
function gpuCard(device) {
  const spark = sparkline({ label: t("GPU use over the last minutes") });
  const use = tile({ key: "gpuUtil", label: t("Use"), chart: spark });
  // a unified-memory card (Apple, AMD Strix Halo, DGX Spark) uses a share of the RAM: said so, not "VRAM"
  const vramBar = meter(device.unified ? t("Shared memory in use") : t("Video memory in use"));
  const vram = tile({ key: "vram", label: device.unified ? t("Shared memory") : t("VRAM"), extra: [vramBar.node] });
  const heat = tile({ key: "temperature", label: t("Temperature") });
  const power = tile({ key: "power", label: t("Power") });
  const clocks = tile({ key: "clocks", label: t("Clocks") });
  const name = el("h3.metrics-card-title", { text: device.name || t("GPU {index}", { index: device.index }) });
  const node = el("div.metrics-card", {}, [name, el("div.metrics-tiles.compact", {}, [use.node, vram.node, heat.node,
    power.node, clocks.node])]);
  /** @param {any} row @param {any} history */
  function update(row, history) {
    history.push(row.utilization_pct);
    spark.update(history.values, { max: 100, describe: (last) => (known(last) ? `${last}%` : t("unknown")) });
    use.set({ value: row.utilization_pct, format: (v) => `${number(v, 0)}%` });
    const used = row.memory_used_mb;
    const total = row.memory_total_mb;
    const fill = known(used) && total ? used / total : null;
    const vramJudged = judge("vram", fill);
    vramBar.update(fill, vramJudged.state);
    vram.set({ value: used, format: megabytes, ...vramJudged,
      sub: known(total) ? t("of {total} ({share})", { total: megabytes(total), share: share(fill) }) : "" });
    const hot = judge("temperature", row.temperature_c);
    heat.set({ value: row.temperature_c, format: (v) => `${number(v, 0)} °C`, ...hot });
    power.set({ value: row.power_w, format: (v) => `${number(v, 0)} W`,
      sub: known(row.power_limit_w) ? t("limit {limit}", { limit: `${number(row.power_limit_w, 0)} W` }) : "" });
    clocks.set({ value: row.clock_sm_mhz, format: (v) => `${number(v, 0)} MHz`,
      sub: known(row.clock_mem_mhz) ? t("memory {memory} · highest {highest}", {
        memory: `${number(row.clock_mem_mhz, 0)} MHz`,
        highest: known(row.clock_sm_max_mhz) ? `${number(row.clock_sm_max_mhz, 0)} MHz` : t("unknown") }) : "" });
  }
  return { node, update };
}

const OWNERS = { carlegid: () => t("CarlEgid"), other: () => t("another program"), leaving: () => t("leaving") };
const OLLAMA_UNREAD = { unreachable: () => t("Ollama does not answer"), slow: () => t("Ollama answered too slowly"),
  unknown: () => t("unknown") };

/** What holds the GPU now, in a sentence. @param {any} holders */
export function holdersText(holders) {
  if (!holders) return t("unknown");
  const parts = [];
  if (holders.requests) parts.push(t("model requests: {count}", { count: holders.requests }));
  if (holders.generation_running) parts.push(t("a generation"));
  if (holders.generations_waiting) {
    parts.push(t("generations waiting: {count}", { count: holders.generations_waiting }));
  }
  for (const lease of holders.background || []) {
    parts.push(lease.holding ? t("{holder} (on the GPU)", { holder: lease.holder })
      : t("{holder} (paused)", { holder: lease.holder }));
  }
  // Nobody's request: the GPU may still hold loaded models and other programs' memory (the cards and the table say)
  return parts.length ? parts.join(" · ") : t("No request is using the GPU now");
}

export function buildMachine() {
  const cards = el("div.metrics-cards");
  const noGpu = el("p.metrics-empty", { text: t("No GPU card read on this computer") });
  let gpus = [];
  let shape = "";
  const holders = el("p.metrics-holders", { tabindex: "0", "data-tip": explain("holders") });
  const resident = table([
    { label: t("Engine"), cell: (row) => engineName(row.engine) },
    { label: t("Model"), cell: (row) => el("span.metrics-model", { text: row.model, title: row.model }) },
    { label: t("Whose"), cell: (row) => el(`span.metrics-owner.${row.owner || "unknown"}`, {
      text: OWNERS[row.owner]?.() || t("unknown") }) },
    { label: t("VRAM"), cell: (row) => megabytes(row.vram_mb), number: true },
    { label: t("Context"), cell: (row) => count(row.context), number: true },
  ], { caption: t("Models loaded now"), empty: t("No model loaded now.") });
  const cpuBar = meter(t("Processor in use"));
  const cpu = tile({ key: "cpu", label: t("Processor"), extra: [cpuBar.node] });
  const ramBar = meter(t("Memory in use"));
  const ram = tile({ key: "ram", label: t("Memory"), extra: [ramBar.node] });
  const own = tile({ key: "processes", label: t("CarlEgid's processes") });
  const top = table([
    { label: t("Process"), cell: (row) => row.name },
    { label: t("PID"), cell: (row) => String(row.pid), number: true },
    { label: t("Memory"), cell: (row) => megabytes(row.rss_mb), number: true },
    { label: t("Processor"), cell: (row) => (known(row.cpu_pct) ? `${number(row.cpu_pct, 0)}%` : t("unknown")),
      number: true },
  ], { caption: t("CarlEgid's largest processes"), empty: t("unknown") });
  const jobs = el("ul.metrics-jobs", { "aria-label": t("Jobs running") });
  const containers = containersLine();               // the coding sessions' containers (PC-3.1)
  const node = group("metrics-machine", t("Machine"), t("This computer now: GPU, processor, memory and who uses them."),
    [cards, noGpu, el("h3.metrics-subtitle", { text: t("Who holds the GPU") }), holders,
      el("h3.metrics-subtitle", { text: t("Models loaded now") }), resident.node,
      el("div.metrics-tiles", {}, [cpu.node, ram.node, own.node]), top.node,
      el("h3.metrics-subtitle", { text: t("Jobs running") }), jobs, containers.node]);

  /** @param {any} snap @param {{history: (name: string) => any}} page */
  function update(snap, page) {
    const monitor = snap.monitor || {};
    const devices = monitor.gpu?.devices || [];
    const now = devices.map((row) => `${row.index}:${row.name}`).join("|");
    if (now !== shape) {
      shape = now;
      gpus = devices.map((row) => gpuCard(row));
      cards.replaceChildren(...gpus.map((card) => card.node));
    }
    devices.forEach((row, index) => gpus[index].update(row, page.history(`gpu-${row.index}`)));
    noGpu.hidden = devices.length > 0;
    holders.textContent = holdersText(monitor.gpu?.holders);
    resident.update(monitor.gpu?.resident || []);
    // Ollama not read (not running, slow, unknown): its loaded models are not known, never "none"
    const unread = OLLAMA_UNREAD[monitor.ollama];
    resident.setEmpty(unread ? t("Ollama's loaded models were not read: {reason}.", { reason: unread() })
      : t("No model loaded now."));
    const machine = monitor.machine || {};
    const cpuJudged = { state: "none", why: "" };
    cpuBar.update(known(machine.cpu_pct) ? machine.cpu_pct / 100 : null, cpuJudged.state);
    cpu.set({ value: machine.cpu_pct, format: (v) => `${number(v, 0)}%`,
      sub: [machine.cpus ? t("cores: {count}", { count: machine.cpus }) : "",
        known(machine.load_1m) ? t("load {load}", { load: number(machine.load_1m, 2) }) : ""]
        .filter(Boolean).join(" · ") });
    const ramShare = machine.ram_total_mb ? machine.ram_used_mb / machine.ram_total_mb : null;
    const ramJudged = judge("ram", ramShare);
    ramBar.update(ramShare, ramJudged.state);
    ram.set({ value: machine.ram_used_mb ?? null, format: megabytes, ...ramJudged,
      sub: machine.ram_total_mb ? t("of {total} ({share})", { total: megabytes(machine.ram_total_mb),
        share: share(ramShare) }) : "" });
    const processes = monitor.processes || {};
    own.set({ value: processes.rss_mb ?? null, format: megabytes,
      sub: processes.count ? t("processes: {count} · processor {cpu}", { count: processes.count,
        cpu: known(processes.cpu_pct) ? `${number(processes.cpu_pct, 0)}%` : t("unknown") }) : "" });
    top.update(processes.top || []);
    const running = monitor.jobs || [];
    const calibration = monitor.calibration?.running ? monitor.calibration : null;
    jobs.replaceChildren(...running.map((job) => el("li", {}, [el("strong", { text: job.title || job.kind }),
      ` · ${[job.kind, job.detail, duration((job.elapsed_s || 0) * 1000)].filter(Boolean).join(" · ")}`])),
    ...(calibration ? [el("li", {}, [el("strong", { text: t("Engine calibration") }),
      ` · ${[calibration.model, calibration.engine].filter(Boolean).join(" · ")}`])] : []),
    ...(running.length || calibration ? [] : [el("li.metrics-empty", { text: t("No job running.") })]));
    containers.update(monitor.containers || null);
  }
  return { node, update };
}
