/**
 * Settings > Remote access (owner only): CarlEgid on the phone from anywhere through a private VPN
 * (Tailscale or WireGuard), without opening ports.
 *
 * CarlEgid only detects the VPN and shows the address to open on the phone; the setup commands are the user's
 * (sudo is never run by CarlEgid) and can be added to "To do for you". Devices reached through the VPN sign in
 * as today and, without an admin account, get no access to the computer.
 */

import { t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

export async function renderRemoteAccess(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Remote access") }),
    el("p.muted", { text: t("Use CarlEgid from your phone anywhere through a private VPN (Tailscale or WireGuard): no port is opened on the Internet. Devices still sign in and get no access to the computer unless they use an admin account.") }),
    section);
  const refresh = async () => {
    let info;
    try { info = await client.remoteAccess(); } catch (error) { clear(section).append(el("p.error-box", { text: error.message })); return; }
    clear(section);
    const tailscale = info.tailscale || {};
    const wireguard = info.wireguard || {};
    const facts = [
      tailscale.installed ? (tailscale.running ? t("Tailscale: connected ({ips})", { ips: (tailscale.ips || []).join(", ") }) : t("Tailscale: installed, not connected"))
        : t("Tailscale: not installed"),
      wireguard.running ? t("WireGuard: active ({names})", { names: Object.keys(wireguard.interfaces || {}).join(", ") })
        : wireguard.installed ? t("WireGuard: installed, no interface up") : null,
    ].filter(Boolean);
    facts.forEach((fact) => section.append(el("p", { text: fact })));
    if ((info.urls || []).length) {
      section.append(el("p", { text: t("Open this address on the phone (connected to the same VPN) and sign in:") }));
      info.urls.forEach((url) => section.append(el("div.form-row", {}, [
        el("code", { text: url }),
        el("button.button.small", { text: t("Copy"), onclick: async () => { await copyToClipboard(url); showToast(t("Address copied")); } }),
      ])));
      if (info.https) section.append(el("p.muted", { text: t("The certificate is self-signed: accept it on the phone the first time.") }));
    }
    const steps = info.steps || [];
    if (steps.length) {
      section.append(el("p", { text: t("Still to do (CarlEgid never runs these commands):") }));
      steps.forEach((step) => section.append(el("div.memory-item", {}, [
        el("div.memory-item-name", { text: t(step.title) }),
        el("div.memory-item-description", { text: t(step.why) }),
        step.command ? el("pre", {}, [el("code", { text: step.command })]) : null,
        step.url ? el("a", { href: step.url, target: "_blank", rel: "noopener noreferrer", text: step.url }) : null,
      ])));
      section.append(el("div.form-row", {}, [
        el("button.button", { text: t("Add to my to-do list"), onclick: async () => {
          try { await client.addRemoteAccessActions(); showToast(t("Added to your to-do list")); } catch (error) { showToast(error.message, { error: true }); }
        } }),
        el("button.button.small", { text: t("Check again"), onclick: () => refresh() }),
      ]));
    }
  };
  await refresh();
}
