/**
 * Settings > the owner's integration sections, in their order (settings_panel.js calls them between the API keys and
 * the backups): webhooks, Home Assistant, home safety, pull request reviews, plugins, news sources, the mail
 * account's sign-in, chat channels, remote access, nightly batch jobs, Artifacts (pages asking CarlEgid / reading
 * connectors: per artifact or never), the Hugging Face token of the Model Hub (UNS-D1, built and off; its module loads
 * when Settings opens, in its place), the MCP clients signed in with OAuth (MCPP-C4, loaded the same way), the
 * interface mods (RG-9, loaded the same way while interface.mods is on). Each appears only when its feature runs in the profile
 * (state/features.js; I217); the mail sign-in (mail tools of the core) always, and only for an oauth2 account.
 */

import { renderWebhookSettings } from "./webhook_settings.js";
import { renderHomeAssistantSettings } from "./homeassistant_settings.js";
import { renderForgeWatchSettings } from "./forge_watch.js";
import { renderNewsSourcesSettings } from "./news_sources_settings.js";
import { renderChannelSettings } from "./channel_settings.js";
import { renderRemoteAccess } from "./remote_access.js";
import { renderBatchJobs } from "./batch_jobs.js";
import { renderNativeConnectors } from "./connectors_settings.js";
import { renderMailSignIn } from "./mail_signin.js";
import { renderExternalImport } from "./external_import.js";
import { renderPluginSettings } from "./plugin_settings.js";
import { renderArtifactSettings } from "./artifact_settings.js";
import { el } from "../utils/dom.js";
import { appState } from "../state/app_state.js";

export { renderNativeConnectors };     // Settings > Native connectors, right after the MCP connectors (settings_panel.js)

const SECTIONS = [
  ["automations", renderWebhookSettings],          // signed outbound webhooks of the automations
  ["home", renderHomeAssistantSettings],           // Home Assistant agent: address, token, network users
  ["coding", renderForgeWatchSettings],            // pull request reviews of the watched repositories
  ["coding", renderPluginSettings],                // Claude Code plugins: preview, install, approve hooks / MCP
  ["agents", renderNewsSourcesSettings],           // feeds of the Society & Culture agent (OPML import / export)
  [null, renderMailSignIn],                        // the mail account's OAuth2 sign-in (only with email.auth: oauth2)
  [null, renderExternalImport],                    // import from Claude Code / Cursor: a preview, then group by group
  ["channels", renderChannelSettings],             // chat channels: Telegram, Discord, Matrix, Signal, email (opt-in)
  ["channels", renderRemoteAccess],                // the phone through a private VPN (Tailscale / WireGuard)
  ["automations", renderBatchJobs],                // nightly batch jobs: "process this folder tonight"
  [null, renderArtifactSettings],                  // Artifacts: pages asking CarlEgid / reading connectors
  [null, renderHubToken],                          // the Model Hub's Hugging Face token (UNS-D1: off by default)
  ["mcp", renderMcpGrants],                        // MCP clients signed in with OAuth (MCPP-C4: off by default)
  [null, renderMods],                              // the interface mods (RG-9: interface.mods, off by default)
];

/** Settings > Hugging Face token: hub_token_settings.js loaded now, drawn in this place (nothing at start-up). */
function renderHubToken(body, client) {
  const place = el("div.hub-token-settings");
  body.append(place);
  import("./hub_token_settings.js").then((m) => m.renderHubTokenSettings(place, client)).catch(() => place.remove());
}

/** Settings > MCP clients signed in with OAuth: mcp_approval.js loaded the same way, shown only while on or one is left. */
function renderMcpGrants(body, client) {
  const place = el("div.mcp-oauth-grants");
  body.append(place);
  import("./mcp_approval.js").then((m) => m.renderMcpGrants(place, client)).catch(() => place.remove());
}

/** Settings > Mods: interface_mods_settings.js loaded only while interface.mods is on (config.mods, RG-9). */
function renderMods(body, client) {
  if (!appState.get("config")?.mods) return;
  const place = el("div.mods-settings");
  body.append(place);
  import("./interface_mods_settings.js").then((m) => m.renderModsSettings(place, client)).catch(() => place.remove());
}

/** Renders the owner's integration sections of the features that run (`on(feature)`). */
export function renderIntegrationSections(body, client, on) {
  for (const [feature, render] of SECTIONS) {
    if (feature === null || on(feature)) render(body, client);
  }
}
