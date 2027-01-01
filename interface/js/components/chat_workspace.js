/**
 * Where the chat works (engine/api/routes/chat/workspace.py, owner only):
 *
 *   "/add-dir [path]"  extra working folders of the chat: the same checks as opening a project, and inside a turn
 *                      the same permission rules as the open project (engine/coding/workspace/added_folders.py)
 *   "/worktree"        run the chat in an isolated git worktree (engine/coding/workspace/chat_worktree.py): start, see the
 *                      files changed in the copy, merge them into the project or discard the copy. Both merge and
 *                      discard are asked first; a discarded copy goes to the trash, the project is never touched.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

function fail(error) {
  showToast(error?.message || String(error), { error: true });
}

/** "/add-dir": adds `path` when given, then shows the chat's added folders (remove, add another). */
export async function openAddedFolders(client, conversationId, path = "") {
  if (!conversationId) return;
  let state;
  try {
    state = path ? await client.addChatFolder(conversationId, path) : await client.chatFolders(conversationId);
    if (path) showToast(t("Folder added to the chat"));
  } catch (error) {
    fail(error);
    if (path) return;
  }
  const { body, footer } = openDialog({ title: t("Folders of the chat") });
  const list = el("ul.plain-list");
  const input = el("input", { type: "text", placeholder: t("Folder path, e.g. ~/data/project") });
  const render = (current) => {
    list.replaceChildren(...(current.folders || []).map((folder) => el("li", {}, [
      el("code", { text: folder }), " ",
      el("button.button.small", { text: t("Remove"), title: t("Remove from the chat (the folder is not touched)"),
        onclick: async () => {
          try { render(await client.removeChatFolder(conversationId, folder)); } catch (error) { fail(error); }
        } }),
    ])));
    if (!(current.folders || []).length) list.append(el("li.muted", { text: t("No added folder") }));
  };
  body.append(
    el("p.muted", { text: t("Extra folders this chat can work on, besides the open project. Each one gets the same checks and permission rules as the project; a path outside all of them is still asked or refused.") }),
    state?.main ? el("p", {}, [t("Open project:"), " ", el("code", { text: state.main })]) : el("p.muted", { text: t("No project open") }),
    list,
    input,
  );
  render(state || { folders: [] });
  footer.append(el("button.button.primary", { text: t("Add"), onclick: async () => {
    const value = input.value.trim();
    if (!value) return;
    try { render(await client.addChatFolder(conversationId, value)); input.value = ""; } catch (error) { fail(error); }
  } }));
}

function changeList(state) {
  const changes = state.changes || [];
  if (!changes.length) return el("p.muted", { text: t("No file changed in the worktree yet") });
  return el("ul.plain-list", {}, changes.map((change) => el("li", {}, [
    el("span.muted", { text: `${t(change.status)} ` }), el("code", { text: change.path }),
  ])));
}

/** "/worktree": the state of the chat's isolated worktree, with Start / Merge / Discard. */
export async function openWorktreeDialog(client, conversationId) {
  if (!conversationId) return;
  let state;
  try { state = await client.worktreeState(conversationId); } catch (error) { fail(error); return; }
  const { body, footer, close } = openDialog({ title: t("Isolated worktree") });
  const reopen = () => { close(); openWorktreeDialog(client, conversationId); };
  if (!state.active) {
    body.append(el("p", { text: t("Run this chat in an isolated copy of the project (a git worktree on a new branch). Your folder is not touched until you merge; you can discard the copy at the end.") }));
    if (!state.main) body.append(el("p.muted", { text: t("Open a code folder in this chat first") }));
    footer.append(el("button.button.primary", { text: t("Start"), disabled: !state.main, onclick: async () => {
      try { await client.startWorktree(conversationId); showToast(t("The chat now works in an isolated worktree")); reopen(); } catch (error) { fail(error); }
    } }));
    return;
  }
  body.append(
    el("p", {}, [t("Project:"), " ", el("code", { text: state.source })]),
    el("p", {}, [t("Worktree:"), " ", el("code", { text: state.path }), state.branch ? ` (${state.branch})` : ""]),
    el("h3", { text: t("Files changed ({count})", { count: state.change_count || 0 }) }),
    changeList(state),
  );
  const files = (state.changes || []).map((change) => `${t(change.status)}: ${change.path}`).join("\n");
  const merge = async (closeAfter) => {
    const ok = await confirmDialog(t("Merge into the project"),
      t("These files will be written into {folder} (a restore point is made; files you changed there meanwhile stop the merge):\n\n{files}",
        { folder: state.source, files: files || t("No file changed in the worktree yet") }), t("Merge"));
    if (!ok) return;
    try {
      const result = await client.mergeWorktree(conversationId, closeAfter);
      showToast(t("{count} files merged", { count: (result.written || []).length }));
      if (result.branch_kept) showToast(t("Branch kept (it has commits): {branch}", { branch: result.branch_kept }));
      reopen();
    } catch (error) { fail(error); }
  };
  footer.append(
    el("button.button.danger", { text: t("Discard"), onclick: async () => {
      const ok = await confirmDialog(t("Discard the worktree"),
        t("The worktree and its {count} changed files go to the trash (restorable); your project folder is not touched.",
          { count: state.change_count || 0 }), t("Discard"), true);
      if (!ok) return;
      try {
        const result = await client.discardWorktree(conversationId);
        showToast(t("Worktree discarded"));
        if (result.branch_kept) showToast(t("Branch kept (it has commits): {branch}", { branch: result.branch_kept }));
        reopen();
      } catch (error) { fail(error); }
    } }),
    el("button.button", { text: t("Merge and close"), disabled: !state.change_count, onclick: () => merge(true) }),
    el("button.button.primary", { text: t("Merge"), disabled: !state.change_count, onclick: () => merge(false) }),
  );
}
