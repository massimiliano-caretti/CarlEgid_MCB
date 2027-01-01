/**
 * Settings: theme, voice, interface (shortcuts, vim mode, status line), behaviour profiles (creation of custom
 * profiles with instructions and sampling parameters), output styles, available tools.
 * Owner only: users and network (multi-user), backups, MCP connectors, song generator.
 */

import { accessSections } from "./access_sections.js";
import { featureOn } from "../state/features.js";
import { renderIntegrationSections, renderNativeConnectors } from "./settings_integrations.js";
import { LANGUAGES, mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { applyAppearance } from "../state/appearance.js";
import { clear, downloadBlob, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { formatTime } from "../utils/dates.js";
import { askConfirm, openDialog } from "./dialog.js";
import { openStatsPanel } from "./stats_panel.js";
import { showToast } from "./toast.js";
import { renderCameraSettings } from "./camera_mode.js";
import { renderBrowserExtensionSettings } from "./browser_extension_settings.js";
import { renderApiKeysSettings } from "./api_keys_settings.js";
import { samplingFields } from "./sampling_fields.js";
import { renderPermissionRules } from "./permission_rules.js";
import { renderSandboxNetworkSettings } from "./sandbox_network_settings.js";
import { renderLlamaCppSettings } from "./llamacpp_settings.js";
import { renderOllamaTuningSettings } from "./ollama_tuning_settings.js";
import { renderSteeringSettings } from "./steering_settings.js";
import { renderProgrammingSections as ownerSections, verificationLevelField } from "./verification_card.js";
import { renderClientConfigs } from "./client_configs_settings.js";
import { openMcpWeb } from "./mcp_web_dialog.js";
import { connectorTrust } from "./connector_trust.js";
import { renderHealthSettings } from "./health_settings.js";
import { renderInterfaceSettings, renderOutputStyleSettings } from "./interface_settings.js"; import { openSettingsDialog } from "./settings_view.js";
import { openPackageCatalog, renderPackageReview } from "./package_catalog.js";

/** sessionStorage key: the connector whose OAuth sign-in this tab started (main.js completes it on return). */
export const MCP_OAUTH_PENDING = "carlegid.mcpOAuthPending";

// Audit outcomes: the engine writes "ok" / "error" / "denied"; rows read from older databases may still carry the legacy values
const LEGACY_OUTCOMES = { eseguito: "ok", errore: "error", negato: "denied" }, OUTCOME_LABELS = { ok: mark("ok"), error: mark("error"), denied: mark("denied") };

const mountLater = (body, tag, load, render) => { const place = body.appendChild(el(tag)); load().then((m) => render(m, place)).catch(() => place.remove()); };   // a section loaded when Settings opens, in its place
export class SettingsPanel {
  constructor(client, onProfilesChanged) {
    this.client = client;
    this.onProfilesChanged = onProfilesChanged;
  }

  open() {
    const body = openSettingsDialog();   // UNS-20: the search; UX-1: the Simple / Expert view (settings_view.js)
    const owner = appState.get("config")?.access?.owner !== false;
    const on = (name) => featureOn(appState.get("config"), name);   // a reduced profile: its sections only (I217)
    this.renderGeneral(body);
    if (owner) mountLater(body, "div.updates-settings", () => import("./updates_settings.js"), (m, place) => m.renderUpdatesSettings(place, this.client));   // Updates from GitHub
    renderInterfaceSettings(body);                    // shortcuts, vim mode of the box, status line
    this.renderProgramming(body);
    if (on("cameras")) renderCameraSettings(body, this.client);
    if (owner) mountLater(body, "div.desktop-capture-settings", () => import("./desktop_capture_settings.js"), (m, place) => m.renderDesktopCaptureSettings(place, this.client)); if (owner && appState.get("config")?.desktop_clients) mountLater(body, "div.desktop-clients-settings", () => import("./desktop_clients_settings.js"), (m, place) => m.renderDesktopClientsSettings(place, this.client));   // one app window + its text (A63-17); DESK-14: external desktop clients, their tokens and scopes
    if (on("channels")) this.renderPush(body);
    if (owner) this.renderUsersAndNetwork(body);
    this.renderProfiles(body, owner);
    renderOutputStyleSettings(body, this.client);         // how the answers are written
    if (on("voice")) mountLater(body, "div.voice-settings", () => import("./voice_settings.js"), (m, place) => m.renderVoiceSettings(place, this.client));   // CarlEgid's voice: try it, the pronunciation dictionary
    if (owner) { this.renderConnectors(body); renderNativeConnectors(body, this.client); }   // MCP, then the native ones
    if (owner) this.renderPackages(body);
    if (on("browser")) renderBrowserExtensionSettings(body, this.client);
    if (owner && on("coding")) mountLater(body, "div.vscode-settings", () => import("./vscode_settings.js"), (m, place) => m.renderVsCodeSettings(place, this.client));   // CarlEgid in VS Code: install / remove
    if (owner) renderClientConfigs(body, this.client);     // Cline, Continue, Codex, Aider, Zed/JetBrains (ACP)...: copy configuration
    if (on("api")) renderApiKeysSettings(body, this.client);   // the user's own /v1 keys (scope, expiry, revoke)
    if (owner) renderIntegrationSections(body, this.client, on);   // webhooks ... nightly batch (settings_integrations.js)
    if (owner) this.renderBackups(body);
    if (owner) mountLater(body, "div.security-settings", () => import("./security_status.js"), (m, place) => m.renderSecurityStatus(place, this.client));   // SR26-38: one Security status
    if (owner) renderPermissionRules(body, this.client);   // allow / ask / deny per folder
    if (owner && on("coding")) renderSandboxNetworkSettings(body, this.client);   // limited network of the sandbox (allowed hosts)
    if (owner && on("backends")) renderLlamaCppSettings(body, this.client);  // optional llama.cpp backend for big MoE models
    if (owner && (on("media") || on("voice"))) mountLater(body, "div.media-settings", () => import("./media_settings.js"),
      (m, place) => m.renderMediaSettings(place, this.client, on));   // the AI-generated mark (LC-1), the song generator
    if (owner) renderOllamaTuningSettings(body, this.client);   // recommended Ollama settings (scripts/install/ollama_tuning.sh)
    if (owner && on("backends")) renderSteeringSettings(body, this.client);  // optional directional steering of Hugging Face models
    if (owner) renderHealthSettings(body, this.client, { setupCheck: true });   // Setup check (EV-10), carlegid doctor, bundle, model guide, operations
    this.renderAudit(body);
    this.renderTools(body);
  }

  renderGeneral(body) {
    const preferences = appState.get("preferences");
    const config = appState.get("config") || {};
    const theme = el("select", {}, [["system", t("Same as the system")], ["dark", t("Dark")], ["light", t("Light")]]
      .map(([value, label]) => el("option", { value, text: label, selected: preferences.theme === value })));
    theme.addEventListener("change", () => { appState.setPreference("theme", theme.value); applyTheme(theme.value); });
    const voices = config.voices || [];
    const voice = el("select", {}, voices.map((name) =>
      el("option", { value: name, text: name, selected: (preferences.voice || config.default_voice) === name })));
    voice.addEventListener("change", () => appState.setPreference("voice", voice.value));
    // Interface language: automatic = from the keyboard layout (English when it cannot be told)
    const language = el("select", {}, [
      el("option", { value: "", text: t("Automatic (from the browser)"), selected: !preferences.language }),
      ...LANGUAGES.map((item) => el("option", { value: item.code, text: item.name, selected: preferences.language === item.code })),
    ]);
    language.addEventListener("change", () => {
      appState.setPreference("language", language.value || null);
      location.reload();                               // every text of the page is rebuilt in the new language
    });
    const followUps = el("input", { type: "checkbox", checked: preferences.followUps !== false });
    followUps.addEventListener("change", () => appState.setPreference("followUps", followUps.checked));
    body.append(el("h3", { text: t("General") }), el("div.form-row", {}, [
      el("label.form-field", {}, [t("Theme"), theme]),
      el("label.form-field", {}, [t("Reading voice"), voice]),
      el("label.form-field", {}, [t("Language"), language]),
    ]),
    el("label.checkbox-row", {}, [followUps, t("Suggest follow-up questions under the answers")]),
    el("button.button", { style: "margin-top:10px", onclick: () => openStatsPanel(this.client) }, [t("Usage statistics")]));
    this.renderVoiceConversation(body, preferences);
  }

  /** Voice conversation: interrupting the reading by talking over it, and the spoken "slower / faster / shorter". */
  renderVoiceConversation(body, preferences) {
    const interrupt = el("select", {}, [
      ["off", t("Off (only the wake word interrupts)")],
      ["reading", t("Stop the reading and listen")],
      ["turn", t("Stop the reading and the answer, then listen")],
    ].map(([value, label]) => el("option", { value, text: label, selected: (preferences.voiceInterrupt || "off") === value })));
    interrupt.addEventListener("change", () => appState.setPreference("voiceInterrupt", interrupt.value));
    const headphones = el("input", { type: "checkbox", checked: Boolean(preferences.voiceHeadphones) });
    headphones.addEventListener("change", () => appState.setPreference("voiceHeadphones", headphones.checked));
    const commands = el("input", { type: "checkbox", checked: Boolean(preferences.voiceCommands) });
    commands.addEventListener("change", () => appState.setPreference("voiceCommands", commands.checked));
    body.append(el("h4", { text: t("Voice conversation") }),
      el("div.form-row", {}, [el("label.form-field", {}, [t("Interrupt by talking over the voice"), interrupt])]),
      el("label.checkbox-row", {}, [headphones, t("I use headphones (more sensitive interruption; with speakers the voice itself could trigger it)")]),
      el("label.checkbox-row", {}, [commands, t("Voice commands: \"speak slower\", \"faster\", \"shorter\", \"normal speed\" change the reading of the chat")]));
  }

  // ------------------------------------------------------------ programming (coding turns)
  renderProgramming(body) {
    const preferences = appState.get("preferences");
    const level = verificationLevelField(preferences.verificationLevel || appState.get("config")?.verification_level || "standard",
      { onChange: (value) => appState.setPreference("verificationLevel", value) });
    body.append(el("h3", { text: t("Programming") }),
      el("p.muted", { text: t("How CarlEgid checks its code changes before answering: tests, an independent reviewer that did not write the code, and a check that the final report matches what was actually verified. A project can choose its own level.") }),
      el("div.form-row", {}, [level.element]));
    if (appState.get("config")?.access?.owner !== false) this.renderLanguageServers(ownerSections(body, this.client));
  }

  /** Language servers for the languages of the open projects (nothing is installed: hints for the missing ones). */
  async renderLanguageServers(body) {
    const section = el("div");
    body.append(el("h4", { text: t("Language servers") }),
      el("p.muted", { text: t("Precise code navigation and refactors (rename, signature changes, moving files) use a language server when one is installed for the language; otherwise Python uses jedi and the other languages a text search. CarlEgid never installs them.") }), section);
    let report;
    try {
      report = await this.client.request("/api/system/language-servers");
    } catch (error) {
      section.append(el("p.error-box", { text: error.message }));
      return;
    }
    if (!report.enabled) section.append(el("p.muted", { text: t("Language servers are turned off (agent.lsp_enabled in config/settings.yaml).") }));
    if (!report.languages.length) {
      section.append(el("p.muted", { text: t("No code project open yet: the languages of the projects you open will appear here.") }));
      return;
    }
    for (const row of report.languages) {
      const line = row.available
        ? t("{language}: {server} ({files} files)", { language: row.language, server: row.server, files: row.files })
        : t("{language}: no server installed ({files} files)", { language: row.language, files: row.files });
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [el("span.memory-item-name", { text: `${row.available ? "✓" : "✗"} ${line}` })]),
        row.available
          ? el("div.memory-item-meta", { text: row.path })
          : el("div.memory-item-description", { text: `${t("How to install:")} ${row.install.join(" · ")}` }),
      ]));
    }
  }

  // ------------------------------------------------------------ push notifications
  async renderPush(body) {
    const section = el("div");
    body.append(el("h3", { text: t("Notifications on this device") }),
      el("p.muted", { text: t("Reminders, finished answers and permission requests reach this device even when the CarlEgid page is closed.") }),
      section);
    const supported = "serviceWorker" in navigator && "PushManager" in window;
    if (!supported) {
      section.append(el("p.muted", { text: t("This browser does not support push notifications here (a secure page with a trusted certificate is needed).") }));
      return;
    }
    const refresh = async () => {
      clear(section);
      let registration;
      let subscription = null;
      let info = null;
      try { info = await this.client.pushKey(); } catch (_) { info = null; }
      if (info && info.available === false) {
        // Neither pywebpush nor `cryptography` on the engine: notifications only while a CarlEgid page is open
        section.append(el("p.muted", { text: t("Push notifications need the Python package cryptography (or pywebpush) in CarlEgid's environment. Until then CarlEgid notifies you only while one of its pages is open, also in the background.") }),
          el("button.button.small", { text: t("Allow notifications in this browser"), onclick: async () => {
            const permission = "Notification" in window ? await Notification.requestPermission() : "denied";
            showToast(permission === "granted" ? t("Notifications allowed") : t("Notifications were not allowed in the browser"), { error: permission !== "granted" });
          } }));
        return;
      }
      try {
        registration = await navigator.serviceWorker.ready;
        subscription = await registration.pushManager.getSubscription();
      } catch (error) {
        section.append(el("p.error-box", { text: error.message }));
        return;
      }
      if (subscription) {
        section.append(el("div.form-row", {}, [
          el("span", { text: t("Push notifications are active on this device.") }),
          el("button.button.small", { text: t("Send a test"), onclick: async () => {
            try { const { delivered } = await this.client.pushTest(); showToast(delivered ? t("Test notification sent") : t("No device reached")); }
            catch (error) { showToast(error.message, { error: true }); }
          } }),
          el("button.button.small.danger", { text: t("Turn off"), onclick: async () => {
            await this.client.pushUnsubscribe(subscription.endpoint).catch(() => {});
            await subscription.unsubscribe();
            refresh();
          } }),
        ]));
        return;
      }
      section.append(el("button.button.primary", { text: t("Turn on push notifications"), onclick: async () => {
        try {
          if ((await Notification.requestPermission()) !== "granted") { showToast(t("Notifications were not allowed in the browser"), { error: true }); return; }
          const { key } = info || await this.client.pushKey();
          const created = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
          await this.client.pushSubscribe(created.toJSON());
          showToast(t("Push notifications turned on"));
          refresh();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      } }));
    };
    await refresh();
  }

  // ------------------------------------------------------------ MCP connectors
  async renderConnectors(body) {
    const section = el("div");
    body.append(el("h3", { text: t("Connectors") }),
      el("p.muted", { text: t("Connect CarlEgid to your services (GitHub, files, databases, Notion...): their tools become tools of CarlEgid. Connectors written in config/settings.yaml also appear here.") }), section);
    const refresh = (servers) => {
      clear(section);
      if (!servers.length) section.append(el("p.muted", { text: t("No connector yet.") }));
      servers.forEach((server) => section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: server.name }), el("span.memory-type", { text: t(server.status) }),
          el("button.button.small", { text: t("Diagnose"), title: t("Test start: handshake, tool list, last error lines, timing"),
            onclick: () => this.diagnoseConnector(server.name) }),
          server.oauth && !server.oauth.signed_in ? el("button.button.small.primary", { text: t("Sign in"),
            onclick: () => this.signInConnector(server.name) }) : null,
          server.oauth && server.oauth.signed_in ? el("button.button.small", { text: t("Sign out"), onclick: async () => {
            if (!(await askConfirm(t("Forget the sign-in of {name}?", { name: server.name }), { label: t("Sign out") }))) return;
            try { refresh(await this.client.signOutMcpOAuth(server.name)); } catch (error) { showToast(error.message, { error: true }); }
          } }) : null,
          server.status === "disabled" && server.removable && server.config?.template ? el("button.button.small.primary", { text: t("Enable"),
            onclick: () => this.enableConnector(server, refresh) }) : null,
          server.removable ? el("div.memory-item-actions", {}, [el("button.icon-button", { title: t("Remove"), onclick: async () => {
            if (!(await askConfirm(t("Remove the connector {name}?", { name: server.name }), { label: t("Remove"), danger: true }))) return;
            try { refresh(await this.client.removeMcpServer(server.name)); } catch (error) { showToast(error.message, { error: true }); }
          } }, [icon(ICONS.trash)])]) : null,
        ]),
        el("div.memory-item-description", { text: ((server.error && t(server.error)) || server.tools.map((tool) => tool.name).join(", ") || t("no tools")) + (server.stats ? ` · ${t("{calls} calls, {failures}% failed, median {median} ms, p95 {p95} ms", { calls: server.stats.calls, failures: Math.round(100 * server.stats.failure_rate), median: server.stats.median_ms, p95: server.stats.p95_ms })}` : "") }), connectorTrust(server, this.client, refresh),
      ])));
      section.append(el("button.button", { style: "margin-top:8px", onclick: () => this.addConnector(refresh) }, [icon(ICONS.plus), t("Add a connector")]), el("button.button", { style: "margin:8px 0 0 8px", onclick: () => openMcpWeb(this.client, refresh) }, [icon(ICONS.plus), t("From the Internet (Agents-W)")]));
    };
    try { refresh(await this.client.mcpServers()); } catch (error) { section.append(el("p.error-box", { text: error.message })); }
  }

  /** Test start of a connector (a separate instance): each step with its time, the tools, the last stderr lines. */
  async diagnoseConnector(name) {
    const { close, body, footer } = openDialog({ title: t("Diagnose {name}", { name }) });
    footer.append(el("button.button", { text: t("Close"), onclick: close }));
    body.append(el("p.muted", { text: t("Starting a test instance of the connector...") }));
    let report;
    try {
      report = await this.client.request(`/api/mcp/servers/${encodeURIComponent(name)}/diagnose`, { method: "POST" });
    } catch (error) {
      clear(body);
      body.append(el("p.error-box", { text: error.message }));
      return;
    }
    clear(body);
    const stepLabels = { start: t("Start"), handshake: t("Handshake"), tools: t("Tool list") };
    body.append(el("p", { text: report.ok
      ? t("Working: {count} tools, {ms} ms in total", { count: report.tools.length, ms: report.total_ms })
      : t("Not working: {error}", { error: report.error || "?" }) }));
    for (const step of report.steps) {
      body.append(el("div.memory-item-meta", { text: `${step.ok ? "✓" : "✗"} ${stepLabels[step.step] || step.step} · ${step.ms} ms${step.detail ? ` · ${step.detail}` : ""}` }));
    }
    if (report.tools.length) body.append(el("p.muted", { text: report.tools.join(", ") }));
    if (report.env_file) body.append(el("p.muted", { text: t("Credentials read from the configured file at this start.") }));
    if (report.stderr.length) {
      body.append(el("h4", { text: t("Last lines written by the server (stderr)") }), el("pre.code-block", { text: report.stderr.join("\n") }));
    }
  }

  /** Sign-in of a remote connector (OAuth): the browser goes to the service and comes back to this page. */
  async signInConnector(name) {
    try {
      const { authorization_url: url } = await this.client.startMcpOAuth(name, window.location.origin);
      const host = new URL(url).host;
      if (!(await askConfirm(t("You will now sign in on {host}. Continue?", { host })))) return;
      try { sessionStorage.setItem(MCP_OAUTH_PENDING, name); } catch (_) { /* storage not available */ }
      window.location.assign(url);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  /** What a catalog entry can do, shown before it is enabled: permissions, network, files, risk. */
  connectorDisclosure(entry) {
    if (!entry || !entry.permissions) return el("div");
    const levels = { none: t("none"), local: t("this computer / home network"), internet: t("the Internet"),
      read: t("read"), "read-write": t("read and write"), low: t("low"), medium: t("medium"), high: t("high") };
    return el("div.memory-item", {}, [
      el("div.memory-item-meta", { text: `${t("What it can do")}: ${entry.permissions.map((item) => t(item)).join("; ")}` }),
      el("div.memory-item-meta", { text: `${t("Network")}: ${levels[entry.network] || entry.network} · ${t("Files")}: ${levels[entry.files] || entry.files} · ${t("Risk")}: ${levels[entry.risk] || entry.risk}` }),
      el(entry.risk === "high" ? "p.error-box" : "p.muted", { text: t(entry.risk_note) }),
      el("p.muted", { text: `${t("Source")}: ${t(entry.source)}${entry.version ? `, ${t("version {version}", { version: entry.version })}` : ""}${entry.command ? ` · ${entry.sandbox ? t("It runs in CarlEgid's sandbox: it sees only its own folder and the paths you give it; the first start downloads it.") : t("It runs as a program of your account, outside CarlEgid's sandbox; the first start downloads it.")}` : ""}` }),
    ]);
  }

  /** A connector installed disabled (from a package): type its secrets, read what it can do, enable it. */
  async enableConnector(server, refresh) {
    let catalog = [];
    try { catalog = await this.client.mcpCatalog(); } catch (error) { showToast(error.message, { error: true }); return; }
    const entry = catalog.find((item) => item.id === server.config?.template);
    if (!entry) { showToast(t("Unknown connector"), { error: true }); return; }
    const { close, body, footer } = openDialog({ title: t("Enable {name}", { name: server.name }) });
    const values = server.config?.values || {};
    const inputs = {};
    const fields = el("div.form-grid");
    entry.fields.forEach((field) => {
      inputs[field.key] = el("input", { type: field.kind === "secret" ? "password" : "text", placeholder: field.placeholder,
        autocomplete: "off", value: field.kind === "secret" ? "" : (values[field.key] || "") });
      fields.append(el("label.form-field", {}, [t(field.label), inputs[field.key]]));
    });
    const permission = el("select", {}, [el("option", { value: "ask", text: t("Ask before every use") }), el("option", { value: "auto", text: t("Use without asking") })]);
    const accept = el("input", { type: "checkbox" });
    body.append(el("p.muted", { text: t(entry.description) }), this.connectorDisclosure(entry), fields,
      el("label.form-field", {}, [t("Permission"), permission]),
      el("label.form-row", {}, [accept, el("span", { text: t("I have read what this connector can do") })]));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Enable"),
      onclick: async (event) => {
        if (!accept.checked) { showToast(t("Confirm that you have read what this connector can do"), { error: true }); return; }
        event.target.disabled = true;
        try {
          const typed = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value.trim()]));
          refresh(await this.client.enableMcpServer(server.name, { values: typed, permission: permission.value }));
          close();
        } catch (error) {
          showToast(error.message, { error: true });
          event.target.disabled = false;
        }
      },
    }));
  }

  async addConnector(refresh) {
    const { close, body, footer } = openDialog({ title: t("Add a connector") });
    let catalog = [];
    try { catalog = await this.client.mcpCatalog(); } catch (error) { body.append(el("p.error-box", { text: error.message })); return; }
    const kind = el("select", {}, catalog.map((entry) => el("option", { value: entry.id, text: entry.name })));
    const name = el("input", { placeholder: t("Short name, e.g. github") });
    const permission = el("select", {}, [el("option", { value: "ask", text: t("Ask before every use") }), el("option", { value: "auto", text: t("Use without asking") })]);
    const description = el("p.muted");
    const disclosure = el("div");
    const accept = el("input", { type: "checkbox" });
    const acceptRow = el("label.form-row", {}, [accept, el("span", { text: t("I have read what this connector can do") })]);
    const envFile = el("input", { placeholder: t("e.g. ~/.config/carlegid/github.env"), autocomplete: "off" });
    const fields = el("div.form-grid");
    const inputs = {};
    const update = () => {
      const entry = catalog.find((item) => item.id === kind.value);
      description.textContent = t(entry.description) + (entry.available ? "" : ` ${t("(the program \"{command}\" is not installed on this computer)", { command: entry.command })}`);
      clear(disclosure);
      disclosure.append(this.connectorDisclosure(entry));
      accept.checked = false;
      acceptRow.hidden = entry.risk !== "high";
      clear(fields);
      Object.keys(inputs).forEach((key) => delete inputs[key]);
      entry.fields.forEach((field) => {
        inputs[field.key] = el("input", { type: field.kind === "secret" ? "password" : "text", placeholder: field.placeholder, autocomplete: "off" });
        fields.append(el("label.form-field", {}, [t(field.label), inputs[field.key]]));
      });
      if (!name.value) name.placeholder = entry.id;
    };
    kind.addEventListener("change", update);
    update();
    body.append(el("div.form-grid", {}, [
      el("label.form-field", {}, [t("Service"), kind]), description, disclosure, fields,
      el("label.form-field", {}, [t("Name"), name]), el("label.form-field", {}, [t("Permission"), permission]),
      el("label.form-field", {}, [t("Credentials file (optional)"), envFile]),
      el("p.muted", { text: t("KEY=VALUE lines or a JSON object, read again at every start of the connector: secret fields above can then stay empty.") }),
      acceptRow,
    ]));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Connect"),
      onclick: async (event) => {
        if (!acceptRow.hidden && !accept.checked) { showToast(t("Confirm that you have read what this connector can do"), { error: true }); return; }
        event.target.disabled = true;
        try {
          const values = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value.trim()]));
          const servers = await this.client.addMcpServer({ name: (name.value.trim() || kind.value).toLowerCase(), template: kind.value, values,
            permission: permission.value, env_file: envFile.value.trim() });
          close();
          refresh(servers);
          showToast(t("Connector added"));
        } catch (error) {
          showToast(error.message, { error: true });
          event.target.disabled = false;
        }
      },
    }));
  }

  // ------------------------------------------------------------ packages (export / review / install)
  renderPackages(body) {
    body.append(el("h3", { text: t("Packages") }),
      el("p.muted", { text: t("One file with agents, recipes, prompts, skills and connectors, to move them to another CarlEgid. Secrets are never exported; on import you review everything before installing, and nothing runs at install.") }),
      el("div.form-row", {}, [
        el("button.button", { text: t("Export a package"), onclick: () => this.exportPackageDialog() }),
        el("button.button", { text: t("Import a package"), onclick: () => this.importPackageDialog() }),
        el("button.button", { text: t("Package catalog"), onclick: () => openPackageCatalog(this.client) }),
      ]));
  }

  async exportPackageDialog() {
    const { close, body, footer } = openDialog({ title: t("Export a package") });
    let items = {};
    try { items = await this.client.packageItems(); } catch (error) { body.append(el("p.error-box", { text: error.message })); return; }
    const name = el("input", { placeholder: t("Package name"), value: "my-carlegid" });
    const description = el("input", { placeholder: t("Description") });
    const boxes = [];
    body.append(el("label.form-field", {}, [t("Name"), name]), el("label.form-field", {}, [t("Description"), description]));
    const kindLabels = { agent: t("Agents"), recipe: t("Recipes"), prompt: t("Prompts"), skill: t("Skills"), mcp: t("Connectors"), skill_folder: t("Skill folders (SKILL.md)"), command: t("Commands") };
    for (const [kind, list] of Object.entries(items)) {
      if (!list.length) continue;
      body.append(el("h4", { text: kindLabels[kind] || kind }));
      for (const item of list) {
        const box = el("input", { type: "checkbox" });
        boxes.push({ box, kind, name: item.name });
        body.append(el("label.form-row", {}, [box, el("span", { text: item.description ? `${item.name} — ${item.description}` : item.name })]));
      }
    }
    if (!boxes.length) body.append(el("p.muted", { text: t("Nothing to export yet.") }));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Export"),
      onclick: async () => {
        const chosen = boxes.filter((entry) => entry.box.checked).map(({ kind, name: itemName }) => ({ kind, name: itemName }));
        try {
          const blob = await this.client.exportPackage({ name: name.value.trim() || "package", description: description.value.trim(), items: chosen });
          downloadBlob(blob, `${(name.value.trim() || "package").toLowerCase().replace(/[^a-z0-9_-]+/g, "-")}.carlegid.zip`);
          close();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }));
  }

  importPackageDialog() {
    const { close, body, footer } = openDialog({ title: t("Import a package") });
    const file = el("input", { type: "file", accept: ".zip,application/zip" });
    const review = el("div");
    body.append(el("p.muted", { text: t("Choose a package file: it is only read now, nothing is installed until you confirm.") }), file, review);
    let reviewId = null;
    const boxes = [];
    const install = el("button.button.primary", { text: t("Install the selected items"), disabled: true, onclick: async () => {
      const chosen = boxes.filter((entry) => entry.box.checked).map(({ kind, name }) => ({ kind, name }));
      try {
        const result = await this.client.installPackage(reviewId, chosen);
        showToast(t("Installed: {count}", { count: result.installed.length }));
        result.skipped.forEach((item) => showToast(`${item.kind}/${item.name}: ${item.reason}`, { error: true }));
        close();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    } });
    file.addEventListener("change", async () => {
      if (!file.files.length) return;
      clear(review);
      boxes.length = 0;
      install.disabled = true;
      let data;
      try { data = await this.client.inspectPackage(file.files[0]); } catch (error) { review.append(el("p.error-box", { text: error.message })); return; }
      reviewId = data.review_id;
      renderPackageReview(review, data, boxes);
      install.disabled = !boxes.some((entry) => !entry.box.disabled);
    });
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), install);
  }

  // ------------------------------------------------------------ users and network (multi-user)
  async renderUsersAndNetwork(body) {
    const network = appState.get("config")?.network || {};
    const intro = network.lan_access
      ? el("div", {}, [
        el("p.muted", { text: t("Multi-user network access is on. From the other devices (phone, tablet, PC) connected to the same network open:") }),
        ...(network.addresses || []).map((url) => el("div.form-row", {}, [
          el("code", { text: url }),
          el("button.button.small", { text: t("Copy"), onclick: () => { navigator.clipboard?.writeText(url); showToast(t("Address copied")); } }),
        ])),
        network.https ? el("p.muted", { text: t("The first time the browser warns that the certificate is self-signed: accept it (for the engine too, the page explains how).") }) : null,
        el("p.muted", { text: !network.remote_registration ? t("You create the accounts from here.") : network.registration_invites ? t("People on the network create an account with an invite code of yours; network accounts have no access to the computer.") : t("People on the network can create an account; network accounts have no access to the computer.") }),
      ])
      : el("p.muted", { text: t("Multi-user network access is off: CarlEgid opens only from this computer. To use it from other devices set server.lan_access: true in config/settings.yaml and restart CarlEgid.") });
    const list = el("div");      // invite codes (UNS-22), groups (FEAT-19), company sign-in (PC-4.2): on first open
    body.append(el("h3", { text: t("Users and network") }), intro, ...accessSections(this.client), list);

    const refresh = async () => {
      let users = [];
      try { users = await this.client.users(); } catch (error) { list.replaceChildren(el("p.error-box", { text: error.message })); return; }
      clear(list);
      if (!users.length) list.append(el("p.muted", { text: t("No accounts: without accounts CarlEgid is used as a guest from this computer.") }));
      const me = appState.get("user");
      for (const user of users) {
        const role = el("select", { title: t("Role") }, [["user", t("User")], ["admin", t("Administrator")]]
          .map(([value, label]) => el("option", { value, text: label, selected: user.role === value })));
        role.addEventListener("change", async () => {
          try { await this.client.updateUser(user.id, { role: role.value }); showToast(t("Role updated")); }
          catch (error) { showToast(error.message, { error: true }); refresh(); }
        });
        list.append(el("div.memory-item", {}, [el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: `${user.display_name} (@${user.username})` }),
          el("span.muted", { text: user.last_seen ? t("seen {when}", { when: formatTime(user.last_seen) }) : t("never signed in") }),
          el("div.memory-item-actions", {}, [
            role,
            el("button.button.small", { text: t("New password"), onclick: () => this.resetPassword(user) }),
            me?.id === user.id ? null : el("button.button.small.danger", {
              text: t("Delete"),
              onclick: async () => {
                if (!(await askConfirm(t("Delete the account @{username} with all its chats, memories and files?", { username: user.username }), { label: t("Delete"), danger: true }))) return;
                try { await this.client.deleteUser(user.id); showToast(t("Account deleted")); refresh(); }
                catch (error) { showToast(error.message, { error: true }); }
              },
            }),
          ]),
        ])]));
      }
      list.append(el("button.button", { style: "margin-top:8px", onclick: () => this.createUser(refresh) }, [icon(ICONS.plus), t("New user")]));
    };
    await refresh();
  }

  createUser(refresh) {
    const { close, body, footer } = openDialog({ title: t("New user") });
    const username = el("input", { autocomplete: "off", placeholder: t("user name") });
    const displayName = el("input", { placeholder: t("display name (optional)") });
    const password = el("input", { type: "password", autocomplete: "new-password", placeholder: t("at least 6 characters") });
    const role = el("select", {}, [el("option", { value: "user", text: t("User (no access to the computer)") }),
      el("option", { value: "admin", text: t("Administrator (all powers)") })]);
    body.append(el("div.form-grid", {}, [
      el("label.form-field", {}, [t("User name"), username]),
      el("label.form-field", {}, [t("Display name"), displayName]),
      el("label.form-field", {}, [t("Password"), password]),
      el("label.form-field", {}, [t("Role"), role]),
    ]));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Create"),
      onclick: async () => {
        try {
          await this.client.createUser({ username: username.value.trim(), password: password.value,
            display_name: displayName.value.trim() || null, role: role.value });
          close();
          showToast(t("User created"));
          refresh();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }));
    username.focus();
  }

  resetPassword(user) {
    const { close, body, footer } = openDialog({ title: t("New password for @{username}", { username: user.username }) });
    const password = el("input", { type: "password", autocomplete: "new-password", placeholder: t("at least 6 characters") });
    body.append(el("p.muted", { text: t("The user's open sessions will be closed.") }), el("label.form-field", {}, [t("New password"), password]));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Set"),
      onclick: async () => {
        try { await this.client.updateUser(user.id, { new_password: password.value }); close(); showToast(t("Password updated")); }
        catch (error) { showToast(error.message, { error: true }); }
      },
    }));
    password.focus();
  }

  async renderProfiles(body, owner = true) {
    const section = el("div");
    body.append(el("h3", { text: t("Assistants and behaviour profiles") }),
      el("p.muted", { text: t("A profile adds instructions to the prompt and tunes the sampling (temperature...). You choose it for each chat from the top bar.") }),
      section);
    const refresh = async () => {
      const profiles = await this.client.profiles();
      appState.set({ profiles });
      this.onProfilesChanged();
      clear(section);
      for (const profile of profiles) {
        // Built-in profiles arrive from the engine with English label and description: translated here; custom ones are the user's text
        section.append(el("div.memory-item", {}, [
          el("div.memory-item-header", {}, [
            el("span.memory-item-name", { text: profile.builtin ? t(profile.label) : profile.label }),
            profile.builtin ? el("span.memory-type", { text: t("built-in") }) : null,
            el("div.memory-item-actions", {}, profile.builtin || !owner ? [] : [
              el("button.icon-button", { title: t("Edit"), onclick: () => this.editProfile(profile, refresh) }, [icon(ICONS.edit)]),
              el("button.icon-button", {
                title: t("Delete"),
                onclick: async () => {
                  try { await this.client.deleteProfile(profile.id); refresh(); } catch (error) { showToast(error.message, { error: true }); }
                },
              }, [icon(ICONS.trash)]), ]),
          ]),
          el("div.memory-item-description", { text: profile.builtin ? t(profile.description) : profile.description }),
          profile.directives ? el("div.memory-item-content", { text: profile.directives }) : null,
          Object.keys(profile.options || {}).length ? el("div.memory-item-meta", { text: JSON.stringify(profile.options) }) : null,
        ]));
      }
      if (owner) section.append(el("button.button", { style: "margin-top:10px", onclick: () => this.editProfile(null, refresh) }, [icon(ICONS.plus), t("New profile")]));
    };
    await refresh();
  }

  editProfile(profile, refresh) {
    const { close, body, footer } = openDialog({ title: profile ? t("Edit profile") : t("New profile") });
    const label = el("input", { value: profile?.label || "", placeholder: t("Name, e.g. Maths tutor") });
    const description = el("input", { value: profile?.description || "" });
    const directives = el("textarea", { value: profile?.directives || "", placeholder: t("Style/role instructions added to the prompt") });
    const sampling = samplingFields(profile?.options);           // temperature, top-p, top-k (sampling_fields.js)
    // Custom assistant: its own model, a limited set of tools, conversation starters
    const models = appState.get("models").filter((m) => m.source === "ollama");
    const model = el("select", {}, [el("option", { value: "", text: t("The model chosen in the chat") }),
      ...models.map((m) => el("option", { value: m.name, text: m.name, selected: profile?.model === m.name }))]);
    const tools = el("input", { value: (profile?.tools || []).join(", "), placeholder: t("Empty = all tools. Names or groups, e.g. web, documents, run_python") });
    const starters = el("textarea", { value: (profile?.starters || []).join("\n"), placeholder: t("Example requests shown when a chat starts, one per line") });
    // Same object as an agent file (Library > Agents): a document collection and a minimum verification level
    const collection = el("select", {}, [el("option", { value: "", text: t("The chat's documents") }),
      ...(appState.get("knowledgeCollections") || []).map((item) => el("option", { value: item.id, text: item.name, selected: profile?.collection === item.id }))]);
    const verification = el("select", {}, [["", mark("As the chat")], ["light", mark("light")], ["standard", mark("standard")], ["thorough", mark("thorough")]]
      .map(([value, text]) => el("option", { value, text: t(text), selected: (profile?.verification || "") === value })));
    body.append(el("div.form-grid", {}, [
      el("label.form-field", {}, [t("Name"), label]),
      el("label.form-field", {}, [t("Description"), description]),
      el("label.form-field", {}, [t("Instructions"), directives]),
      el("div.form-row", {}, sampling.labels),
      el("label.form-field", {}, [t("Model"), model]),
      el("label.form-field", {}, [t("Allowed tools"), tools]),
      el("label.form-field", {}, [t("Conversation starters"), starters]),
      el("label.form-field", {}, [t("Documents it searches"), collection]),
      el("label.form-field", { title: t("Coding turns of this assistant are verified at least at this level (never less than the chat's)") },
        [t("Verification at least"), verification]),
    ]));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Save"),
      onclick: async () => {
        if (!label.value.trim()) return showToast(t("A name is needed"), { error: true });
        const options = { ...(profile?.options || {}), ...sampling.read() };     // other saved keys kept
        for (const key of Object.keys(sampling.inputs)) if (sampling.inputs[key].value === "") delete options[key];
        try {
          await this.client.saveProfile({
            id: profile?.id, label: label.value.trim(), description: description.value, directives: directives.value, options,
            model: model.value, tools: tools.value.split(",").map((name) => name.trim()).filter(Boolean),
            starters: starters.value.split("\n").map((line) => line.trim()).filter(Boolean),
            collection: collection.value, verification: verification.value,
            emoji: profile?.emoji || "",                     // kept: the editor has no emoji field
          });
          close();
          refresh();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }));
  }

  async renderBackups(body) {
    const section = el("div");
    const { secretSealing } = await import("./secret_sealing.js");          // the switch of the sealed credentials
    body.append(el("h3", { text: t("Backups") }), el("p.muted", { text: t("Automatic daily copy of chats, memories and settings (the last 14 are kept). Restoring saves the current state first.") }), secretSealing(this.client), section);
    const refresh = async () => {
      let backups = [], encryption = null;
      try { backups = await this.client.backups(); } catch (error) { section.replaceChildren(el("p.error-box", { text: error.message })); return; }
      try { encryption = await this.client.backupEncryption(); } catch (_) { encryption = null; }   // older engine
      clear(section);
      // Encryption (settings.backup): on/off and where the passphrase comes from; never the passphrase itself
      if (encryption) {
        const text = encryption.enabled
          ? t("Backups are encrypted (AES-256). Passphrase from: {source}", { source: encryption.passphrase_source === "file"
            ? encryption.passphrase_file : encryption.passphrase_source === "env" ? encryption.passphrase_env_var : t("not set") })
          : t("Backups are not encrypted. To encrypt them set backup.encrypt and a passphrase kept outside the data folder (environment variable {variable} or a file) in config/settings.yaml.", { variable: encryption.passphrase_env_var });
        section.append(el("p.muted", { text }));
        if (encryption.problem) section.append(el("p.error-box", { text: encryption.problem }));
      }
      backups.forEach((backup) => section.append(el("div.memory-item", {}, [el("div.memory-item-header", {}, [
        el("span.memory-item-name", { text: backup.name }),
        el("span.muted", { text: `${(backup.size_bytes / 1024).toFixed(0)} KB` }),
        backup.encrypted ? el("span.memory-type", { text: t("encrypted") }) : null,
        el("div.memory-item-actions", {}, [el("button.button.small.danger", {
          text: t("Restore"),
          onclick: async () => {
            if (!(await askConfirm(t("Restore {name}? The current state will be saved in a new backup before proceeding.", { name: backup.name }), { label: t("Restore") }))) return;
            try { await this.client.restoreBackup(backup.name); showToast(t("Backup restored: reloading the page")); setTimeout(() => location.reload(), 1200); }
            catch (error) { showToast(error.message, { error: true }); }
          },
        })]),
      ])])));
      section.append(el("button.button", { style: "margin-top:8px", onclick: async () => {
        try { await this.client.createBackup(); } catch (error) { showToast(error.message, { error: true }); }
        refresh();
      } }, [icon(ICONS.plus), t("Create a backup now")]));
    };
    await refresh();
  }

  async renderAudit(body) {
    const section = el("div.audit-log");
    body.append(el("h3", { text: t("Action log") }), el("p.muted", { text: t("Latest actions performed by CarlEgid on the computer and on the web.") }), section);
    try {
      const entries = await this.client.audit(150);
      if (!entries.length) section.append(el("p.muted", { text: t("No actions recorded.") }));
      section.append(el("table.audit-table", {}, [
        el("thead", {}, [el("tr", {}, [t("When"), t("Tool"), t("Outcome"), t("Decided by"), t("Arguments")].map((h) => el("th", { text: h })))]),
        el("tbody", {}, entries.map((entry) => {
          const outcome = LEGACY_OUTCOMES[entry.outcome] || entry.outcome;
          return el("tr", {}, [
            el("td", { text: formatTime(entry.created_at) }),
            el("td", { text: entry.agent ? `${entry.tool} (${entry.agent})` : entry.tool }),
            el(`td.outcome-${outcome}`, { text: OUTCOME_LABELS[outcome] ? t(OUTCOME_LABELS[outcome]) : outcome }),
            el("td", { text: entry.decided_by || "", title: entry.decided_by || "" }), el("td", { text: (entry.arguments || "").slice(0, 160), title: entry.arguments || "" }),
          ]);
        })),
      ]));
    } catch (error) {
      section.append(el("p.error-box", { text: error.message }));
    }
  }

  async renderTools(body) {
    let tools = [];
    try {
      tools = await this.client.tools();
    } catch (error) {
      body.append(el("p.error-box", { text: t("Tools not available: {error}", { error: error.message }) }));
      return;
    }
    const list = el("div", {}, tools.map((tool) => el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-item-name", { text: tool.name }),
        el("span.memory-type", { text: tool.group }),
        el("span.memory-type", { text: tool.policy === "auto" ? t("automatic") : t("asks permission") }),
      ]),
      el("div.memory-item-description", { text: tool.description }),
    ])));
    body.append(el("h3", { text: t("Agent tools ({count})", { count: tools.length }) }),
      el("p.muted", { text: t("Permissions are configured in config/settings.yaml (agent.permissions).") }), list);
  }
}

/** Applies the chosen theme (also to the colours of the code) with the rest of the look (state/appearance.js). */
export function applyTheme(theme) {
  applyAppearance({ ...appState.get("preferences"), theme });
}
