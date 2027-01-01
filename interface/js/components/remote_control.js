/**
 * The "R" button of the chat bar (remote control through Telegram), next to the P button; also /remote.
 * Grey R = off, green R = on (the paired Telegram account talks to CarlEgid), amber R = on but with an error.
 *
 * The first time (no bot or no paired account) a click opens the setup:
 *   1. @BotFather: /newbot, then the bot token and, optionally, your own Telegram @username (only it may pair);
 *   2. a one-time code: open the bot from the link (or send the code) from your own Telegram account;
 *   3. paired: the remote control is on.
 * Once paired a click switches it on or off (PUT /api/channels/telegram/active): off keeps the pairing, nothing is
 * read or answered, and the messages sent meanwhile are skipped when it comes back on. Right-click (or long press)
 * opens the setup / status. Owner only: the engine refuses network users, and the button is then hidden.
 * Replica (on by default): the Telegram chat follows the chat used on the PC live (question, one status message with
 * the steps, the answer with its files); writing from Telegram continues that chat.
 * The same safety rules as every chat channel: no computer access from Telegram, permissions approved here.
 */

import { featureOn } from "../state/features.js";
import { appState } from "../state/app_state.js";
import { t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const CHANNEL = "telegram";
const POLL_MS = 60_000;
const PAIRING_POLL_MS = 3_000;
const LONG_PRESS_MS = 600;

/** The Telegram status among the channels (null when the engine does not offer it). */
export async function remoteControlStatus(client) {
  const { channels } = await client.channels();
  return (channels || []).find((channel) => channel.name === CHANNEL) || null;
}

/** "on" | "off" | "error" | "setup" (not configured or not paired yet). */
export function remoteControlMode(status) {
  if (!status || !status.paired) return "setup";
  if (!status.enabled) return "off";
  return status.running && !status.last_error ? "on" : "error";
}

export class RemoteControlSwitch {
  /** @param {{ client: any }} options */
  constructor({ client }) {
    this.client = client;
    this.status = null;
    this.busy = false;
    this.element = el("button.remote-switch.off", { type: "button", hidden: true, text: "R" });
    this.element.addEventListener("click", () => {
      if (this.pressedLong) { this.pressedLong = false; return; }
      this.toggle();
    });
    this.element.addEventListener("contextmenu", (event) => { event.preventDefault(); this.openSetup(); });
    this.element.addEventListener("pointerdown", () => {
      this.pressedLong = false;
      this.pressTimer = setTimeout(() => { this.pressedLong = true; this.openSetup(); }, LONG_PRESS_MS);
    });
    for (const name of ["pointerup", "pointerleave", "pointercancel"]) {
      this.element.addEventListener(name, () => clearTimeout(this.pressTimer));
    }
    this.refresh();
    appState.on("config", () => this.refresh());   // the profile's features arrive with the configuration (I217)
    setInterval(() => { if (!document.hidden && !this.busy) this.refresh(); }, POLL_MS);
  }

  render(status) {
    this.status = status;
    const mode = remoteControlMode(status);
    this.element.hidden = !status || !status.allowed;
    for (const name of ["on", "off", "error"]) this.element.classList.toggle(name, mode === name || (name === "off" && mode === "setup"));
    this.element.classList.toggle("busy", this.busy);
    this.element.title = {
      on: t("Remote control on: your Telegram account talks to CarlEgid. Click to switch it off (right-click: settings)"),
      off: t("Remote control off: click to switch it on (right-click: settings)"),
      error: t("Remote control on, but Telegram reports an error: right-click for the details"),
      setup: t("Remote control through Telegram: click to set it up"),
    }[mode];
    this.element.setAttribute("aria-pressed", String(mode === "on" || mode === "error"));
    this.element.setAttribute("aria-label", t("Remote control on / off"));
  }

  async refresh() {
    const config = appState.get("config");
    if (!config) return;                     // asked again when the configuration arrives (constructor)
    if (!featureOn(config, "channels")) {   // not in this profile (I217)
      this.element.hidden = true;
      return;
    }
    try {
      this.render(await remoteControlStatus(this.client));
    } catch {
      this.element.hidden = true;            // network user or engine unreachable
    }
  }

  async toggle() {
    if (this.busy) return;
    if (remoteControlMode(this.status) === "setup") { this.openSetup(); return; }
    const turnOn = !this.status.enabled;
    this.busy = true;
    this.render(this.status);
    try {
      const status = await this.client.setChannelActive(CHANNEL, turnOn);
      this.busy = false;
      this.render(status);
      showToast(turnOn ? t("Remote control on") : t("Remote control off"));
    } catch (error) {
      this.busy = false;
      showToast(error.message, { error: true });
      this.refresh();
    }
  }

  openSetup() {
    openRemoteControlSetup(this.client, () => this.refresh());
  }
}

/**
 * The setup / status dialog: the step it shows follows the state (token -> pairing code -> paired).
 * onChange is called after every change (the R button redraws itself).
 */
export function openRemoteControlSetup(client, onChange = () => {}) {
  let pairingTimer = null;
  let code = null;
  const { body, footer, close } = openDialog({
    title: t("Remote control (Telegram)"),
    onClose: () => { clearInterval(pairingTimer); onChange(); },
  });
  const call = async (action) => {
    try { return await action(); } catch (error) { showToast(error.message, { error: true }); return null; }
  };

  const draw = async (forceStep = null) => {
    clearInterval(pairingTimer);
    let status;
    try { status = await remoteControlStatus(client); } catch (error) {
      clear(body).append(el("p.error-box", { text: error.message }));
      clear(footer).append(el("button.button", { text: t("Close"), onclick: () => close() }));
      return;
    }
    clear(body);
    clear(footer);
    if (!status || !status.allowed) {
      body.append(el("p.muted", { text: t("The Telegram channel is turned off in config/settings.yaml (integrations.telegram.enabled).") }));
      footer.append(el("button.button", { text: t("Close"), onclick: () => close() }));
      return;
    }
    const step = forceStep || (!status.configured ? "token" : status.paired ? "paired" : "pair");
    body.append(el("p.muted", { text: t("Control CarlEgid from your phone through a Telegram bot of your own. Only your account is answered; from Telegram CarlEgid cannot use the computer, and actions that need a permission wait for your approval here.") }));
    if (step === "token") drawToken(status);
    else if (step === "pair") await drawPairing(status);
    else drawPaired(status);
    if (status.last_error) body.append(el("p.error-box", { text: status.last_error }));
  };

  // Step 1: the bot of @BotFather and, optionally, the owner's @username
  const drawToken = (status) => {
    body.append(el("h3", { text: t("1. Create your bot") }),
      el("ol", {}, [
        el("li", {}, [t("In Telegram open @BotFather and send /newbot."), " ",
          el("a", { href: "https://t.me/BotFather", target: "_blank", rel: "noopener", text: "t.me/BotFather" })]),
        el("li", { text: t("Choose a name and a username ending in \"bot\" (e.g. my_carlegid_bot).") }),
        el("li", { text: t("BotFather answers with a token like 123456789:AA...: copy it here.") }),
      ]));
    const token = el("input", { type: "password", autocomplete: "off", placeholder: t("Bot token from @BotFather"), style: "flex:1" });
    const username = el("input", { type: "text", autocomplete: "off", placeholder: "@username", value: status.expected_username ? `@${status.expected_username}` : "", style: "flex:1" });
    body.append(el("div.form-row", {}, [el("label", { text: t("Bot token"), style: "min-width:11em" }), token]),
      el("div.form-row", {}, [el("label", { text: t("Your Telegram username"), style: "min-width:11em" }), username]),
      el("p.muted", { text: t("Optional: with your username, only your account can pair, even if somebody else finds the bot. Leave it empty if your account has no username.") }));
    if (status.secret_source === "env") {
      body.append(el("p.muted", { text: t("The token comes from the environment variable {name}.", { name: status.secret_env_var || "" }) }));
    }
    const next = el("button.button.primary", { text: t("Next"), onclick: async () => {
      next.disabled = true;
      const options = { username: username.value.trim() };
      const done = await call(() => client.configureChannel(CHANNEL, token.value.trim() || null, options));
      next.disabled = false;
      if (!done) return;
      showToast(t("Bot connected: {bot}", { bot: done.account_name || "Telegram" }));
      // A new token means a new bot (pair again); only the username changed keeps the account paired now
      code = null;
      draw(done.paired ? null : "pair");
    } });
    footer.append(status.configured ? el("button.button", { text: t("Back"), onclick: () => draw() }) : null,
      el("button.button", { text: t("Cancel"), onclick: () => close() }), next);
  };

  // Step 2: the one-time code, sent from the owner's own Telegram account
  const drawPairing = async (status) => {
    if (!code) {
      const result = await call(() => client.pairChannel(CHANNEL));
      if (!result) { footer.append(el("button.button", { text: t("Close"), onclick: () => close() })); return; }
      code = result.code;
      onChange();
    }
    const bot = status.bot_username || "";
    const link = bot ? `https://t.me/${encodeURIComponent(bot)}?start=${encodeURIComponent(code.replace(/[^A-Z0-9]/gi, ""))}` : "";
    body.append(el("h3", { text: t("2. Connect your Telegram account") }),
      el("p", { text: bot ? t("From your own Telegram account open @{bot} and press Start, or send it this code (valid 10 minutes):", { bot })
        : t("Send this code to your bot from your own Telegram account (valid 10 minutes):") }),
      el("div.form-row", {}, [
        el("code", { text: code, style: "font-size:1.4em;letter-spacing:2px" }),
        el("button.button.small", { text: t("Copy"), onclick: async () => { await copyToClipboard(code); showToast(t("Code copied")); } }),
        link ? el("a.button.small", { href: link, target: "_blank", rel: "noopener", text: t("Open the bot") }) : null,
      ]));
    if (status.expected_username) body.append(el("p.muted", { text: t("Only @{name} can pair.", { name: status.expected_username }) }));
    body.append(el("p.muted", { text: t("Waiting for the code…") }));
    footer.append(el("button.button", { text: t("Change bot or username"), onclick: () => draw("token") }),
      el("button.button", { text: t("New code"), onclick: () => { code = null; draw("pair"); } }),
      el("button.button", { text: t("Cancel"), onclick: () => close() }));
    pairingTimer = setInterval(async () => {
      let now;
      try { now = await remoteControlStatus(client); } catch { return; }
      if (now?.paired) {
        clearInterval(pairingTimer);
        code = null;
        showToast(t("Remote control on"));
        onChange();
        draw();
      }
    }, PAIRING_POLL_MS);
  };

  // Step 3: paired: on / off, pair again, unpair
  const drawPaired = (status) => {
    const mode = remoteControlMode(status);
    const since = status.paired_at ? new Date(status.paired_at).toLocaleString() : "";
    body.append(el("h3", { text: mode === "off" ? t("Remote control off") : t("Remote control on") }),
      el("p", { text: t("Paired with {name} ({bot}) since {date}.", { name: status.peer_name || "Telegram", bot: status.account_name || "Telegram", date: since }) }));
    if (status.conversation_title) body.append(el("p.muted", { text: t("It continues the chat: {title}", { title: status.conversation_title }) }));
    // Live replica: the Telegram chat follows the chat used on the PC (question, steps, answer)
    const follow = el("input", { type: "checkbox", checked: Boolean(status.follow_pc) });
    follow.addEventListener("change", async () => {
      if (!(await call(() => client.setChannelFollow(CHANNEL, follow.checked)))) follow.checked = !follow.checked;
    });
    body.append(el("label.form-row", {}, [follow, t("Replica of the PC chat: Telegram shows live what you write here, the steps and the answers, and follows the chat you use")]));
    const toggle = el("button.button.primary", { text: mode === "off" ? t("Switch on") : t("Switch off"), onclick: async () => {
      toggle.disabled = true;
      const done = await call(() => client.setChannelActive(CHANNEL, mode === "off"));
      toggle.disabled = false;
      if (done) { showToast(done.enabled ? t("Remote control on") : t("Remote control off")); onChange(); draw(); }
    } });
    footer.append(
      el("button.button.danger", { text: t("Unpair"), onclick: async () => {
        if (!window.confirm(t("The account paired now will stop being answered. Continue?"))) return;
        if (await call(() => client.unpairChannel(CHANNEL))) { onChange(); draw(); }
      } }),
      el("button.button", { text: t("Pair another account"), onclick: () => {
        if (!window.confirm(t("The account paired now will stop being answered. Continue?"))) return;
        code = null;
        draw("pair");
      } }),
      el("button.button", { text: t("Change bot or username"), onclick: () => draw("token") }),
      toggle);
  };

  draw();
}
