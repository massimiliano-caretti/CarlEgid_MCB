// @ts-check
/**
 * Settings > Models > llama.cpp: the accelerator of this computer, the llama.cpp builds found on it and the one in
 * use, with a missing build named by its official release asset (GET /api/llamacpp "hardware",
 * engine/llm/backends/llamacpp/hardware.py). Loaded with the llama.cpp section, its texts from the llamacpp page
 * catalog (interface/i18n/pages/llamacpp). "Check for an update" (OWN-2) shows the latest official build for this
 * computer with its files, size and licence; it is downloaded only after the owner's confirmation of that size.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const BACKEND_NAMES = { cuda: "CUDA", rocm: "ROCm (HIP)", vulkan: "Vulkan", sycl: "SYCL (oneAPI)", metal: "Metal",
  openvino: "OpenVINO", cpu: "CPU" };

/** @param {string} backend */
const backendName = (backend) => BACKEND_NAMES[backend] || backend || "?";

/** @param {number} bytes */
const megabytes = (bytes) => `${Math.round(bytes / 1048576)} MB`;

/**
 * "Check for an update": the offer, then one confirmation naming the release, its files and their size.
 * @param {any} client
 * @param {HTMLElement} box
 */
async function checkUpdate(client, box) {
  box.replaceChildren(el("p.muted", { text: t("Looking at the official releases…") }));
  try {
    const offer = await client.request("/api/llamacpp/update");
    const files = offer.assets.map((/** @type {any} */ a) => a.name).join(", ");
    const text = offer.newer
      ? t("{tag} is available: {files} ({size}, licence {licence}).", { tag: offer.tag, files, size: megabytes(offer.bytes), licence: offer.licence })
      : t("You have the latest build ({tag}).", { tag: offer.tag });
    const install = el("button.button.small", { type: "button", text: t("Download and install"), onclick: async () => {
      if (!(await confirmDialog(t("Install llama.cpp {tag}?", { tag: offer.tag }),
        t("{files}: {size} from github.com/ggml-org/llama.cpp, checked against the SHA-256 the release lists, unpacked into {target}.",
          { files, size: megabytes(offer.bytes), target: offer.target }), t("Download and install")))) return;
      install.setAttribute("disabled", "");
      try {
        await client.request("/api/llamacpp/update", { method: "POST", body: { bytes: offer.bytes } });
        showToast(t("llama.cpp {tag} installed: it is used from the next start of the server", { tag: offer.tag }));
      } catch (error) { showToast(error.message, { error: true }); install.removeAttribute("disabled"); }
    } });
    box.replaceChildren(el("p.muted", { text }), offer.newer ? install : "");
  } catch (error) {
    box.replaceChildren(el("p.error-box", { text: error.message }));
  }
}

/**
 * @param {HTMLElement} target
 * @param {Record<string, any> | null | undefined} hardware
 * @param {any} [client]
 */
export async function renderLlamaCppAccelerator(target, hardware, client) {
  if (!hardware) return;
  await loadPageCatalog("llamacpp");
  const accelerators = hardware.accelerators || [];
  const lines = [];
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
  if (missing) {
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
    lines.push(el("button.button.small", { type: "button", text: t("Check for an update"), onclick: () => checkUpdate(client, updateBox) }), updateBox);
  }
  target.append(el("div.llamacpp-accelerator", {}, lines));
}
