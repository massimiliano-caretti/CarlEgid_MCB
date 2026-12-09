// @ts-check
/**
 * The live metrics page's "Engines" group (metrics_page.js): one card per inference engine, with what CarlEgid
 * measured of its calls and what the engine says about itself. A number an engine does not report is "unknown".
 *
 *   Ollama          reachable or not, its calls (speed, prompt reading of the new tokens only, cache hits)
 *   llama-server    the running model, its context and drafter, its own counters (/metrics), its Mixture-of-Experts
 *                   placement: which layers keep their experts on the GPU and which in RAM
 *   colibrì         the model CarlEgid started and its calls
 *   vLLM            its /metrics: requests running and waiting, KV cache, prefix cache, drafting
 *   Strata          its /metrics: live speed, experts found in VRAM, PCIe share, expert blocks read from RAM and from
 *                   the file, drafting, its conversation cache, its newest requests
 *
 * A card's facts are updated in place while they stay the same list (the focus stays where it is).
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { layerStrip, meter } from "./metrics_charts.js";
import {
  bytes, clock, count, duration, explain, judge, known, megabytes, number, rate, share,
} from "./metrics_format.js";
import { group, table } from "./metrics_view.js";

const STATES = { on: ["ok", mark("answering")], idle: ["ok", mark("idle")], off: ["none", mark("not configured")],
  down: ["bad", mark("not answering")], slow: ["watch", mark("slow to answer")], unknown: ["none", mark("unknown")] };

/** A list of facts (label, value, explanation), updated in place while the labels stay the same. */
function facts() {
  const node = el("dl.metrics-facts");
  let labels = "";
  /** @type {HTMLElement[]} */
  let values = [];
  /** @param {any[][]} items [label, value, explanation?] */
  function update(items) {
    const now = items.map(([label]) => label).join("|");
    if (now !== labels) {
      labels = now;
      values = items.map(() => el("dd"));
      node.replaceChildren(...items.flatMap(([label, , tip], index) => [el("div.metrics-fact", tip ? {
        tabindex: "0", "data-tip": tip } : {}, [el("dt", { text: label }), values[index]])]));
    }
    items.forEach(([, value], index) => {
      if (values[index].textContent !== value) values[index].textContent = value;
    });
  }
  return { node, update };
}

/** An engine's card. @param {string} name @param {string} intro */
function card(name, intro) {
  const state = el("span.metrics-engine-state");
  const list = facts();
  const extra = el("div.metrics-engine-extra");
  const node = el("article.metrics-engine", { "aria-label": name }, [
    el("header.metrics-engine-head", {}, [el("h3.metrics-card-title", { text: name }), state]),
    el("p.metrics-engine-intro", { text: intro }), list.node, extra]);
  /** @param {keyof typeof STATES} key @param {any[][]} items */
  function update(key, items) {
    const [tone, word] = STATES[key] || STATES.unknown;
    state.replaceChildren(el("span", { text: t(word) }));
    state.className = `metrics-engine-state state-${tone}`;
    list.update(items);
  }
  return { node, update, extra };
}

/** The numbers CarlEgid measured of an engine's calls. @param {any} row */
function measured(row) {
  if (!row) return [[t("Calls"), t("none yet"), explain("requests")]];
  return [[t("Calls"), count(row.requests), explain("requests")],
    [t("Writing speed"), rate(row.tokens_per_s), explain("turnSpeed")],
    [t("Prompt reading"), rate(row.prompt_tokens_per_s), explain("promptSpeed")],
    [t("Prompt cache hits"), share(row.cache_hit_rate), explain("cacheHit")],
    [t("Success"), share(row.success_rate, 1), explain("success")]];
}

/** "5,768 of 131,072 (4%)" or unknown. @param {any} part @param {any} whole */
const ofTotal = (part, whole) => (known(part) && known(whole) && whole > 0
  ? `${t("{part} of {whole}", { part: count(part), whole: count(whole) })} (${share(part / whole)})` : t("unknown"));

export function buildEngines() {
  const ollama = card("Ollama", t("CarlEgid's default engine: the numbers come from its answers."));
  const llama = card("llama-server", t("CarlEgid's own llama.cpp server: its answers, its /slots and its /metrics."));
  const moeBox = el("div.metrics-moe");
  llama.extra.append(moeBox);
  const colibri = card("colibrì", t("The colibrì server CarlEgid started, when there is one."));
  const vllm = card("vLLM", t("A vLLM server: its /metrics, read every few seconds."));
  const strata = card("Strata", t("A Strata server: its /metrics, read every few seconds (nothing else is asked)."));
  const strataRows = table([
    { label: t("Time"), cell: (row) => clock(row.time) },
    { label: t("Prompt"), cell: (row) => count(row.prompt_tokens), number: true },
    { label: t("Reused"), cell: (row) => count(row.reused_tokens), number: true },
    { label: t("Written"), cell: (row) => count(row.output_tokens), number: true },
    { label: t("First token"), tip: explain("ttft"), cell: (row) => duration(row.ttft_ms), number: true },
    { label: t("Prompt reading"), tip: explain("promptSpeed"), cell: (row) => rate(row.prompt_tokens_per_s),
      number: true },
    { label: t("Speed"), cell: (row) => rate(row.tokens_per_s), number: true },
    { label: t("Experts in VRAM"), tip: explain("expertHit"), cell: (row) => share(row.hit_rate), number: true },
    { label: t("End"), cell: (row) => row.finish || "-" },
  ], { caption: t("Strata's newest requests"), empty: t("No request yet.") });
  const strataNote = el("p.metrics-engine-note");
  const strataContext = meter(t("Strata's context in use"));
  strata.extra.append(strataContext.node, strataNote, strataRows.node);
  const prometheus = el("p.metrics-note", { text: t(
    "Prometheus and Grafana: GET /metrics on the engine's address (setting telemetry.prometheus), vLLM names too.") });
  const node = group("metrics-engines", t("Engines"),
    t("Each inference engine: what CarlEgid measured and what it says."), [
      el("div.metrics-engine-grid", {}, [ollama.node, llama.node, colibri.node, vllm.node, strata.node]),
      prometheus]);

  /** @param {any} snap */
  function update(snap) {
    const engines = snap.inference?.engines || {};
    const resident = snap.monitor?.gpu?.resident || [];
    const ollamaState = snap.monitor?.ollama;
    const models = resident.filter((row) => row.engine === "ollama");
    ollama.update(ollamaState === "ok" ? "on" : ollamaState === "slow" ? "slow" : ollamaState === "unreachable"
      ? "down" : "unknown", [[t("Models loaded"), models.length ? models.map((row) => row.model).join(", ")
      : t("none"), explain("resident")], ...measured(engines.ollama)]);

    const server = snap.servers?.llama_server;
    const counters = server?.metrics || {};
    const busy = (server?.slots || []).some((row) => row.processing);
    llama.update(server ? (busy ? "on" : "idle") : "off", server ? [
      [t("Model"), server.model || t("unknown")], [t("Context"), count(server.context)],
      [t("Drafter"), server.speculation || t("none"), explain("drafted")],
      [t("Prefix cache hits"), share(counters.prefix_hit_rate), explain("cacheHit")],
      [t("Drafting acceptance"), share(counters.acceptance), explain("acceptance")],
      [t("Its counters"), server.metrics ? t("read") : t("off (it needs --metrics)")],
      ...measured(engines["llama-server"])] : [[t("Model"), t("none running")]]);
    const moe = snap.moe;
    moeBox.replaceChildren(...(moe?.layers?.length ? [
      el("h4.metrics-moe-title", { tabindex: "0", "data-tip": explain("moe"), text: t("Experts: GPU or RAM") }),
      layerStrip(moe.layers, megabytes),
      el("p.metrics-moe-legend", {}, [el("span.metrics-swatch.gpu", { "aria-hidden": "true" }),
        t("Layers on the GPU: {count} ({size})", { count: moe.gpu_layers, size: megabytes(moe.gpu_expert_mb) }),
        el("span.metrics-swatch.ram", { "aria-hidden": "true" }),
        t("Layers in RAM: {count} ({size})", { count: moe.ram_layers, size: megabytes(moe.ram_expert_mb) })])]
      : []));

    const own = resident.filter((row) => row.engine === "colibri");
    colibri.update(own.length ? "on" : engines.colibri ? "idle" : "off", own.length || engines.colibri ? [
      [t("Model"), own.map((row) => row.model).join(", ") || t("unknown")], ...measured(engines.colibri)]
      : [[t("Model"), t("none running")]]);

    const v = snap.servers?.vllm;
    const vm = v?.metrics;
    const kv = judge("kv", vm?.kv_cache_usage);
    vllm.update(!v ? "off" : vm ? "on" : "down", !v ? [[t("Address"), t("not configured")]] : [
      [t("Address"), v.url || t("unknown")], [t("Model"), v.model || t("unknown")],
      [t("Running"), count(vm?.running), explain("running")], [t("Waiting"), count(vm?.waiting), explain("waiting")],
      [t("KV cache in use"), share(vm?.kv_cache_usage) + (kv.state === "bad" ? ` ${t("(full)")}` : ""),
        explain("kv")],
      [t("Prefix cache hits"), share(vm?.prefix_hit_rate), explain("cacheHit")],
      [t("Drafting acceptance"), share(vm?.acceptance), explain("acceptance")],
      [t("Prompt tokens"), count(vm?.prompt_tokens)], [t("Tokens written"), count(vm?.generated)]]);

    const s = snap.servers?.strata;
    const strataItems = !s ? [[t("Address"), t("not configured")]] : !s.reachable
      ? [[t("Address"), s.url || t("unknown")]] : [
        [t("Model"), s.model || t("unknown")], [t("Version"), s.version || t("unknown")],
        [t("Now"), s.state || t("unknown")], [t("Live speed"), rate(s.live_tokens_per_s), explain("live")],
        [t("Mean writing speed"), rate(s.mean_tokens_per_s), explain("turnSpeed")],
        [t("Prompt reading"), rate(s.totals?.prompt_tokens_per_s), explain("promptSpeed")],
        [t("Running · queued"), `${count(s.running)} · ${count(s.queued)}`, explain("running")],
        [t("Context"), ofTotal(s.context?.used, s.context?.max), explain("contextFill")],
        [t("Experts in VRAM"), share(s.hit_rate), explain("expertHit")],
        [t("Read over PCIe"), share(s.pcie_share), explain("pcie")],
        [t("Blocks from RAM · file"), `${count(s.ram_blobs)} · ${count(s.file_blobs)}`, explain("blobs")],
        [t("Read from the file"), known(s.file_mb) ? megabytes(s.file_mb) : t("unknown"), explain("blobs")],
        [t("Drafter"), s.drafter ? `${s.drafter} (${s.drafting || t("unknown")})` : t("none"), explain("drafted")],
        [t("Drafting acceptance"), s.drafts_offered ? `${share(s.acceptance)} (${count(s.drafts_accepted)} / ` +
          `${count(s.drafts_offered)})` : t("nothing drafted"), explain("acceptance")],
        [t("Prompt cache hits"), share(s.totals?.cache_hit_rate), explain("cacheHit")],
        [t("Requests"), count(s.totals?.requests), explain("requests")],
        [t("Conversations parked · restored"), `${count(s.conversation_cache?.parks)} · ` +
          `${count(s.conversation_cache?.restores)}`],
        [t("GPU"), [known(s.gpu_util) ? `${number(s.gpu_util, 0)}%` : "", known(s.gpu_temp_c)
          ? `${number(s.gpu_temp_c, 0)} °C` : "", known(s.gpu_power_w) ? `${number(s.gpu_power_w, 0)} W` : "",
        known(s.gpu_mem_used_bytes) ? `${bytes(s.gpu_mem_used_bytes)} / ${bytes(s.gpu_mem_total_bytes)}` : ""]
          .filter(Boolean).join(" · ") || t("unknown"), explain("gpuUtil")],
        [t("PCIe in · out"), known(s.pcie_rx_mb_s)
          ? `${number(s.pcie_rx_mb_s, 0)} · ${number(s.pcie_tx_mb_s, 0)} MB/s`
          : t("unknown")],
        [t("Memory"), known(s.ram_used_bytes) ? `${bytes(s.ram_used_bytes)} / ${bytes(s.ram_total_bytes)}`
          : t("unknown"), explain("ram")]];
    strata.update(!s ? "off" : !s.reachable ? "down" : s.state === "idle" ? "idle" : "on",
      strataItems);
    const reachable = Boolean(s?.reachable);
    strataContext.node.hidden = !reachable || !known(s?.context?.fill);
    if (reachable) strataContext.update(s.context?.fill, judge("kv", s.context?.fill).state);
    strataNote.hidden = !reachable || !s.drafting_note;
    strataNote.textContent = reachable ? s.drafting_note || "" : "";
    strataRows.node.hidden = !reachable;
    strataRows.update(reachable ? s.requests || [] : []);
  }
  return { node, update };
}

