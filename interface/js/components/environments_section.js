/**
 * Environments of the chat's code project (Code project dialog, owner only; engine/api/routes/chat/environments.py):
 * the .carlegid/environment.yaml file edited and validated, every environment with its state (setup cached or not,
 * base image present, secrets missing), "Run setup" with its log, and the secrets stored by name in CarlEgid's secret
 * store (never shown again). The container tasks that run in an environment are listed under "Background tasks".
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const EXAMPLE = "base: python:3.12-slim        # or: host (the host sandbox)\nsetup: pip install -r requirements.txt\nnetwork: none                 # none | registries | [example.org]\nsecrets: []\nresources: {cpus: 2, memory_mb: 4096}\n";

/** Where the environments run on this computer (detected, never installed). */
function isolationText(isolation) {
  const engine = isolation.container_engine;
  if (engine && isolation.bubblewrap) return t("Containers with {engine}; host environments with bubblewrap.", { engine });
  if (engine) return t("Containers with {engine}; bubblewrap is not available, so base: host cannot run.", { engine });
  if (isolation.bubblewrap) return t("bubblewrap only: install Podman (preferred) or Docker for image environments.");
  return t("No isolation available: install bubblewrap, Podman or Docker.");
}

/**
 * @param {HTMLElement} section where the section is drawn
 * @param {EngineClient} client
 * @param {string} conversationId the chat whose code folder holds the file
 */
export async function renderEnvironments(section, client, conversationId) {
  const base = `/api/chat/${encodeURIComponent(conversationId)}/environments`;
  section.replaceChildren(el("p.muted", { text: t("Loading...") }));
  let state;
  try {
    state = await client.request(base);
  } catch (error) {
    section.replaceChildren(el("p.muted", { text: error.message }));
    return;
  }
  const redraw = () => renderEnvironments(section, client, conversationId);
  const editor = el("textarea.environment-editor", { value: state.text || "", placeholder: EXAMPLE, rows: 8, spellcheck: false });
  const save = el("button.button.small", {
    text: t("Save"),
    onclick: async () => {
      try {
        await client.request(base, { method: "PUT", body: { text: editor.value } });
        showToast(t("Environments saved"));
        redraw();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    },
  });
  section.replaceChildren(
    el("p.muted", { text: t("Container tasks run each attempt in an isolated copy of the project inside one of these environments ({file}). The setup runs once and is cached; the network is off unless you allow registries or domains.", { file: state.file }) }),
    el("p.muted", { text: isolationText(state.isolation || {}) }),
    state.error ? el("p.error-box", { text: state.error }) : null,
    el("label.form-field", {}, [t("Environment file"), editor]),
    el("div.form-row", {}, [save]),
    ...(state.environments || []).map((environment) => environmentView(environment, client, base, redraw)),
  );
}

function environmentView(environment, client, base, redraw) {
  const log = el("pre.environment-log", { hidden: true });
  const where = environment.container ? t("image {image}", { image: environment.base }) : t("host sandbox");
  const network = environment.network === "domains" ? environment.domains.join(", ") : environment.network;
  const setup = async (button, options) => {
    button.disabled = true;
    log.hidden = false;
    log.textContent = t("Running the setup...");
    try {
      const result = await client.request(`${base}/${encodeURIComponent(environment.name)}/setup`, { method: "POST", body: options });
      log.textContent = result.log || (result.cached ? t("Already set up (cached).") : "");
      showToast(result.ok ? t("Environment ready") : t("Setup failed: {detail}", { detail: result.detail }), { error: !result.ok });
      if (result.ok) redraw();
    } catch (error) {
      log.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  const run = el("button.button.small", { text: environment.ready ? t("Run the setup again") : t("Run setup") });
  run.onclick = () => setup(run, { force: environment.ready, pull: false });
  const download = environment.container && !environment.base_present ? el("button.button.small", {
    text: t("Download the image and run the setup"),
    title: t("Downloads {image} once with the container engine", { image: environment.base }),
  }) : null;
  if (download) download.onclick = () => setup(download, { force: false, pull: true });
  const showLog = environment.has_log ? el("button.button.small", {
    text: t("Show the log"),
    onclick: async () => {
      try {
        log.textContent = (await client.request(`${base}/${encodeURIComponent(environment.name)}/log`)).log || "";
        log.hidden = false;
      } catch (error) {
        showToast(error.message, { error: true });
      }
    },
  }) : null;
  return el("div.environment-item", {}, [
    el("strong", { text: environment.name }), " ",
    el("span.muted", { text: `${where} · ${t("network")}: ${network}${environment.ready ? ` · ${t("ready")}` : ` · ${t("setup not run yet")}`}` }),
    el("div.form-row", {}, [run, download, showLog]),
    ...environment.secrets.map((name) => secretRow(name, environment.secrets_missing.includes(name), client, base, redraw)),
    log,
  ]);
}

/** One secret of the environment: stored by name, its value never shown again. */
function secretRow(name, missing, client, base, redraw) {
  const value = el("input", { type: "password", autocomplete: "off", placeholder: missing ? t("Value (not stored yet)") : t("Stored: type a new value to replace it") });
  return el("div.form-row", {}, [
    el("code", { text: name }),
    value,
    el("button.button.small", {
      text: t("Store"),
      onclick: async () => {
        if (!value.value) return;
        try {
          await client.request(`${base}/secrets/${encodeURIComponent(name)}`, { method: "PUT", body: { value: value.value } });
          value.value = "";
          showToast(t("Secret stored"));
          redraw();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }),
  ]);
}
