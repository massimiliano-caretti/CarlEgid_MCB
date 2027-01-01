/**
 * Sharing a chat with a read-only link.
 *
 * The link shows questions, answers and their files to anyone on the local network
 * who has it, without signing in; it can be revoked at any time. The page opened by
 * the link is the normal interface in "shared" mode (see main.js): no composer, no sidebar.
 *
 * Options of the link (engine/storage/share_store.py): an expiry date, no attachments, no source documents.
 * Without options the link is permanent and complete, as before. The dialog also shows how many times the
 * link was opened and the list of all the user's links with one-click revoke.
 */

import { t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export const SHARED_HASH_PATTERN = /^#\/s\/([A-Za-z0-9_-]{16,64})/;

/**
 * "Make a copy" on a shared chat's page (GRK-20): a chat of the reader's own with what the link shows (the link's
 * exclusions kept, no file), opened at once; the shared chat itself is only read. A reader who is not signed in is
 * told to sign in; a revoked or expired link answers so.
 */
export function copySharedButton(client, token) {
  const button = el("button.button.small", { type: "button", text: t("Make a copy"),
    title: t("Continue this chat in a copy of your own: the shared chat does not change") });
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const copy = await client.copySharedConversation(token);
      if (copy.files_left) {                              // said before the page reloads on the copy
        showToast(t("{count} files of the shared chat were not copied", { count: copy.files_left }));
        await new Promise((resolve) => setTimeout(resolve, 2500));
      }
      location.replace(`${location.pathname}#/c/${copy.id}`);
      location.reload();
    } catch (error) {
      showToast(error.status === 401 ? t("Sign in to make a copy of this chat") : error.message, { error: true });
      button.disabled = false;
    }
  });
  return button;
}

function linkFor(token) {
  return `${location.origin}${location.pathname}#/s/${token}`;
}

function localDate(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function linkSummary(link) {
  const parts = [t("opened {count} times", { count: link.views || 0 })];
  if (link.expires_at) parts.push(link.expired ? t("expired") : t("expires {date}", { date: new Date(link.expires_at).toLocaleString() }));
  else parts.push(t("never expires"));
  if (link.exclude_attachments) parts.push(t("without attachments"));
  if (link.exclude_sources) parts.push(t("without source documents"));
  return parts.join(" · ");
}

/** Expiry and exclusions. Returns { node, value() } with value() = the options body of the link. */
function optionsEditor(link) {
  const expiry = el("input", { type: "date", value: localDate(link?.expires_at), min: localDate(new Date().toISOString()) });
  const attachments = el("input", { type: "checkbox", checked: Boolean(link?.exclude_attachments) });
  const sources = el("input", { type: "checkbox", checked: Boolean(link?.exclude_sources) });
  const node = el("div.form-grid", {}, [
    el("label.form-field", {}, [t("Expires on (empty = never)"), expiry]),
    el("label.weekday", {}, [attachments, t("Do not show the attachments (files and images)")]),
    el("label.weekday", {}, [sources, t("Do not show the source documents of the answers")]),
  ]);
  const value = () => ({
    expires_at: expiry.value ? new Date(`${expiry.value}T23:59:59`).toISOString() : null,
    exclude_attachments: attachments.checked, exclude_sources: sources.checked,
  });
  return { node, value };
}

/** The user's links (all chats), with one-click revoke. */
async function renderMyLinks(client, container, onRevoked) {
  clear(container);
  let links;
  try { ({ links } = await client.myShareLinks()); } catch (error) { container.append(el("p.error-box", { text: error.message })); return; }
  if (!links.length) { container.append(el("p.muted", { text: t("You have no shared links.") })); return; }
  for (const link of links) {
    container.append(el("div.memory-item", {}, [
      el("div", {}, [el("strong", { text: link.title || "" }), el("div.muted", { text: linkSummary(link) })]),
      el("button.button.small.danger", {
        text: t("Revoke"),
        onclick: async () => {
          try { await client.deleteShareLink(link.conversation_id); } catch (error) { showToast(error.message, { error: true }); return; }
          showToast(t("Link revoked"));
          onRevoked(link.conversation_id);
          renderMyLinks(client, container, onRevoked);
        },
      }),
    ]));
  }
}

export async function openShareDialog(client, conversation) {
  const { close, body, footer } = openDialog({ title: t("Share this chat") });
  const content = el("div");
  const mine = el("div");
  const mineSection = el("details", {}, [el("summary", { text: t("All my shared links") }), mine]);
  mineSection.addEventListener("toggle", () => { if (mineSection.open) renderMyLinks(client, mine, onRevoked); });
  body.append(
    el("p.muted", { text: t("Whoever opens the link can read this chat (questions, answers and files) without signing in, from the devices of your network. They cannot write, and they do not see your other chats.") }),
    content, mineSection,
  );
  const save = async (options) => {
    try { render((await client.createShareLink(conversation.id, options)).link); } catch (error) { showToast(error.message, { error: true }); }
  };
  const render = (link) => {
    content.replaceChildren();
    footer.replaceChildren();
    const options = optionsEditor(link);
    if (!link) {
      content.append(el("p", { text: t("This chat is not shared.") }), options.node);
      footer.append(el("button.button", { text: t("Close"), onclick: close }), el("button.button.primary", {
        text: t("Create the link"), onclick: () => save(options.value()),
      }));
      return;
    }
    const input = el("input", { value: linkFor(link.token), readonly: true, onclick: (event) => event.target.select() });
    content.append(el("label.form-field", {}, [t("Link"), input]),
      el("p.muted", { text: link.expires_at ? t("The link shows the chat as it is at the moment it is opened, until it expires or you revoke it.")
        : t("The link stays valid, and shows the chat as it is at the moment it is opened, until you revoke it.") }),
      el("p.muted", { text: linkSummary(link) }),
      options.node,
      el("div.form-row", {}, [el("button.button.small", { text: t("Update the options"), onclick: () => save(options.value()) })]));
    footer.append(
      el("button.button.danger", {
        text: t("Revoke the link"),
        onclick: async () => {
          try { await client.deleteShareLink(conversation.id); } catch (error) { showToast(error.message, { error: true }); return; }
          showToast(t("Link revoked"));
          render(null);
        },
      }),
      el("button.button.primary", { text: t("Copy the link"), onclick: async () => { await copyToClipboard(input.value); showToast(t("Link copied")); } }),
    );
  };
  const onRevoked = (conversationId) => { if (conversationId === conversation.id) render(null); };
  try {
    const status = await client.shareLink(conversation.id);
    // An engine before link options answers only { token }: the link without options
    render(status.link || (status.token ? { token: status.token } : null));
  } catch (error) {
    content.append(el("p.error-box", { text: error.message }));
  }
}
