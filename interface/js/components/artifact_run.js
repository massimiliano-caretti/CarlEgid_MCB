/**
 * "Run" for a code artifact (docs/ARTIFACTS.md §7 "Run"): Python (the local Pyodide) or JavaScript runs in the browser,
 * offline, and its output shows in a panel at the bottom of the viewer: stdout, stderr, the value of the last line,
 * matplotlib figures as pictures, the time it took.
 *
 * The code runs in a Web Worker of the runner page (engine/assistant/artifacts/run/assets/runner.js), framed here in
 * an OPAQUE sandbox (allow-scripts only) on the artifacts origin: no network but the Pyodide folder, nothing of the
 * interface or of any artifact within reach. Its messages are taken only from that frame's window with its nonce,
 * and checked (types, sizes, a picture is base64 PNG). Stop ends the worker at once (the frame goes too when the
 * runner does not answer); the limits come from the settings (interface.artifact_run_seconds / _memory_mb) and a
 * backstop here removes the frame a few seconds after the time limit.
 *
 *   runLanguage(path)        "python" | "javascript" | "" from the snippet's file name
 *   mountRunner({client, stage, state, source, render, chat})   the viewer's part (artifact_viewer.js hook lines):
 *     sets state.canRun once the source is known (the header shows Run), run() / stop() / destroy()
 *   outputText(entries)      the output as text (Copy, Insert into the chat)
 *
 * "Insert into the chat" puts the output, fenced, into the message box of the artifact's chat (or of the chat beside
 * it): nothing is sent on the user's behalf. Nothing runs without a click.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { copyToClipboard, el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { showToast } from "./toast.js";
import { artifactAddress } from "./artifacts_api.js";
import { toComposer } from "./artifact_chat_actions.js";

const LANGUAGES = { py: "python", js: "javascript", mjs: "javascript", cjs: "javascript" };
const READY_MS = 15000;
const BACKSTOP_MS = 5000;
const STOP_WAIT_MS = 1000;
const MAX_CHAT_CHARS = 4000;
const HEIGHT_KEY = "carlegid.artifactRunHeight";

/** @param {string} path */
export function runLanguage(path) {
  const extension = String(path || "").split(".").pop()?.toLowerCase() || "";
  return LANGUAGES[extension] || "";
}

/** The run's settings from the runtime config ({on, seconds, memory_mb, python}). */
function settings() {
  const found = appState.get("config")?.artifact_run;
  return { on: found?.on !== false, seconds: Number(found?.seconds) || 60, memoryMb: Number(found?.memory_mb) || 1024,
    python: found ? found.python !== false : true };
}

/** @param {{kind: string, text: string}[]} entries */
export function outputText(entries) {
  return entries.filter((entry) => entry.kind !== "image").map((entry) => entry.text).join("").trimEnd();
}

const seconds = (ms) => (Math.max(0, Number(ms) || 0) / 1000).toFixed(1);
/** A timeout that never keeps node (the interface's tests) alive by itself. */
const later = (fn, ms) => { const handle = setTimeout(fn, ms); /** @type {any} */ (handle)?.unref?.(); return handle; };

/**
 * @param {{client: any, stage: HTMLElement, state: any, source: () => Promise<any>, render: () => void,
 *          chat: () => any}} options
 */
export function mountRunner({ client, stage, state, source, render, chat }) {
  let panel = null, output = null, statusLine = null, frame = null, nonce = "", ready = null, busy = false;
  let started = 0, ticker = 0, backstop = 0, language = "", entries = [], figures = 0;
  const destroyFrame = () => { frame?.remove(); frame = null; ready = null; };

  const known = async () => {
    if (state.artifact?.kind !== "code" || !settings().on) return;
    try {
      const answer = await source();
      language = runLanguage(answer?.path || "");
    } catch (_) { language = ""; }
    state.canRun = Boolean(language);
    state.runLanguage = language;
    render();
  };

  let base = "";
  const setStatus = (text, tone = "") => {
    if (!statusLine) return;
    base = text;
    statusLine.textContent = busy ? `${text} ${seconds(Date.now() - started)} s` : text;
    statusLine.setAttribute("data-tone", tone);
  };
  const append = (kind, text) => {
    entries.push({ kind, text });
    const last = output.lastElementChild;
    if (last && last.getAttribute?.("data-kind") === kind && kind !== "result") last.append(text);
    else output.append(el(`pre.artifact-run-${kind}`, { text, "data-kind": kind }));
    output.scrollTop = output.scrollHeight;
  };
  const addFigure = (png) => {
    figures += 1;
    const src = `data:image/png;base64,${png}`;
    const name = t("Figure {number}", { number: figures });
    output.append(el("figure.artifact-run-figure", {}, [
      el("img", { src, alt: name, loading: "lazy" }),
      el("figcaption", {}, [el("span", { text: name }),
        el("a.artifact-run-save", { href: src, download: `figure-${figures}.png`, text: t("Download") })]),
    ]));
    entries.push({ kind: "image", text: "" });
    output.scrollTop = output.scrollHeight;
  };

  const finish = (text, tone) => {
    busy = false;
    clearInterval(ticker);
    clearTimeout(backstop);
    panel?.classList.remove("running");
    setStatus(text, tone);
    renderButtons();
  };

  const onMessage = (event) => {
    const data = event.data;
    if (!frame || event.source !== frame.contentWindow || !data || data.carlegidRun !== 1 || data.nonce !== nonce) return;
    const text = typeof data.text === "string" ? data.text : "";
    switch (data.type) {
      case "ready": ready?.resolve(true); break;
      case "status": if (busy) setStatus(text === "loading" ? t("Loading Python…") : text === "packages" ? t("Loading packages…") : t("Running…")); break;
      case "stdout": case "stderr": case "result": append(data.type, text); break;
      case "image": if (typeof data.png === "string" && /^[A-Za-z0-9+/=]+$/.test(data.png)) addFigure(data.png); break;
      case "error": append("stderr", `${text}\n`); finish(t("Error after {seconds} s", { seconds: seconds(Date.now() - started) }), "error"); break;
      case "done": finish(t("Finished in {seconds} s", { seconds: seconds(data.ms) }), "ok"); break;
      case "stopped": finish(t("Stopped"), "warn"); break;
      case "missing": finish(t("Python is not installed here yet"), "warn"); showMissing(); break;
      case "limit":
        finish(data.what === "memory" ? t("Stopped: over {mb} MB of memory", { mb: settings().memoryMb })
          : t("Stopped: over the time limit ({seconds} s)", { seconds: settings().seconds }), "error");
        break;
      default: break;
    }
  };
  window.addEventListener("message", onMessage);

  const showMissing = () => {
    output.append(el("div.artifact-run-missing", { role: "note" }, [
      icon(LUCIDE.triangleAlert),
      el("div", {}, [
        el("strong", { text: t("Python runs offline from a local copy of Pyodide, which is not on this computer yet.") }),
        el("p", { text: t("To add it, run this once in CarlEgid's folder (about 340 MB to download, 31 MB kept); JavaScript runs without it:") }),
        el("code", { text: "python scripts/install/fetch_pyodide.py" }),
      ]),
    ]));
  };

  const startFrame = () => {
    if (frame && ready) return ready.promise;
    destroyFrame();
    nonce = (crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`).replace(/[^A-Za-z0-9-]/g, "");
    let resolve = () => {};
    const promise = new Promise((done) => { resolve = done; });
    ready = { promise, resolve };
    frame = el("iframe.artifact-run-frame", { sandbox: "allow-scripts", referrerpolicy: "no-referrer", hidden: true,
      title: t("Code runner"), tabindex: "-1", "aria-hidden": "true",
      src: `${artifactAddress(client, "/a/_run/runner.html")}#n=${nonce}&p=${encodeURIComponent(location.origin)}` });
    panel.append(frame);
    later(() => resolve(false), READY_MS);
    return promise;
  };

  let runButton, stopButton, copyButton, chatButton;
  const renderButtons = () => {
    if (!panel) return;
    runButton.disabled = busy;
    stopButton.disabled = !busy;
    copyButton.disabled = chatButton.disabled = busy || !entries.length;
  };

  const insert = () => {
    const text = outputText(entries);
    const cut = text.length > MAX_CHAT_CHARS ? `…${text.slice(-MAX_CHAT_CHARS)}` : text;
    const note = figures ? `\n${t("({count} figures not included)", { count: figures })}` : "";
    const message = t("Output of running \"{title}\" ({language}):", { title: state.artifact?.title || "", language })
      + `\n\`\`\`\n${cut}\n\`\`\`${note}\n`;
    if (!chat?.()?.put?.(message)) toComposer(message);      // the artifact's own chat when open, else the chat beside
    showToast(t("The output is in the message box"));
  };

  const build = () => {
    const tool = (label, markup, onclick, extra = "") => el(`button.artifact-tool.compact${extra}`, { type: "button", title: label, "aria-label": label, onclick }, [icon(markup)]);
    runButton = el("button.button.small.primary.artifact-run-again", { type: "button", onclick: () => run() }, [icon(LUCIDE.play), el("span", { text: t("Run") })]);
    stopButton = el("button.button.small.artifact-run-stop", { type: "button", onclick: () => stop() }, [icon(LUCIDE.square), el("span", { text: t("Stop") })]);
    copyButton = tool(t("Copy the output"), LUCIDE.copy, async () => { await copyToClipboard(outputText(entries)); showToast(t("Copied")); });
    chatButton = tool(t("Insert into the chat"), LUCIDE.messageSquarePlus, insert);
    statusLine = el("span.artifact-run-status", { role: "status", "aria-live": "polite" });
    output = el("div.artifact-run-output", { role: "log", "aria-label": t("Output"), tabindex: "0" });
    const grip = el("div.artifact-run-grip", { role: "separator", "aria-orientation": "horizontal", "aria-label": t("Resize the output"), tabindex: "0" });
    panel = el("section.artifact-run", { role: "region", "aria-label": t("Run output") }, [
      grip,
      el("div.artifact-run-bar", {}, [
        el("span.artifact-run-title", {}, [icon(LUCIDE.codeXml), el("span", { text: t("Output") }),
          el("span.artifact-run-language", { text: language === "python" ? "Python" : "JavaScript" })]),
        statusLine, el("span.artifact-toolbar-spacer"), runButton, stopButton, copyButton, chatButton,
        tool(t("Clear"), LUCIDE.trash2, () => { entries = []; figures = 0; output.replaceChildren(); renderButtons(); }),
        tool(t("Close the output"), LUCIDE.x, () => close()),
      ]),
      el("div.artifact-run-progress", { "aria-hidden": "true" }),
      output,
    ]);
    try { const height = Number(localStorage.getItem(HEIGHT_KEY)); if (height >= 120) panel.style.height = `${height}px`; } catch (_) { /* private window */ }
    grip.addEventListener("pointerdown", (event) => {
      const top = stage.getBoundingClientRect().bottom;
      grip.setPointerCapture?.(event.pointerId);
      const move = (e) => { panel.style.height = `${Math.max(120, Math.min(top - e.clientY, stage.clientHeight - 60))}px`; };
      const up = () => { grip.removeEventListener("pointermove", move); try { localStorage.setItem(HEIGHT_KEY, String(panel.offsetHeight)); } catch (_) { /* ignore */ } };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up, { once: true });
    });
    grip.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
      event.preventDefault();
      panel.style.height = `${Math.max(120, panel.offsetHeight + (event.key === "ArrowUp" ? 24 : -24))}px`;
    });
    panel.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.stopPropagation(); close(); }
      else if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !busy) { event.preventDefault(); run(); }
    });
    stage.append(panel);
  };

  const close = () => { if (busy) stop(); destroyFrame(); panel?.remove(); panel = null; state.runOpen = false; render(); };

  async function run() {
    if (busy || !language) return;
    if (!panel) build();
    state.runOpen = true;
    entries = [];
    figures = 0;
    output.replaceChildren();
    busy = true;
    started = Date.now();
    panel.classList.add("running");
    renderButtons();
    const limits = settings();
    if (language === "python" && !limits.python) { finish(t("Python is not installed here yet"), "warn"); showMissing(); return; }
    setStatus(t("Starting…"));
    ticker = setInterval(() => { if (busy && statusLine) statusLine.textContent = `${base} ${seconds(Date.now() - started)} s`; }, 200);
    ticker?.unref?.();                                      // node runs the tests: a timer never keeps it alive
    let code = "";
    try { code = String((await source())?.content ?? ""); } catch (error) { finish(String(error?.message || error), "error"); return; }
    if (!(await startFrame())) { destroyFrame(); finish(t("The runner did not start"), "error"); return; }
    backstop = later(() => { if (busy) { destroyFrame(); finish(t("Stopped: over the time limit ({seconds} s)", { seconds: limits.seconds }), "error"); } },
      limits.seconds * 1000 + BACKSTOP_MS);
    frame?.contentWindow?.postMessage({ carlegidRun: 1, nonce, type: "run", language, code, seconds: limits.seconds, memoryMb: limits.memoryMb }, "*");
    output.focus({ preventScroll: true });
  }

  function stop() {
    if (!busy || !frame) return;
    frame.contentWindow?.postMessage({ carlegidRun: 1, nonce, type: "stop" }, "*");   // an opaque frame: origin "null"
    later(() => { if (busy) { destroyFrame(); finish(t("Stopped"), "warn"); } }, STOP_WAIT_MS);
  }

  known();
  return {
    run, stop,
    refresh: known,
    destroy: () => { window.removeEventListener("message", onMessage); clearInterval(ticker); clearTimeout(backstop); destroyFrame(); panel?.remove(); },
  };
}
