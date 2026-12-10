/**
 * Remote folder of the chat (a section of the Code project dialog, owner only; engine/coding/remote):
 *   - shows the ssh://user@host/path the chat works on, or that it works on this computer
 *   - binds the chat to a folder of an allowed host (the selector lists remote_workspace.hosts), or moves it to
 *     another one (the handoff: history kept, a note in the chat)
 *   - an unknown host shows its key's fingerprint: bound only after the owner accepts exactly that key
 *   - what runs its commands there: the remote sandbox found on the host (remote_isolation_settings.js)
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { isolationText } from "./remote_isolation_settings.js";
import { showToast } from "./toast.js";

// The engine calls of the remote folder (only this section uses them: engine/api/routes/chat/remote_workspace.py)
const remoteApi = {
  hosts: (client) => client.request("/api/remote/hosts"),
  state: (client, id) => client.request(`/api/conversations/${id}/remote`),
  bind: (client, id, url, acceptHostKey = "", move = false) => client.request(
    `/api/conversations/${id}/remote${move ? "/move" : ""}`, { method: "POST", body: { url, accept_host_key: acceptHostKey } }),
  unbind: (client, id) => client.request(`/api/conversations/${id}/remote`, { method: "DELETE" }),
};

/**
 * @param {any} client EngineClient
 * @param {HTMLElement} section
 * @param {Function} ensureConversation creates the chat if it does not exist yet (returns the id)
 * @param {Function} onChange called with the new state after a bind / move / unbind
 */
export async function renderRemoteWorkspace(client, section, ensureConversation, onChange) {
  const conversationId = appState.get("currentConversationId");
  section.replaceChildren(el("p.muted", { text: t("Loading...") }));
  let state = { url: "" };
  let hosts = [];
  try {
    [state, { hosts }] = await Promise.all([
      conversationId ? remoteApi.state(client, conversationId) : Promise.resolve({ url: "" }), remoteApi.hosts(client)]);
  } catch (error) {
    section.replaceChildren(el("p.muted", { text: error.message }));
    return;
  }
  const allowed = hosts.filter((host) => host.allowed);
  const rerender = (next) => { onChange(next); renderRemoteWorkspace(client, section, ensureConversation, onChange); };
  const current = state.url
    ? el("p", { text: t("This chat works on {url}: its file tools and commands run there, under this chat's permission rules.", { url: state.url }) })
    : el("p.muted", { text: t("This chat works on this computer.") });
  if (state.url && state.isolation) {
    const sandbox = isolationText(state.isolation);
    current.append(el("br"), el("span", { "aria-hidden": "true", text: `${sandbox.icon} ` }),
      el("span.muted", { text: sandbox.text }));
  }
  if (!allowed.length) {
    section.replaceChildren(current, el("p.muted", { text: t("No SSH host allowed yet: add one to remote_workspace.hosts in the settings.") }));
    return;
  }
  const host = el("select", {}, allowed.map((row) => el("option", { value: row.name, text: row.name })));
  const folder = el("input", { placeholder: t("Remote folder, e.g. /home/me/project"), value: state.root || "" });
  const bind = async (acceptHostKey = "") => {
    const path = folder.value.trim();
    if (!path.startsWith("/")) { showToast(t("Remote folder, e.g. /home/me/project"), { error: true }); return; }
    try {
      const id = await ensureConversation();
      const next = await remoteApi.bind(client, id, `ssh://${host.value}${path}`, acceptHostKey, Boolean(state.url));
      if (next.host_key && !next.url) {
        const message = t("The host {host} is not known yet. Its key's fingerprint is {fingerprint}: compare it with the server's own before accepting it.",
          { host: host.value, fingerprint: next.host_key.fingerprint });
        const accepted = await confirmDialog(t("Unknown host"), message, t("Accept this key"));
        if (accepted) await bind(next.host_key.fingerprint);
        return;
      }
      showToast(t("Remote folder bound"));
      rerender(next);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  const unbind = state.url ? el("button.button", {
    text: t("Work on this computer"),
    onclick: async () => {
      try { rerender(await remoteApi.unbind(client, conversationId)); showToast(t("The chat works on this computer again")); }
      catch (error) { showToast(error.message, { error: true }); }
    },
  }) : null;
  section.replaceChildren(
    current,
    el("label.form-field", {}, [t("Host"), host]),
    el("label.form-field", {}, [t("Folder"), folder]),
    el("div", {}, [
      el("button.button", { text: state.url ? t("Move the chat here") : t("Bind the chat"), onclick: () => bind() }),
      unbind,
    ].filter(Boolean)),
  );
}
