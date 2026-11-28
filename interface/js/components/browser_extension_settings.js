/**
 * Settings > Integrations: pairing of the browser extension "Explain with CarlEgid"
 * (integrations/browser-carlegid). A token is generated here and pasted in the options
 * of the extension; it is shown only once (the engine keeps only its hash).
 * The interface language is reported to the engine: the extension answers in it by default.
 */

import { currentLanguage, t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { askConfirm } from "./dialog.js";

const BASE = "/api/integrations/browser-extension";

export async function renderBrowserExtensionSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Integrations") }),
    el("p.muted", { text: t("Browser extension \"Explain with CarlEgid\": select text, a link or an image on any page and ask CarlEgid about it. It sends only what you select. Install it with scripts/install/install_browser_extension.sh, then paste the token below in its options.") }),
    section);

  const showToken = (token) => {
    const field = el("input", { type: "text", readonly: true, value: token, style: "width:100%;font-family:monospace" });
    section.append(el("div.form-row", {}, [
      field,
      el("button.button.small", { text: t("Copy"), onclick: async () => {
        await copyToClipboard(token);
        showToast(t("Token copied: paste it in the options of the extension"));
      } }),
    ]), el("p.muted", { text: t("The token is shown only now: paste it in the options of the extension.") }));
    field.select();
  };

  const refresh = async (newToken = null) => {
    clear(section);
    let status;
    try { status = await client.request(BASE); } catch (error) { section.append(el("p.error-box", { text: error.message })); return; }
    if (!status.enabled) section.append(el("p.muted", { text: t("The browser extension is turned off in config/settings.yaml (integrations.browser_extension.enabled).") }));
    if (status.paired) {
      // Keep the default answer language of the extension in line with this interface
      if (status.language !== currentLanguage()) {
        client.request(`${BASE}/language`, { method: "PUT", body: { language: currentLanguage() } }).catch(() => {});
      }
      const used = status.last_used ? t("last used {date}", { date: new Date(status.last_used).toLocaleString() }) : t("never used yet");
      section.append(el("p", { text: t("Extension paired ({used}).", { used }) }));
    } else {
      section.append(el("p.muted", { text: t("No extension paired.") }));
    }
    if (newToken) showToken(newToken);
    section.append(el("div.form-row", { style: "margin-top:8px" }, [
      el("button.button", { text: status.paired ? t("Generate a new token") : t("Generate a token"), onclick: async () => {
        if (status.paired && !(await askConfirm(t("The extension that uses the current token will stop working until you paste the new one. Continue?")))) return;
        try {
          const { token } = await client.request(`${BASE}/token`, { method: "POST", body: { language: currentLanguage() } });
          refresh(token);
        } catch (error) { showToast(error.message, { error: true }); }
      } }),
      status.paired ? el("button.button.danger", { text: t("Unpair"), onclick: async () => {
        try { await client.request(`${BASE}/token`, { method: "DELETE" }); refresh(); }
        catch (error) { showToast(error.message, { error: true }); }
      } }) : null,
    ]));
  };
  await refresh();

  const browsing = el("div");
  body.append(browsing);
  await renderBrowsingMemory(browsing, client);
}

/**
 * Browsing memory (opt-in per user, offered only when integrations.browser_extension.browsing_memory is on): the
 * pages asked about with their text are kept in the user's "Browsing" document collection. The kept pages are
 * listed even when it is off, so they can always be removed.
 */
async function renderBrowsingMemory(section, client) {
  const refresh = async () => {
    clear(section);
    let status;
    try { status = await client.request(`${BASE}/browsing`); } catch (error) { section.append(el("p.error-box", { text: error.message })); return; }
    if (!status.offered && !status.entries.length) return;
    section.append(el("h4", { text: t("Browsing memory") }));
    if (status.offered) {
      const toggle = el("input", { type: "checkbox", checked: Boolean(status.enabled) });
      toggle.addEventListener("change", async () => {
        try {
          await client.request(`${BASE}/browsing`, { method: "PUT", body: { enabled: toggle.checked } });
        } catch (error) {
          toggle.checked = !toggle.checked;
          showToast(error.message, { error: true });
        }
      });
      section.append(el("label.form-row", {}, [toggle, t("Keep the pages I ask about from the browser, to find them again later")]),
        el("p.muted", { text: t("When it is on, every page you send with its text is kept with its date in your \"Browsing\" document collection, searchable later (\"the article about X I read last week\"). Only you can see it. Turning it off stops the saving; the pages already kept stay until you remove them.") }));
    } else {
      section.append(el("p.muted", { text: t("The Browsing memory is turned off in config/settings.yaml (integrations.browser_extension.browsing_memory): no new page is kept.") }));
    }
    if (!status.entries.length) return;
    const list = el("div.memory-list");
    for (const entry of status.entries) {
      list.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: entry.title || entry.url, title: entry.url }),
          el("span.memory-type", { text: entry.read_at }),
          el("div.memory-item-actions", {}, [
            el("button.button.small.danger", { text: t("Remove"), onclick: async () => {
              try { await client.request(`${BASE}/browsing/${encodeURIComponent(entry.id)}`, { method: "DELETE" }); refresh(); }
              catch (error) { showToast(error.message, { error: true }); }
            } }),
          ]),
        ]),
      ]));
    }
    section.append(list);
  };
  await refresh();
}
