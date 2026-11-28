// @ts-check
/**
 * "Embed" ("Incorpora") in the share dialog (artifact_share.js): OFF by default, and only for the sites the owner
 * NAMES (the owner, 2026-11-16: never "any site"; engine/assistant/artifacts/collab.py frame_ancestors). Turning the
 * switch on shows the sites box: embedding starts when at least one site is saved; removing the last site turns it off.
 * The page stays in its opaque sandbox, without the runtime bridge of the interface. Only the artifacts origin
 * (server.artifacts_port) serves it so: with that origin off the part says why and offers nothing.
 *
 *   embedSnippet(link, title)   the <iframe> to paste into another page
 *   siteList(text)              the sites typed in the box ("https://a.org, https://b.org")
 */

import { t } from "../i18n/index.js";
import { copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { artifactsOrigin } from "./artifacts_api.js";

/** The HTML attribute value escaped. @param {string} text */
const attr = (text) => String(text || "").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");

/** The <iframe> snippet of a share link. @param {string} link @param {string} title */
export function embedSnippet(link, title) {
  return `<iframe src="${attr(link)}" title="${attr(title)}" width="100%" height="600" style="border:0" `
    + `sandbox="allow-scripts allow-popups" loading="lazy" referrerpolicy="no-referrer"></iframe>`;
}

/** The sites of the box. @param {string} text */
export function siteList(text) {
  return String(text || "").split(/[\s,]+/).filter(Boolean);
}

/**
 * @param {HTMLElement} section
 * @param {{client: any, artifact: any, shared: boolean, link: string,
 *          setLink: (settings: Record<string, any>) => Promise<boolean>}} options
 */
export function renderEmbed(section, { client, artifact, shared, link, setLink }) {
  const heading = el("h3.artifact-share-heading", { text: t("Embed") });
  if (!shared) {
    section.replaceChildren(heading, el("p.muted", { text: t("Share the link first: only a shared link can be embedded in another site.") }));
    return;
  }
  if (!artifactsOrigin(client)) {
    section.replaceChildren(heading, el("p.muted", { text: t("Embedding needs the artifacts origin of CarlEgid (server.artifacts_port), which is off.") }));
    return;
  }
  const on = Boolean(artifact.embed);
  let open = on;                                   // the switch on while no site is saved yet: the box shows
  const draw = () => {
    const toggle = el(`button.artifact-switch${open ? ".on" : ""}`, { type: "button", role: "switch", "aria-checked": String(open),
      onclick: () => { if (on) setLink({ embed: false }); else { open = !open; draw(); } } },
    [el("span.artifact-switch-track", { "aria-hidden": "true" }, [el("span.artifact-switch-knob")]),
      el("span", { text: t("Allow other sites to embed it") })]);
    const parts = [heading, toggle, el("p.muted", { text: on
      ? t("The link's page can be shown inside the sites below, still sandboxed and read-only.")
      : open ? t("Name the sites that may embed it: with none, embedding stays off.")
        : t("Off: the page opens only by its link and inside CarlEgid.") })];
    if (open) {
      const origins = el("input.artifact-embed-origins", { value: (artifact.embed_origins || []).join(", "),
        placeholder: "https://blog.example.org", "aria-label": t("Sites allowed to embed it") });
      parts.push(el("label.form-field", {}, [t("Sites allowed to embed it (at least one)"), el("div.artifact-embed-row", {}, [origins,
        el("button.button.small", { type: "button", text: t("Save"),
          onclick: () => {
            const sites = siteList(origins.value);
            if (!sites.length && !on) { showToast(t("Name at least one site allowed to embed it"), { error: true }); return; }
            setLink(on ? { embed_origins: sites } : { embed: true, embed_origins: sites });
          } })])]));
    }
    if (on) {
      const snippet = el("textarea.artifact-embed-code", { readonly: true, rows: 3, "aria-label": t("Embed code"),
        onclick: (event) => event.target.select() });
      snippet.value = embedSnippet(link, artifact.title || "");
      parts.push(el("label.form-field", {}, [t("Embed code"), snippet]),
        el("div.artifact-embed-row", {}, [el("button.button.small.primary", { type: "button", text: t("Copy the embed code"),
          onclick: async () => { await copyToClipboard(snippet.value); showToast(t("Embed code copied")); } })]));
    }
    section.replaceChildren(...parts);
  };
  draw();
}
