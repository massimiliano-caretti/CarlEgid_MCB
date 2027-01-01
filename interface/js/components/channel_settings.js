/**
 * Settings > Integrations: remote chat channels (opt-in, owner only): Telegram, Discord, Matrix, Signal, email,
 * Slack, Microsoft Teams, Linear (agent tasks: integrations.<channel>.tasks).
 *
 * For every channel:
 *   1. configure it (bot token / access token / signal-cli number / subject tag): secrets are stored in a
 *      protected file (or an environment variable), never in settings.yaml; the email password stays in its
 *      environment variable
 *   2. CarlEgid shows a one-time code (10 minutes): send it from your own account
 *   3. from then on only that account is answered; nobody else gets a reply
 *   4. the chat continues on the PC: "mirror" also sends there the answers given on the PC in that chat
 *
 * CarlEgid only makes outgoing connections: no port is opened. From a channel there is no computer access, and
 * actions that need a permission must be approved in CarlEgid.
 */

import { mark, t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { askConfirm } from "./dialog.js";

// What each channel needs (labels are translated when shown)
const CHANNELS = {
  telegram: {
    setup: mark("1. In Telegram, open @BotFather, send /newbot and copy the token it gives you. 2. Paste it here. Alternatively set the environment variable {name}."),
    secret: mark("Bot token from @BotFather"),
    options: [],
  },
  discord: {
    setup: mark("1. At discord.com/developers create an application, add a Bot and copy its token. 2. Invite the bot to a server you are in, so that you can write to it. 3. Paste the token here (or set the environment variable {name}). Only direct messages are answered."),
    secret: mark("Bot token (Developer Portal > Bot)"),
    options: [],
  },
  matrix: {
    setup: mark("1. Create a Matrix account for CarlEgid (e.g. on matrix.org) and copy its access token (Element: Settings > Help & About). 2. Write the homeserver and paste the token (or set the environment variable {name}). 3. Start a direct chat WITHOUT encryption with that account."),
    secret: mark("Access token of CarlEgid's Matrix account"),
    options: [{ name: "homeserver", label: mark("Homeserver"), placeholder: "https://matrix.org" }],
    // CN-8 2026-12-01: OAuth 2.0 device sign-in (MAS); the access token is then renewed with a refresh token
    signIn: mark("Homeservers with the Matrix Authentication Service (e.g. matrix.org) can sign in instead of pasting a token: their access tokens expire and CarlEgid renews them by itself."),
  },
  signal: {
    setup: mark("CarlEgid uses signal-cli with a number of its own: register it (signal-cli -a +NUMBER register, then verify) or link it to an account (signal-cli link -n CarlEgid), then write the number here."),
    secret: null,
    options: [{ name: "account", label: mark("CarlEgid's Signal number"), placeholder: "+391234567890" }],
  },
  email: {
    setup: mark("CarlEgid reads its own mailbox (email section of config/settings.yaml, password in {name}) and answers only mails with the subject tag, or sent to the dedicated address. Pair by sending a mail with the tag and the code in the subject."),
    secret: null,
    options: [
      { name: "subject_tag", label: mark("Subject tag"), placeholder: "[CarlEgid]" },
      { name: "alias", label: mark("Dedicated address (optional)"), placeholder: "name+carlegid@example.org" },
    ],
  },
  slack: {
    setup: mark("1. At api.slack.com/apps create an app with a bot user (scopes chat:write, im:history, im:read, channels:history, files:read, files:write) and install it. 2. Paste the Bot User OAuth Token (xoxb-...) here or set {name}. 3. Send the pairing code to the bot in a direct message. For instant messages set an app-level token (Socket Mode) in CARLEGID_SLACK_APP_TOKEN; without it CarlEgid polls."),
    secret: mark("Bot token (xoxb-...)"),
    options: [{ name: "channels", label: mark("Channel ids where tasks are read (optional)"), placeholder: "C0123456789" }],
  },
  teams: {
    setup: mark("Use your own app registration (Microsoft Entra): its tenant id, client id and a client secret (or {name}), with the Graph permission to read the conversation. Name the channel (team id and channel id) or the chat, then write the pairing code there. Optional: a Teams Workflows webhook address to post the answers."),
    secret: mark("Client secret of the app registration"),
    options: [
      { name: "tenant_id", label: mark("Tenant id"), placeholder: "00000000-0000-0000-0000-000000000000" },
      { name: "client_id", label: mark("Client id"), placeholder: "00000000-0000-0000-0000-000000000000" },
      { name: "team_id", label: mark("Team id"), placeholder: "" },
      { name: "channel_id", label: mark("Channel id"), placeholder: "19:...@thread.tacv2" },
      { name: "chat_id", label: mark("Chat id (instead of a channel)"), placeholder: "19:...@thread.v2" },
      { name: "post_url", label: mark("Workflows webhook address (optional)"), placeholder: "https://..." },
    ],
  },
  linear: {
    setup: mark("Create a Linear user for CarlEgid, then its personal API key (Settings > Security & access) and paste it here or set {name}. Pair by writing \"@carlegid\" and the code in a comment. Assign an issue to CarlEgid's user, or mention it, to start a task."),
    secret: mark("Personal API key (lin_api_...)"),
    options: [],
  },
};

const UNAVAILABLE = {
  signal_cli_missing: mark("signal-cli is not installed. Install it (see {url}), register or link a number for CarlEgid, then come back here."),
  websockets_missing: mark("The websockets Python package is missing in CarlEgid's environment."),
  msal_missing: mark("The msal Python package is missing in CarlEgid's environment: install it (pip install msal) and restart CarlEgid."),
  email_not_configured: mark("Set CarlEgid's mail account in config/settings.yaml (email section) first."),
  email_password_missing: mark("Set the email password in the environment variable {name} and restart CarlEgid."),
  email_oauth_missing: mark("Sign in the mail account first (Mail account sign-in, above)."),
};

export async function renderChannelSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Chat channels") }),
    el("p.muted", { text: t("Talk to CarlEgid from your phone through a messaging service you already use. Only your paired account is answered; from a channel CarlEgid cannot use the computer (files, programs, desktop), and actions that need a permission are refused until you approve them here. CarlEgid only makes outgoing connections: no port is opened.") }),
    section);
  const codes = new Map();
  const refresh = async () => {
    let channels;
    try { ({ channels } = await client.channels()); } catch (error) { clear(section).append(el("p.error-box", { text: error.message })); return; }
    clear(section);
    channels.forEach((status) => section.append(renderChannel(status, client, codes, refresh)));
  };
  await refresh();
}

function renderChannel(status, client, codes, refresh) {
  const info = CHANNELS[status.name] || { setup: "", secret: mark("Token"), options: [] };
  const card = el("div.memory-item");
  const badge = !status.available ? t("not available")
    : status.paired ? (status.running ? t("active") : t("paired"))
      : status.pairing_pending ? t("waiting for the code") : status.configured ? t("not paired") : t("not configured");
  card.append(el("div.memory-item-header", {}, [el("span.memory-item-name", { text: status.label }), el("span.memory-type", { text: badge })]));
  const call = async (action) => {
    try { return await action(); } catch (error) { showToast(error.message, { error: true }); return null; }
  };
  if (!status.allowed) {
    card.append(el("p.muted", { text: t("This channel is turned off in config/settings.yaml (integrations.{name}.enabled).", { name: status.name }) }));
    return card;
  }
  if (!status.available) {
    card.append(el("p.muted", { text: t(UNAVAILABLE[status.unavailable_reason] || mark("Not available on this computer."),
      { url: status.install_url || "", name: status.password_env_var || "CHATBOT_EMAIL_PASSWORD" }) }));
    return card;
  }
  const form = () => {
    const fields = info.options.map((option) => [option, el("input", {
      type: "text", placeholder: option.placeholder, value: (status.options || {})[option.name] || "", autocomplete: "off", style: "flex:1",
    })]);
    const secret = info.secret ? el("input", { type: "password", placeholder: t(info.secret), autocomplete: "off", style: "flex:1" }) : null;
    const box = el("div", {}, [el("p.muted", { text: t(info.setup, { name: status.secret_env_var || status.password_env_var || "" }) })]);
    fields.forEach(([option, input]) => box.append(el("div.form-row", {}, [el("label", { text: t(option.label), style: "min-width:10em" }), input])));
    const save = el("button.button", { text: t("Save"), onclick: async () => {
      save.disabled = true;
      const options = Object.fromEntries(fields.map(([option, input]) => [option.name, input.value.trim()]));
      const done = await call(() => client.configureChannel(status.name, secret ? secret.value.trim() || null : null, options));
      save.disabled = false;
      if (done) { showToast(t("Saved")); refresh(); }
    } });
    box.append(el("div.form-row", {}, [secret, save]));
    if (info.signIn) {
      const signIn = el("button.button.small", { text: t("Sign in with the homeserver"), onclick: async () => {
        signIn.disabled = true;
        const options = Object.fromEntries(fields.map(([option, input]) => [option.name, input.value.trim()]));
        const done = await call(() => client.configureChannel(status.name, null, { ...options, login: "oauth" }));
        signIn.disabled = false;
        if (done) refresh();
      } });
      box.append(el("p.muted", { text: t(info.signIn) }), el("div.form-row", {}, [signIn]));
    }
    return box;
  };
  if (status.login) {             // a homeserver sign-in waiting for the owner's approval in the browser
    const url = status.login.verification_uri_complete || status.login.verification_uri;
    card.append(el("p", { text: t("Open {url} and approve the sign-in with the code {code}. This page updates by itself.", { url, code: status.login.user_code }) }),
      el("div.form-row", {}, [
        el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: url }),
        el("code", { text: status.login.user_code, style: "font-size:1.4em;letter-spacing:2px" }),
      ]));
    setTimeout(() => { if (card.isConnected) refresh(); }, 5000);
  }
  if (status.login_error) card.append(el("p.error-box", { text: status.login_error }));
  if (!status.configured) {
    card.append(form());
    return card;
  }
  const account = status.account_name || status.label;
  const code = codes.get(status.name);
  if (status.paired) {
    const since = status.paired_at ? new Date(status.paired_at).toLocaleString() : "";
    card.append(el("p", { text: t("Paired with {name} ({bot}) since {date}.", { name: status.peer_name || status.label, bot: account, date: since }) }),
      el("p.muted", { text: status.running ? t("The channel is active.") : t("The channel is not running (it starts with the engine).") }));
    if (status.conversation_title) card.append(el("p.muted", { text: t("It continues the chat: {title}", { title: status.conversation_title }) }));
    const mirror = el("input", { type: "checkbox", checked: Boolean(status.mirror) });
    mirror.addEventListener("change", async () => {
      if (!(await call(() => client.bindChannel(status.name, status.conversation_id, mirror.checked)))) mirror.checked = !mirror.checked;
    });
    card.append(el("label.form-row", {}, [mirror, t("Also send there the answers given on the PC in that chat")]));
    const tasks = status.tasks || {};
    card.append(el("p.muted", { text: tasks.enabled
      ? t("Agent tasks: on (mode {mode}); every permission request is asked to you.", { mode: tasks.mode || "plan" })
      : t("Agent tasks: off (integrations.{name}.tasks in the settings).", { name: status.name }) }));
  } else if (code || status.pairing_pending) {
    card.append(el("p", { text: t("Send this code to {bot} from your own account (valid 10 minutes):", { bot: account }) }));
    if (code) {
      card.append(el("div.form-row", {}, [
        el("code", { text: code, style: "font-size:1.4em;letter-spacing:2px" }),
        el("button.button.small", { text: t("Copy"), onclick: async () => { await copyToClipboard(code); showToast(t("Code copied")); } }),
      ]));
    } else {
      card.append(el("p.muted", { text: t("A pairing code is waiting; create a new one if you no longer have it.") }));
    }
    card.append(el("button.button.small", { text: t("I sent it: refresh"), onclick: () => refresh() }));
  } else {
    card.append(el("p.muted", { text: t("Configured ({account}). Pair your account to turn the channel on.", { account }) }));
  }
  if (status.last_error) card.append(el("p.error-box", { text: status.last_error }));
  const settingsBox = el("div", { hidden: true });
  card.append(settingsBox, el("div.form-row", { style: "margin-top:8px" }, [
    el("button.button", { text: status.paired ? t("Pair another account") : t("Show a pairing code"), onclick: async () => {
      if (status.paired && !(await askConfirm(t("The account paired now will stop being answered. Continue?")))) return;
      const result = await call(() => client.pairChannel(status.name));
      if (result) { codes.set(status.name, result.code); refresh(); }
    } }),
    status.paired ? el("button.button.danger", { text: t("Unpair"), onclick: async () => {
      if (await call(() => client.unpairChannel(status.name))) { codes.delete(status.name); refresh(); }
    } }) : null,
    el("button.button.small", { text: t("Change settings"), onclick: () => {
      settingsBox.hidden = !settingsBox.hidden;
      if (!settingsBox.hidden) clear(settingsBox).append(form());
    } }),
    status.secret_source !== "env" ? el("button.button.small.danger", { text: t("Forget the settings"), onclick: async () => {
      if (!(await askConfirm(t("Unpair {channel} and forget its settings and stored credentials?", { channel: status.label }), { label: t("Forget the settings"), danger: true }))) return;
      if (await call(() => client.forgetChannel(status.name))) { codes.delete(status.name); refresh(); }
    } }) : null,
  ]));
  return card;
}
