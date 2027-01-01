// @ts-check
/**
 * The `kernel` calls of a CodiCEBook's page (carlegid.kernel, engine/assistant/artifacts/runtime/bridge.py), answered
 * for artifact_bridge.js through the engine's routes (engine/api/routes/files/artifact_kernel.py), where every call is
 * checked again: the switch interface.notebook_kernel, the notebook kind, the OWNER only, the notebook's own "Run
 * cells" switch. The cells run on this machine; nothing here ever runs one by itself.
 *
 *   kernel.state      may this viewer run it, why not, the kernel; a kernel still alive is followed again (a resync
 *                     brings what ran while the page was closed)
 *   kernel.switch     {on, language}: the owner's "Run cells" switch of this notebook (runtime/kernel_switch.py, off by
 *                     default): on IS his consent for it, given by his click in the page's header (the browser's user
 *                     activation says a person clicked; without it, HIS dialog here first); off is never asked, shuts
 *                     down the machine kernel (the engine) and ends this page's browser kernel (here)
 *   kernel.open       the kernel, only with the switch on (no dialog: off is refused with the reason); then its
 *                     events followed
 *   kernel.exec       one cell queued; a cell the destructive-action guard flags is run only after the owner confirms
 *                     it in the interface's dialog (the page cannot send `confirmed`)
 *   kernel.interrupt | close | ack | graph       as the routes
 *   kernel.save       the whole text of a cut output, saved as a file by the interface (the frame cannot save files)
 *   kernel.complete   the running kernel's completion at the cursor (the owner's editor; never starts a kernel)
 *   kernel.runs       {run?}: the notebook's run records (one whole with `run`); kernel.redo {run}: what "redo this"
 *                     would run, the environment then and now, the inputs hashed again. Both only read: the redo
 *                     itself is the page's kernel.exec calls, after the owner's click
 *   kernel.network    {open, language}: opening asks the OWNER in the interface's dialog (the page cannot decide it); closing
 *                     needs no question (revoking is always allowed) and shuts down a kernel that has the network
 *   kernel.folder     {choose}: the OWNER types the folder in the interface's dialog (the page never names a path);
 *                     {choose: false} removes it
 *   kernel.environment  {build}: the notebook's own environment (interface.notebook_environments); building asks the
 *                     OWNER in the interface's dialog, with the engine's list of the saved notebook's packages (never
 *                     the page's words), unless he approved that exact list already; the engine records his approval
 *   kernel.comm       {comm_id, data}: the page's message to a widget the running kernel opened (interface.notebook_widgets;
 *                     the engine checks the comm, the method and the size); never opens a comm, never starts a kernel
 *   kernel.browser    {op, ...}: the browser kernel (artifact_browser_kernel.js): the cells run in THIS browser, in the
 *                     Run panel's sandboxed Pyodide worker, never on the machine; any viewer, still only on a click
 *   assist.complete   {prefix, suffix, language}: the completion MODEL's suggestion (POST /api/editor/complete, the
 *                     same engine route as the VS Code extension's), only for the owner while the engine's last
 *                     kernel.state said `assistant` (interface.notebook_assistant): invented text, never the kernel's
 * The events: a long poll (GET .../kernel/events?after=&wait=) while the page is open, each event sent to the page as
 * {event: "kernel", payload} (bridge.command); it stops when the page goes (the bridge's nonce changes) or the kernel
 * closes. The kernel itself does not depend on the page: a closed page leaves it running (notebook_kernel.py).
 */

import { t } from "../i18n/index.js";

export const POLL_WAIT_S = 15;
const MAX_FAILURES = 6;
/** @type {WeakMap<object, {seq: number, running: boolean, nonce: string, reopened: boolean}>} */
const followed = new WeakMap();
/** @type {WeakMap<object, boolean>} the engine's `assistant` for the page of this bridge (its last kernel.state) */
const assisted = new WeakMap();
/** @type {WeakSet<object>} the bridges whose page started the browser kernel (its module is loaded only then) */
const browsed = new WeakSet();
const SWITCHED_OFF = "Running cells is switched off for this CodiCEBook: its owner turns it on with the Run cells switch in its header";
export const MAX_SUGGEST_CHARS = 8000;

/** @param {any} value */
function text(value) {
  return value === undefined || value === null ? "" : String(value);
}

/** @param {number} status @param {string} message */
function refusal(status, message) {
  const error = /** @type {Error & {status?: number}} */ (new Error(message));
  error.status = status;
  return error;
}

/** @param {any} bridge */
function root(bridge) {
  return `/api/artifacts/${encodeURIComponent(bridge.artifactId)}/runtime`;
}

/**
 * One kernel call of the page.
 * @param {any} bridge the ArtifactBridge
 * @param {any} info its RuntimeInfo
 * @param {string} method
 * @param {Record<string, any>} params
 */
export async function kernelCall(bridge, info, method, params) {
  const base = root(bridge);
  switch (method) {
    case "kernel.state": {
      const state = await bridge.call(`${base}/kernel`);
      assisted.set(bridge, !!state.assistant && !!info.viewer.is_owner);
      if (state.kernel && state.kernel.alive) follow(bridge, -1);           // -1: a resync with every run kept
      return state;
    }
    case "kernel.open": return open(bridge, info, params);
    case "kernel.exec": return run(bridge, params);
    case "kernel.interrupt": return bridge.call(`${base}/kernel/interrupt`, { method: "POST" });
    case "kernel.close": return bridge.call(`${base}/kernel/close`, { method: "POST", body: { holder: text(params.holder) } });
    case "kernel.ack":
      return bridge.call(`${base}/kernel/ack`, { method: "POST", body: { runs: (Array.isArray(params.runs) ? params.runs : []).map(text) } });
    case "kernel.graph":
      return bridge.call(`${base}/kernel/graph`, { method: "POST", body: { cells: Array.isArray(params.cells) ? params.cells : [] } });
    case "kernel.complete":
      return bridge.call(`${base}/kernel/complete`, { method: "POST",
        body: { code: text(params.code).slice(0, 200000), pos: Math.max(0, Math.floor(Number(params.pos) || 0)) } });
    case "kernel.network": return network(bridge, info, !!params.open, text(params.language));
    case "kernel.runs": {
      const run = text(params.run).slice(0, 80);
      return bridge.call(`${base}/kernel/runs${run ? `?run=${encodeURIComponent(run)}` : ""}`);
    }
    case "kernel.redo": return bridge.call(`${base}/kernel/redo`, { method: "POST", body: { run: text(params.run).slice(0, 80) } });
    case "kernel.comm":
      return bridge.call(`${base}/kernel/comm`, { method: "POST",
        body: { comm_id: text(params.comm_id).slice(0, 200), data: params.data && typeof params.data === "object" ? params.data : {} } });
    case "kernel.browser": browsed.add(bridge); return (await import("./artifact_browser_kernel.js")).browserCall(bridge, info, params);
    case "kernel.switch": return switchKernel(bridge, info, !!params.on, text(params.language));
    case "assist.complete": return suggest(bridge, info, params);
    case "kernel.folder": return folder(bridge, info, !!params.choose);
    case "kernel.environment": return environment(bridge, info, !!params.build);
    case "kernel.save": {
      const found = await bridge.call(`${base}/kernel/output?file=${encodeURIComponent(text(params.file))}`);
      const name = text(params.name).replace(/[\\/:*?"<>|]+/g, "-").slice(0, 120) || found.name;
      bridge.save(new Blob([found.text], { type: "text/plain" }), name);
      return { name, size: found.size };
    }
    default: throw refusal(400, t("Unknown call"));
  }
}

/** @param {any} bridge @param {any} info @param {Record<string, any>} params */
async function open(bridge, info, params) {
  const base = root(bridge);
  if (!info.viewer.is_owner) throw refusal(403, t("Only the owner runs this CodiCEBook, on the owner's own machine"));
  const state = await bridge.call(`${base}/kernel`);
  if (state.reason) throw refusal(403, state.reason);              // off, not a notebook, not the owner
  if (!state.switch || !state.switch.on) throw refusal(403, t(SWITCHED_OFF));    // never a dialog: the switch is his
  const kernel = await bridge.call(`${base}/kernel/open`, { method: "POST",
    body: { code: text(params.code).slice(0, 1000000), language: text(params.language) || "python" } });
  follow(bridge, Number.isInteger(kernel.seq) ? kernel.seq : -1, true);
  return kernel;
}

/** A person's click reached the interface just now (the page's header switch): the browser's user activation. */
function activated() {
  const activation = /** @type {any} */ (globalThis.navigator)?.userActivation;
  return !!(activation && activation.isActive);
}

/**
 * The owner's "Run cells" switch of this notebook. On: his click in the header is his consent; a call with no click
 * behind it (a script) gets HIS dialog first. Off: never asked; the engine shuts down the machine kernel, and this
 * page's browser kernel ends here (its variables are lost: the page says so).
 * @param {any} bridge @param {any} info @param {boolean} on @param {string} [language] the notebook's: python, julia, r
 */
async function switchKernel(bridge, info, on, language = "python") {
  if (!info.viewer.is_owner) throw refusal(403, t("Only the owner runs this CodiCEBook, on the owner's own machine"));
  const clicked = activated();
  if (on && !clicked && !(await (bridge.confirmKernel || askOwnerKernel)(bridge.title, language || "python"))) {
    throw refusal(403, t(SWITCHED_OFF));
  }
  if (!on && browsed.has(bridge)) {
    (await import("./artifact_browser_kernel.js")).endBrowserKernel(bridge, t("Running cells was switched off: the kernel was shut down and its variables are lost"));
  }
  const answer = await bridge.call(`${root(bridge)}/permissions/kernel`, { method: "PUT", body: { allowed: on } });
  return { ...answer, on: answer.state === "allowed" };
}

/**
 * The completion model's suggestion at the cursor: the owner's, the assistant on; the engine picks the model and
 * pauses it when it would evict the main model or the GPU is busy (its `reason` then, an empty completion).
 * @param {any} bridge @param {any} info @param {Record<string, any>} params
 */
async function suggest(bridge, info, params) {
  if (!info.viewer.is_owner || !assisted.get(bridge)) {
    throw refusal(403, t("The CodiCEBook assistant is off (Settings: interface.notebook_assistant)"));
  }
  const body = { prefix: text(params.prefix).slice(-MAX_SUGGEST_CHARS), suffix: text(params.suffix).slice(0, MAX_SUGGEST_CHARS),
                 language: text(params.language).slice(0, 32) || "python", path: "", related: [] };
  const answer = await bridge.call("/api/editor/complete", { method: "POST", body });
  return { completion: text(answer && answer.completion), model: text(answer && answer.model),
           reason: text(answer && answer.reason), from: "model" };
}

/**
 * The owner opens (after his dialog) or closes the notebook's network.
 * @param {any} bridge @param {any} info @param {boolean} open @param {string} [language] the notebook's: python, julia, r
 */
async function network(bridge, info, open, language = "python") {
  if (!info.viewer.is_owner) throw refusal(403, t("Only the owner runs this CodiCEBook, on the owner's own machine"));
  if (open && !(await (bridge.confirmNetwork || askOwnerNetwork)(bridge.title, language || "python"))) {
    throw refusal(403, t("The network stays closed"));
  }
  return bridge.call(`${root(bridge)}/permissions/kernel-network`, { method: "PUT", body: { allowed: open } });
}

/** The owner types the folder the notebook reads, or removes it. @param {any} bridge @param {any} info @param {boolean} choose */
async function folder(bridge, info, choose) {
  if (!info.viewer.is_owner) throw refusal(403, t("Only the owner runs this CodiCEBook, on the owner's own machine"));
  let path = "";
  if (choose) {
    path = await (bridge.askFolder || askOwnerFolder)(bridge.title);
    if (!path) throw refusal(400, t("No folder chosen"));
  }
  return bridge.call(`${root(bridge)}/kernel/folder`, { method: "PUT", body: { path } });
}

/**
 * The notebook's own environment: its state, or the owner's approval (his dialog, the engine's list) and the build.
 * @param {any} bridge @param {any} info @param {boolean} build
 */
async function environment(bridge, info, build) {
  const base = root(bridge);
  const state = await bridge.call(`${base}/kernel/environment`);
  if (!build) return state;
  if (!info.viewer.is_owner) throw refusal(403, t("Only the owner runs this CodiCEBook, on the owner's own machine"));
  if (!state.enabled || state.building) return state;
  if (!state.approved && !(await (bridge.confirmEnvironment || askOwnerEnvironment)(bridge.title, state))) {
    throw refusal(403, t("Nothing was installed"));
  }
  return bridge.call(`${base}/kernel/environment/build`, { method: "POST" });
}

/** @param {any} bridge @param {Record<string, any>} params */
async function run(bridge, params) {
  const base = root(bridge);
  const body = { cell_id: text(params.cell_id).slice(0, 80), code: text(params.code) };      // never `confirmed`
  const answer = await bridge.call(`${base}/kernel/exec`, { method: "POST", body });
  if (!answer.needs_confirmation) return answer;
  if (!(await (bridge.confirmCell || confirmCell)(bridge.title, answer.confirm || {}))) {
    throw refusal(403, t("Not run: you did not confirm it"));
  }
  return bridge.call(`${base}/kernel/exec`, { method: "POST", body: { ...body, confirmed: true } });
}

/**
 * Follows the kernel's events and sends each one to the page, while the page is the same (the bridge's nonce).
 * @param {any} bridge
 * @param {number} after the last event the page has (-1: none, a resync first)
 * @param {boolean} [opened] a kernel was just opened: a loop still following the one before it (a restart) goes on
 *                           with the new one instead of stopping at the old one's end
 */
export function follow(bridge, after, opened = false) {
  const known = followed.get(bridge);
  if (known && known.running && known.nonce === bridge.nonce) {
    if (opened) known.reopened = true;
    return;
  }
  const state = { seq: after, running: true, nonce: bridge.nonce, reopened: false };
  followed.set(bridge, state);
  const send = (/** @type {object} */ payload) => bridge.command("kernel", { payload });
  (async () => {
    let failures = 0;
    while (state.running && bridge.nonce && bridge.nonce === state.nonce) {
      try {
        const answer = await bridge.call(`${root(bridge)}/kernel/events?after=${state.seq}&wait=${POLL_WAIT_S}`);
        failures = 0;
        if (bridge.nonce !== state.nonce) break;
        if (answer.resync) send({ kind: "resync", runs: answer.runs || [], kernel: answer.kernel || null, widgets: answer.widgets || null });
        for (const event of answer.events || []) send(event);
        state.seq = Number(answer.seq) || 0;
        if (answer.closed && state.reopened) {
          state.reopened = false;
          state.seq = -1;                                     // the new kernel, from a resync
        } else if (answer.closed) {
          if (!(answer.events || []).some((/** @type {any} */ event) => event.kind === "closed")) send({ kind: "closed", reason: text(answer.reason) });
          state.running = false;
        }
      } catch (error) {
        failures += 1;
        if (failures >= MAX_FAILURES) {
          state.running = false;
          send({ kind: "lost", reason: text(/** @type {Error} */ (error).message) });
          break;
        }
        await new Promise((resolve) => setTimeout(resolve, 500 * failures));
      }
    }
  })();
}

/** The names of a notebook's languages, as the dialogs say them (proper names: never translated). */
const LANGUAGE_NAMES = { python: "Python", julia: "Julia", r: "R" };

/**
 * The owner's decision for this notebook, at its first run (the dialog is loaded only then). A Julia or R notebook
 * says that it runs on this machine only: there is no browser kernel for it.
 * @param {string} title @param {string} [language] python, julia, r
 */
async function askOwnerKernel(title, language = "python") {
  const { confirmDialog } = await import("./dialog.js");
  const name = title || t("CodiCEBook");
  const said = language === "julia" || language === "r"
    ? t("\"{title}\" will run its {language} cells on this computer, only when you click Run, in a sandbox: no network, no secrets, its own folder only. A {language} notebook runs only on this machine, never in the browser, so it always needs your permission here. Run only code you trust. What it computes is not a measurement. You can change this later.", { title: name, language: LANGUAGE_NAMES[language] })
    : t("\"{title}\" will run its Python cells on this computer, only when you click Run, in a sandbox: no network, no secrets, its own folder only. Run only code you trust. What it computes is not a measurement. You can change this later.", { title: name });
  return confirmDialog(t("Let this CodiCEBook run code on this machine?"), said, t("Allow"));
}

/**
 * The owner's decision to open this notebook's network (the dialog is loaded only then).
 * @param {string} title @param {string} [language] python, julia, r
 */
async function askOwnerNetwork(title, language = "python") {
  const { confirmDialog } = await import("./dialog.js");
  if (language === "julia" || language === "r") {
    return confirmDialog(t("Open the network to this CodiCEBook?"),
      t("The {language} cells of \"{title}\" will reach the Internet and your local network from this computer, until you close it again. Code with network can send your data and files out and download other code: open it only for code you trust. Nothing else changes: still no secrets, still writing only in its own folder. The kernel running now keeps no network until it restarts.", { title: title || t("CodiCEBook"), language: LANGUAGE_NAMES[language] }),
      t("Open the network"), true);
  }
  return confirmDialog(t("Open the network to this CodiCEBook?"),
    t("The Python cells of \"{title}\" will reach the Internet and your local network from this computer, until you close it again. Code with network can send your data and files out and download other code: open it only for code you trust. Nothing else changes: still no secrets, still writing only in its own folder. The kernel running now keeps no network until it restarts.", { title: title || t("CodiCEBook") }),
    t("Open the network"), true);
}

/**
 * The owner's one approval of the packages a notebook declares (the dialog is loaded only then).
 * @param {string} title @param {{declared?: string[], missing?: string[]}} state
 */
async function askOwnerEnvironment(title, state) {
  const { confirmDialog } = await import("./dialog.js");
  const declared = (state.declared || []).join(", "), missing = (state.missing || []).join(", ");
  const lines = [t("\"{title}\" declares these packages: {packages}.", { title: title || t("CodiCEBook"), packages: declared }),
    missing ? t("Not in CarlEgid's environment, so downloaded from the package registries: {packages}.", { packages: missing })
      : t("CarlEgid's environment already has all of them: nothing should be downloaded."),
    t("CarlEgid builds a separate environment for this notebook once, in a sandbox that reaches only the package registries while it builds; then the network closes again. CarlEgid's own environment is never changed. Packages are code written by others and run with this notebook's cells: approve only what you trust. Your approval is recorded: who, when, which packages.")];
  return confirmDialog(t("Build this CodiCEBook's own environment?"), lines.join(" "), t("Approve and build"), true);
}

/** The folder the owner opens read-only to this notebook, typed by him. @param {string} title */
async function askOwnerFolder(title) {
  const { askText } = await import("./dialog.js");
  return askText(t("A folder this CodiCEBook may read"),
    t("Type the whole path of a data or project folder. The cells of \"{title}\" will READ everything in it and never change, add or delete anything there. Hidden files and folders inside it, and names that look like secrets, cannot be read. Hidden or secret folders, your home itself and CarlEgid's data folder are refused. Reading data is not checking it: what a cell computes from it is not a measurement.", { title: title || t("CodiCEBook") }),
    { label: t("Open read-only") });
}

/**
 * The destructive-action guard's question on a cell (its findings, in the engine's words).
 * @param {string} title
 * @param {{warning?: string, items?: Array<{title?: string, command?: string}>}} found
 */
async function confirmCell(title, found) {
  const { confirmDialog } = await import("./dialog.js");
  const items = (found.items || []).slice(0, 6).map((item) => `• ${text(item.title || item.command)}`).join("\n");
  return confirmDialog(t("Run this cell?"), `${text(found.warning)}\n${items}`.trim(), t("Run"), true);
}
