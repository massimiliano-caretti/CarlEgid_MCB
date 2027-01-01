/**
 * Sharing an artifact (docs/ARTIFACTS.md §1, §3, §7), on the patterns of share_dialog.js. Three parts:
 *
 *   People    the accounts of this CarlEgid it is shared with, each with a role picker (viewer / commenter / editor)
 *             and Remove; "Add a person" with the role to give (artifact_share_people.js)
 *   Link      private (only the owner and the people above) or shared (whoever has the link, from this CarlEgid's
 *             accounts and the devices of the network); the link with "Copy the link", "Rotate the link" (the old one
 *             stops working) and which version it shows: always the latest, or the version open in the panel
 *   Embed     ("Incorpora", artifact_share_embed.js) only for a shared link: off by default; on, the link's page may be
 *             framed by other sites (any, or the ones named) and an <iframe> snippet to copy
 *
 * Every change goes to the engine at once (POST .../share, PUT .../link, PUT / DELETE .../members); the answer
 * carries what is now true.
 */

import { t } from "../i18n/index.js";
import { TEXTS, kindText } from "./artifact_noun.js";
import { copyToClipboard, el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { announceChange, artifactAddress, artifactsApi } from "./artifacts_api.js";
import { renderPeople } from "./artifact_share_people.js";
import { renderEmbed } from "./artifact_share_embed.js";
import { keepFocus } from "./artifact_access.js";

/** The absolute address of a share link (the engine may answer a path): on the artifacts origin when it is on. */
export function absoluteLink(client, link) {
  if (!link) return "";
  if (/^https?:\/\//.test(link)) return link;
  return link.startsWith("/") ? artifactAddress(client, link) : link;
}

/** {visibility, link} of a share answer, falling back to what was asked. */
export function readShare(answer, asked) {
  const visibility = answer?.visibility === "shared" || answer?.visibility === "private" ? answer.visibility : asked;
  return { visibility, link: answer?.share_url || answer?.url || answer?.link || "" };
}

/**
 * @param {any} client
 * @param {{id: string, title?: string, visibility?: string, share_url?: string, current_version?: number,
 *          shared_version?: number|null, embed?: boolean, embed_origins?: string[]}} artifact
 * @param {(state: {visibility: string, link: string}) => void} [onChange]
 * @param {{version?: number|null}} [options] version: the one open in the panel ("this version")
 */
export function openArtifactShareDialog(client, artifact, onChange, { version = null } = {}) {
  const { close, body, footer } = openDialog({ title: kindText(artifact, TEXTS.share) });
  let state = { visibility: artifact.visibility === "shared" ? "shared" : "private", link: artifact.share_url || "" };
  const people = el("section.artifact-share-section.people", { "aria-label": t("People") });
  const content = el("div.artifact-share");
  const embed = el("section.artifact-share-section.embed", { "aria-label": t("Embed") });
  body.append(people, content, embed);
  const thisVersion = Number(version || artifact.current_version || 1);

  const changed = () => { onChange?.(state); announceChange({ id: artifact.id }); };
  const apply = async (visibility, rotate = false) => {
    try {
      state = readShare(await artifactsApi.share(client, artifact.id, visibility, rotate), visibility);
    } catch (error) {
      showToast(error.message, { error: true });
      return;
    }
    Object.assign(artifact, { visibility: state.visibility, share_url: state.link });
    changed();
    if (rotate) showToast(t("New link created: the old one no longer works"));
    render();
  };
  const setLink = async (settings) => {
    try {
      const answer = await artifactsApi.setLink(client, artifact.id, settings);
      Object.assign(artifact, { shared_version: answer?.shared_version ?? null, embed: Boolean(answer?.embed),
        embed_origins: Array.isArray(answer?.embed_origins) ? answer.embed_origins : [] });
    } catch (error) {
      showToast(error.message, { error: true });
      return false;
    }
    changed();
    render();
    return true;
  };

  const versionChoice = () => {
    const fixed = Number(artifact.shared_version || 0);
    const option = (value, label, hint) => el("label.artifact-share-option", {}, [
      el("input", { type: "radio", name: "artifact-link-version", value: String(value), checked: (fixed || 0) === value,
        onchange: () => setLink({ shared_version: value || null }) }),
      el("span", {}, [el("strong", { text: label }), el("span.muted", { text: hint })]),
    ]);
    const shownFixed = fixed && fixed !== thisVersion
      ? option(fixed, t("Version {version}", { version: fixed }), t("The link shows this version only")) : null;
    return el("fieldset.artifact-share-choices", {}, [
      el("legend", { text: t("Which version the link shows") }),
      option(0, t("Always the latest"), t("Every new version is seen at once")),
      option(thisVersion, t("This version (v{version})", { version: thisVersion }), t("Later changes stay private until you choose")),
      shownFixed,
    ]);
  };

  const render = () => keepFocus(body.parentElement || body, draw);    // a choice keeps the focus (artifact_access.js)
  const draw = () => {
    content.replaceChildren();
    footer.replaceChildren();
    const choice = (value, label, hint) => el("label.artifact-share-option", {}, [
      el("input", { type: "radio", name: "artifact-visibility", value, checked: state.visibility === value,
        onchange: () => { if (value !== state.visibility) apply(value); } }),
      el("span", {}, [el("strong", { text: label }), el("span.muted", { text: hint })]),
    ]);
    content.append(
      el("h3.artifact-share-heading", { text: t("Link") }),
      el("p.muted", { text: t("When shared, it opens for whoever has its link, from the accounts of this CarlEgid and the devices of your network (never the Internet unless your remote access is on). When private, it opens only for you and the people above.") }),
      el("fieldset.artifact-share-choices", {}, [
        el("legend", { text: t("Who can open it") }),
        choice("private", t("Private"), t("Only you and the people above")),
        choice("shared", t("Shared"), t("Whoever has the link")),
      ]));
    footer.append(el("button.button", { text: t("Close"), onclick: close }));
    renderEmbed(embed, { client, artifact, shared: state.visibility === "shared", link: absoluteLink(client, state.link), setLink });
    if (state.visibility !== "shared") return;
    const link = absoluteLink(client, state.link);
    if (!link) {
      content.append(el("div.form-row", {}, [el("button.button.small", { text: t("Show the link"), onclick: () => apply("shared") })]));
      return;
    }
    const input = el("input", { value: link, readonly: true, onclick: (event) => event.target.select() });
    content.append(el("label.form-field", {}, [t("Link"), input]), versionChoice());
    footer.prepend(el("button.button.danger", {
      text: t("Rotate the link"),
      onclick: async () => {
        const confirmed = await confirmDialog(t("Rotate the link?"),
          t("A new link replaces this one: whoever has the old link can no longer open it."), t("Rotate the link"), true);
        if (confirmed) apply("shared", true);
      },
    }));
    footer.append(el("button.button.primary", { text: t("Copy the link"), onclick: async () => { await copyToClipboard(input.value); showToast(t("Link copied")); } }));
  };
  render();
  renderPeople(people, { client, artifact, onChanged: changed });
  return { close };
}
