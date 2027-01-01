/**
 * Settings > News sources (owner only): the public feeds the "Society & Culture" agent reads for the digests
 * (/api/society/sources, engine/domains/humanities/society/sources.py). Each source can be turned on / off or removed from the list,
 * new feeds added by name and address, the whole list exported / imported as OPML (the format of feed readers), or
 * the default outlets restored. Removing a source only edits this list.
 */

import { t } from "../i18n/index.js";
import { clear, downloadBlob, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { askConfirm } from "./dialog.js";

const BASE = "/api/society/sources";

export async function renderNewsSourcesSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("News sources") }),
    el("p.muted", { text: t("The newspapers the Society & Culture agent reads for your news digests: public feeds only, always shown with their name and a link to the original.") }),
    section);

  const run = async (work) => {
    try { render(await work()); } catch (error) { showToast(error.message, { error: true }); }
  };
  const save = (sources) => run(() => client.request(BASE, { method: "PUT", body: { sources } }));

  const exportOpml = async () => {
    try {
      const response = await client.request(`${BASE}/opml`);
      downloadBlob(await response.blob(), "carlegid_news_sources.opml");
    } catch (error) { showToast(error.message, { error: true }); }
  };

  const importOpml = () => {
    const input = el("input", { type: "file", accept: ".opml,.xml,text/x-opml,text/xml" });
    input.addEventListener("change", async () => {
      const file = input.files?.[0];
      if (!file) return;
      try {
        const result = await client.request(`${BASE}/opml`, { method: "POST", body: { opml: await file.text() } });
        showToast(t("{count} new sources imported", { count: result.added.length }));
        render(result);
      } catch (error) { showToast(error.message, { error: true }); }
    });
    input.click();
  };

  const render = (listing) => {
    clear(section);
    const sources = listing.sources || [];
    for (const source of sources) {
      const toggle = el("input", { type: "checkbox", checked: source.enabled });
      toggle.addEventListener("change", () => save(sources.map((s) => (s.id === source.id ? { ...s, enabled: toggle.checked } : s))));
      section.append(el("div.memory-item", {}, [
        el("label.checkbox-row", {}, [toggle, el("strong", { text: source.name })]),
        el("div.muted", { text: [source.url, source.local ? t("local") : "", (source.topics || []).join(", "), source.note]
          .filter(Boolean).join(" · ") }),
        el("button.button.small.danger", {
          text: t("Remove"),
          onclick: () => save(sources.filter((s) => s.id !== source.id)),
        }),
      ]));
    }
    if (!sources.length) section.append(el("p.muted", { text: t("No news source.") }));
    const name = el("input", { placeholder: t("Name (e.g. ANSA)") });
    const url = el("input", { placeholder: t("Feed address (https://.../rss)") });
    const local = el("input", { type: "checkbox" });
    section.append(el("div.form-row", { style: "margin-top:8px" }, [
      el("label.form-field", {}, [t("Name"), name]),
      el("label.form-field", {}, [t("Feed address"), url]),
      el("label.checkbox-row", {}, [local, t("Local news")]),
      el("button.button", {
        text: t("Add"),
        onclick: () => {
          if (!url.value.trim()) return;
          save([...sources, { name: name.value.trim() || url.value.trim(), url: url.value.trim(), local: local.checked }]);
        },
      }),
    ]), el("div.form-row", {}, [
      el("button.button.small", { text: t("Export OPML"), onclick: exportOpml }),
      el("button.button.small", { text: t("Import OPML"), onclick: importOpml }),
      el("button.button.small", {
        text: t("Restore the default sources"),
        onclick: async () => { if (await askConfirm(t("Replace the list with the default sources?"), { label: t("Restore the default sources") })) run(() => client.request(`${BASE}/reset`, { method: "POST" })); },
      }),
    ]));
  };

  await run(() => client.request(BASE));
}
