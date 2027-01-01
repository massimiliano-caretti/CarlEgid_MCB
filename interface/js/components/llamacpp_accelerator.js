// @ts-check
/**
 * Settings > Models > llama.cpp: the verdict first (is there a llama.cpp build for this computer's card?), then every
 * GPU card with its memory (dedicated, or a share of the RAM on unified memory: Apple, AMD Strix Halo, DGX Spark) and
 * the split over several cards, then the builds found and the one in use, with a missing build named by its official
 * release asset (GET /api/llamacpp "hardware", engine/llm/backends/llamacpp/hardware.py, gpu_cards.py, gpu_split.py).
 * Loaded with the llama.cpp section, its texts from the llamacpp page catalog (interface/i18n/pages/llamacpp).
 *
 * The official build (OWN-2, STR-1): "Check for an update" shows the latest official build for this computer with its
 * files, size and licence. A computer with no usable build gets "Get the official build" instead, here and in the
 * first-run model guide (renderFirstBuild): one click asks GitHub for it (never before the click), shows its size and
 * licence and asks to confirm that size. It is downloaded only after that confirmation (POST /api/llamacpp/update); a
 * build already there is never replaced.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { checkRow, loadCheckStyle, shareBar, verdictLine } from "./check_states.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const BACKEND_NAMES = { cuda: "CUDA", rocm: "ROCm (HIP)", vulkan: "Vulkan", sycl: "SYCL (oneAPI)", metal: "Metal",
  openvino: "OpenVINO", cpu: "CPU" };

/** @param {string} backend */
const backendName = (backend) => BACKEND_NAMES[backend] || backend || "?";

/** @param {number} bytes */
const megabytes = (bytes) => `${Math.round(bytes / 1048576)} MB`;

/** @param {number} mb */
const gigabytes = (mb) => `${(mb / 1024).toFixed(mb >= 10240 ? 0 : 1)} GB`;

/** The card the build is for, in words. @param {Record<string, any>} hardware */
function cardName(hardware) {
  const first = (hardware.accelerators || [])[0];
  if (!first) return t("this computer's processor");
  return `${first.name}${first.count > 1 ? ` x${first.count}` : ""}`;
}

/**
 * The official build for this computer: its release, files, size and licence, then one confirmation naming that size.
 * @param {any} client @param {HTMLElement} box @param {{ missing?: boolean, confirmNow?: boolean }} [options]
 */
async function showOffer(client, box, { missing = false, confirmNow = false } = {}) {
  box.replaceChildren(el("p.muted", { role: "status", text: t("Looking at the official releases…") }));
  try {
    const offer = await client.request("/api/llamacpp/update");
    const files = offer.assets.map((/** @type {any} */ a) => a.name).join(", ");
    const backend = `${backendName(offer.backend)}${offer.cuda ? ` ${offer.cuda}` : ""}`;
    const text = missing || offer.newer
      ? t("Official build {tag} for {backend}: {size}, licence {licence}, from github.com/ggml-org/llama.cpp.",
        { tag: offer.tag, backend, size: megabytes(offer.bytes), licence: offer.licence })
      : t("You have the latest build ({tag}).", { tag: offer.tag });
    const run = async () => {
      if (!(await confirmDialog(t("Install llama.cpp {tag}?", { tag: offer.tag }),
        t("{files}: {size} from github.com/ggml-org/llama.cpp, checked against the SHA-256 the release lists, unpacked into {target}.",
          { files, size: megabytes(offer.bytes), target: offer.target }), t("Download and install")))) return;
      install.setAttribute("disabled", "");
      install.setAttribute("aria-busy", "true");
      try {
        await client.request("/api/llamacpp/update", { method: "POST", body: { bytes: offer.bytes } });
        const done = t("llama.cpp {tag} installed: it is used from the next start of the server", { tag: offer.tag });
        showToast(done);
        box.replaceChildren(verdictLine("ok", t("Ready"), done));
      } catch (error) {
        showToast(error.message, { error: true });
        install.removeAttribute("disabled");
        install.removeAttribute("aria-busy");
      }
    };
    const install = el("button.button.small", { type: "button", text: t("Download and install"), onclick: run });
    box.replaceChildren(el("p.muted", { text }),
      missing || offer.newer ? el("div.check-actions", {}, [install,
        el("span.muted", { text: t("Nothing is downloaded until you confirm.") })]) : "");
    if (confirmNow && (missing || offer.newer)) await run();
  } catch (error) {
    box.replaceChildren(el("p.error-box", { role: "alert", text: error.message }));
  }
}

/** The verdict on the build: ready, could be better, or missing. @param {Record<string, any>} hardware */
function buildVerdict(hardware) {
  const card = cardName(hardware);
  if (hardware.needs_build) {
    return verdictLine("bad", t("Missing"), t("There is no llama.cpp build for {card} yet.", { card }));
  }
  if (hardware.binary && hardware.wanted && hardware.backend && hardware.backend !== hardware.wanted) {
    return verdictLine("watch", t("Can be faster"),
      t("llama.cpp runs here with {backend}; {best} would be faster on {card}.",
        { backend: backendName(hardware.backend), best: backendName(hardware.wanted), card }));
  }
  if (!hardware.binary) {
    return verdictLine("watch", t("Check"), t("llamacpp.binary names no llama-server that runs here."));
  }
  return verdictLine("ok", t("Ready"), t("llama.cpp is ready for {card} ({backend}).",
    { card, backend: backendName(hardware.backend || hardware.wanted || "cpu") }));
}

/** Every GPU card with its memory, and the split over several. @param {Record<string, any>} hardware */
function cardsView(hardware) {
  const cards = hardware.cards || [];
  if (!cards.length) return "";
  const used = (hardware.accelerators || [])[0]?.vendor;      // the card llama.cpp runs on: its plan depends on it
  const rows = cards.map((/** @type {any} */ card) => {
    const kind = card.unified
      ? t("Shared memory: a share of the RAM ({source}).", { source: card.source || "?" })
      : t("Dedicated memory ({source}).", { source: card.source || "?" });
    const row = checkRow({
      state: card.known ? "ok" : "watch", word: card.known ? t("Read") : t("Unknown"),
      title: `${card.name}${card.arch ? ` · ${card.arch}` : ""}`,
      figure: card.known
        ? t("{free} free of {total}", { free: gigabytes(card.free_mb), total: gigabytes(card.total_mb) }) : "",
      detail: card.known ? kind : card.vendor === used
        ? t("Its memory cannot be read here: llama.cpp plans with llamacpp.n_cpu_moe.")
        : t("Its memory cannot be read here."),
    });
    if (card.known && card.total_mb) {
      row.append(shareBar(card.used_mb / card.total_mb, t("{name}: memory in use", { name: card.name })));
    }
    return row;
  });
  const split = hardware.split;
  const shares = split ? split.cards.map((/** @type {any} */ c) => `${c.name} ${Math.round(c.share * 100)}%`) : [];
  return el("div", {}, [
    el("h5", { text: t("Graphics cards") }),
    el("ul.check-list", { "aria-label": t("Graphics cards") }, rows),
    split ? el("p.muted", {
      text: t("llama.cpp spreads the layers over {count} cards by their free memory: {shares}; main card: {main}.",
        { count: split.cards.length, main: split.cards[split.main]?.name || split.main, shares: shares.join(", ") }),
    }) : "",
  ]);
}

/**
 * The missing build's one button: GitHub is asked only now, then the size is confirmed.
 * @param {any} client @param {HTMLElement} box
 */
function getButton(client, box) {
  const button = el("button.button.small.primary", { type: "button", text: t("Get the official build"),
    onclick: async () => {
      actions.hidden = true;                      // the offer below has its own button from here on
      await showOffer(client, box, { missing: true, confirmNow: true });
      actions.hidden = !box.querySelector(".error-box");   // GitHub not reachable: the button comes back for a retry
    } });
  const actions = el("div.check-actions", {},
    [button, el("span.muted", { text: t("Nothing is downloaded until you confirm.") })]);
  return actions;
}

/**
 * @param {HTMLElement} target
 * @param {Record<string, any> | null | undefined} hardware
 * @param {any} [client]
 */
export async function renderLlamaCppAccelerator(target, hardware, client) {
  if (!hardware) return;
  await Promise.all([loadPageCatalog("llamacpp"), loadCheckStyle()]);
  const accelerators = hardware.accelerators || [];
  const lines = [buildVerdict(hardware), cardsView(hardware)];
  lines.push(el("p.muted", {
    text: accelerators.length
      ? t("Accelerator: {list}", { list: accelerators.map((a) => `${a.name}${a.count > 1 ? ` x${a.count}` : ""} (${a.backends.map(backendName).join(" > ")})`).join(", ") })
      : t("Accelerator: none found, llama.cpp runs on the CPU."),
  }));
  if (hardware.binary) {
    lines.push(el("p.muted", {
      text: hardware.backend
        ? t("Build in use: {backend}, {path}", { backend: backendName(hardware.backend), path: hardware.binary })
        : t("Build in use: backend not recognised (a static build), {path}", { path: hardware.binary }),
    }));
  }
  if (hardware.preference && hardware.preference !== "auto") {
    lines.push(el("p.muted", { text: t("Chosen by llamacpp.accelerator: {backend}", { backend: backendName(hardware.preference) }) }));
  }
  const missing = hardware.missing;
  if (missing && !hardware.needs_build) {
    lines.push(el("p.muted", {}, [
      t("No llama.cpp build for {backend} was found on this computer. Download it yourself from the official releases, unpack it and add its folder to llamacpp.build_dirs: ", { backend: backendName(missing.backend) }),
      el("a", { href: missing.releases_url, target: "_blank", rel: "noopener", text: t("llama.cpp releases") }),
      missing.asset ? ` (${missing.asset})` : "",
      missing.package ? `, ${t("or: {command}", { command: missing.package })}` : "",
      missing.prebuilt ? "" : el("span", {}, [" · ", el("a", { href: missing.build_docs_url, target: "_blank", rel: "noopener", text: t("build it from source") })]),
    ]));
  }
  const others = (hardware.builds || []).filter((/** @type {any} */ b) => b.path !== hardware.binary);
  if (others.length) {
    lines.push(el("details", {}, [
      el("summary", { text: t("Other builds found ({count})", { count: others.length }) }),
      ...others.map((/** @type {any} */ b) => el("p.muted", { text: `${(b.backends || []).map(backendName).join(", ") || "?"} · ${b.path}` })),
    ]));
  }
  if (client) {
    const updateBox = el("div.llamacpp-update");
    const check = () => el("button.button.small", { type: "button", text: t("Check for an update"),
      onclick: () => showOffer(client, updateBox) });
    lines.push(hardware.needs_build ? getButton(client, updateBox) : check(), updateBox);
  }
  target.append(el("div.llamacpp-accelerator", {}, lines));
}

/**
 * The first-run guide's part (STR-1): on a computer with no usable llama.cpp build, the verdict and one button that
 * finds the official build for its card and confirms its size; nothing at all when a build is ready or llamacpp.binary
 * is set.
 * @param {any} client @param {HTMLElement} target
 */
export async function renderFirstBuild(client, target) {
  let hardware;
  try { hardware = await client.request("/api/llamacpp/hardware"); } catch (_) { return; }   // no llama.cpp backend
  if (!hardware?.needs_build) return;
  await Promise.all([loadPageCatalog("llamacpp"), loadCheckStyle()]);
  const box = el("div.llamacpp-update");
  const title = t("The llama.cpp engine for this computer");
  target.append(el("section.llamacpp-first-build", { "aria-label": title }, [
    el("h3", { text: title }),
    buildVerdict(hardware),
    el("p.muted", { text: t(
      "llama.cpp runs the large Mixture-of-Experts models faster than Ollama on this card. Its official build is downloaded only if you confirm.") }),
    getButton(client, box),
    box,
  ]));
}
