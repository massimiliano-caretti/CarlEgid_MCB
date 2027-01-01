// @ts-check
/**
 * "Shared with you" (the artifacts page's third tab): another account's artifact the user opened by its share link.
 *
 *   openSharedLinkDialog(client)   a field for the link its owner gave: POST /api/artifacts/shared {link} checks it
 *                                  (still shared, that token) and keeps it in his list (signed in only), then it opens
 *   openSharedArtifact(client, item)   the page in the panel (full screen from the artifacts page), read-only: its
 *                                  title, whose it is, Open in a new tab, Remove from my list, Full screen, Close.
 *                                  The frame loads the share link itself (sandboxed like the owner's), and the runtime
 *                                  bridge gets the share token for the X-CarlEgid-Share header (artifact_bridge.js),
 *                                  so the page's capabilities answer as they do for anybody with the link
 * Its record (versions, files, source) stays the owner's: the engine answers 404 to anybody else.
 */

import { t } from "../i18n/index.js";
import { TEXTS, kindText, titleOf } from "./artifact_noun.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { KINDS, announceChange, artifactAddress, artifactsApi, kindOf, markDownloads } from "./artifacts_api.js";
import { openArtifactHost } from "./artifact_panel.js";
import { ownerLine } from "./artifact_rows.js";
import { themedSrc } from "./artifact_theme.js";

const VIEWER_EVENT = "carlegid:artifact-viewer";
const SHARED_SANDBOX = "allow-scripts";                  // another account's page: never widened (no downloads)
const SHARE_KEY = /\/a\/[A-Za-z0-9_-]+\/@([A-Za-z0-9_-]{16,200})\//;

/** The share token in a link's address ("" when there is none). @param {string} link */
export function shareTokenOf(link) {
  const found = SHARE_KEY.exec(String(link || ""));
  return found ? found[1] : "";
}

/**
 * Opens the page of a shared artifact (a row of the list, or the answer of openShared).
 * @param {any} client
 * @param {any} item
 * @param {{fullscreen?: boolean}} [options]
 */
export function openSharedArtifact(client, item, { fullscreen = false } = {}) {
  const stop = () => window.dispatchEvent?.(new CustomEvent(VIEWER_EVENT, { detail: { artifact: {} } }));
  const host = openArtifactHost({ onClose: stop });
  const kind = KINDS[kindOf(item)];
  const link = String(item.share_url || item.frame_url || item.url || "");
  // another account's page: on the artifacts origin too, but always opaque (the engine sandboxes a share link)
  const frame = el("iframe.artifact-frame", { src: markDownloads(themedSrc(artifactAddress(client, link)), SHARED_SANDBOX), sandbox: SHARED_SANDBOX, referrerpolicy: "no-referrer",
    title: kindText(item, TEXTS.titled, { title: item.title || item.id }) });
  const tool = (label, markup, onclick) => el("button.artifact-tool", { type: "button", title: label, "aria-label": label, onclick }, [icon(markup)]);
  const header = () => el("header.artifact-header", {}, [
    el("div.artifact-heading", {}, [
      el("span.artifact-kind-icon", { title: t(kind.label) }, [icon(kind.icon)]),
      el("div.artifact-heading-text", {}, [
        el("h2.artifact-title", { text: titleOf(item), title: item.title || "" }),
        el("span.artifact-subtitle", { text: `${t(kind.label)} · ${ownerLine(item)}` }),
      ]),
    ]),
    el("div.artifact-header-tools", { role: "toolbar", "aria-label": kindText(item, TEXTS.actions) }, [
      tool(t("Open in a new tab"), LUCIDE.externalLink, () => window.open(client.url(link), "_blank", "noopener,noreferrer")),
      tool(t("Save a copy"), LUCIDE.gitFork, () => import("./artifact_collab_menu.js").then((m) => m.saveCopy(client, item, shareTokenOf(link)))),
      tool(t("Remove from my list"), LUCIDE.trash2, async () => {
        try { await artifactsApi.forgetShared(client, item.id); } catch (error) { showToast(error.message, { error: true }); return; }
        showToast(t("Removed from your Showcase: the original is untouched"));
        announceChange({ id: item.id });
        host.close();
      }),
      host.docked ? tool(t("Full screen"), LUCIDE.maximize2, () => host.setFullscreen(!host.isFullscreen())) : null,
      tool(t("Close"), LUCIDE.x, () => host.close()),
    ]),
  ]);
  host.body.append(header(), el("div.artifact-stage", {}, [frame]));
  if (fullscreen) host.setFullscreen(true);
  import("./artifact_bridge.js").then(() => window.dispatchEvent(new CustomEvent(VIEWER_EVENT, { detail: {
    client, artifact: { ...item, shared_with_me: true }, frame, currentFrame: () => frame, shareToken: shareTokenOf(link) } })))
    .catch(() => {});
  return { close: host.close };
}

/**
 * The dialog "Open a shared link".
 * @param {any} client
 * @param {{onOpened?: (item: any) => void}} [options]
 */
export function openSharedLinkDialog(client, { onOpened } = {}) {
  const { close, body, footer } = openDialog(/** @type {any} */ ({ title: t("Open a shared link") }));
  const input = el("input.artifact-link-input", { type: "url", placeholder: "https://…/a/…/@…/", "aria-label": t("The shared link") });
  const problem = el("p.error-box", { hidden: true });
  const open = async () => {
    problem.hidden = true;
    try {
      const item = await artifactsApi.openShared(client, input.value);
      close();
      announceChange({ id: item?.id });
      onOpened?.(item);
    } catch (error) {
      problem.textContent = error.status === 404 ? t("This link does not open anything shared (it may have been made private or replaced).") : error.message;
      problem.hidden = false;
    }
  };
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); open(); } });
  body.append(el("p.muted", { text: t("Paste the link someone shared with you: it opens and stays in \"Shared with you\" while it is shared.") }),
    input, problem);
  footer.append(el("button.button", { type: "button", text: t("Cancel"), onclick: () => close() }),
    el("button.button.primary", { type: "button", text: t("Open"), onclick: open }));
  setTimeout(() => input.focus());
  return { close };
}
