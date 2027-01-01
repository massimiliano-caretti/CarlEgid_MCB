// @ts-check
/**
 * The phone set-up of Settings > Users and network > Invite codes (UNS-22): the QR codes of CarlEgid's LAN address
 * (with an invite code or without), drawn by the engine (segno) and never by a web service, and the SHA-256
 * fingerprints a phone compares before trusting the certificate it is shown.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { showToast } from "./toast.js";

/** @param {string} text */
export function copyButton(text) {
  return el("button.button.small", {
    text: t("Copy"),
    onclick: () => { navigator.clipboard?.writeText(text); showToast(t("Copied")); },
  });
}

/**
 * The QR code of one address, with a choice when CarlEgid has several (Wi-Fi and cable, VPN...).
 * @param {Array<{address: string, url: string, qr_svg: string}>} links
 */
export function qrChooser(links) {
  const box = el("div.invite-qr");
  if (!links.length) return box;
  const picture = el("div.invite-qr-picture", { style: "background:#fff;display:inline-block;padding:4px;border-radius:6px;max-width:260px" });
  const address = el("code");
  const show = (/** @type {number} */ index) => {
    const link = links[index];
    picture.innerHTML = link.qr_svg;                        // SVG drawn by the engine from the address
    address.textContent = link.url;
    copy.replaceWith(copy = copyButton(link.url));
  };
  let copy = copyButton(links[0].url);
  const select = links.length > 1
    ? el("select", { "aria-label": t("Address"), onchange: () => show(Number(select?.value || 0)) },
      links.map((link, index) => el("option", { value: String(index), text: link.address })))
    : null;
  if (select) box.append(el("label.form-field", {}, [t("Address"), select]));
  box.append(picture, el("div.form-row", {}, [address, copy]));
  show(0);
  return box;
}

/** @param {{server: string | null, authority: string | null}} fingerprints */
function fingerprintRows(fingerprints) {
  const rows = [];
  for (const [kind, label] of /** @type {Array<["server" | "authority", string]>} */ ([
    ["server", t("Certificate of this computer")], ["authority", t("CarlEgid's local authority")]])) {
    const value = fingerprints[kind];
    if (!value) continue;
    rows.push(el("div.invite-fingerprint", {}, [
      el("span.muted", { text: `${label} (SHA-256)` }),
      el("code", { text: value, style: "display:block;word-break:break-all;font-size:0.85em" }),
    ]));
  }
  return rows;
}

/**
 * The phone set-up card: the LAN state, the QR code of the address without a code, the fingerprints.
 * @param {any} lan @param {any} client
 */
export function phoneSetup(lan, client) {
  const card = el("div.memory-item.invite-phone");
  card.append(el("h4", { text: t("Phone set-up") }));
  if (!lan.lan_access) {
    card.append(el("p.muted", { text: t("Network access is off: phones cannot reach CarlEgid yet. Set server.lan_access: true in config/settings.yaml and restart CarlEgid; codes made now keep working.") }));
    return card;
  }
  if (!lan.addresses.length) {
    card.append(el("p.muted", { text: t("No network address found for this computer: connect it to the network first.") }));
    return card;
  }
  const qr = el("div");
  /** @param {"page" | "authority"} target */
  const showQr = async (target) => {
    try { qr.replaceChildren(qrChooser((await client.request("/api/invites/qr", { method: "POST", body: { target } })).links)); }
    catch (error) { showToast(error.message, { error: true }); }
  };
  card.append(
    el("p.muted", { text: t("Scan with the phone's camera to open CarlEgid on the local network. A new code shows its own QR code, which fills the code in for the person.") }),
    el("div.form-row", {}, [
      el("button.button.small", { onclick: () => showQr("page") }, [icon(ICONS.plus), t("Show the QR code of the address")]),
      lan.https && lan.authority
        ? el("button.button.small", { title: t("Installed once on the phone, it ends the certificate warnings for good"), onclick: () => showQr("authority") },
          [icon(ICONS.plus), t("QR code of CarlEgid's local authority")])
        : null,
    ]),
    qr);
  if (lan.https) {
    card.append(el("p.muted", { text: t("If the phone warns about the certificate, open its details and check that the SHA-256 fingerprint is this one before going on:") }),
      ...fingerprintRows(lan.fingerprints || {}));
  }
  return card;
}
