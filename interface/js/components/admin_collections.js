// @ts-check
/**
 * PC-4.4: the admin panel's Collections tab (GET /api/admin/collections): every document collection, whoever owns
 * it, with its folders, the people it is shared with one by one and the groups with their access. "Shared with
 * groups" opens PC-4.3's own editor (documents_groups.js renderGroupSharing) in a dialog: the same rules, the same
 * routes, nothing copied. Deleting a collection and its files stay in its owner's Documents panel.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { dataTable, formatNumber } from "./admin_table.js";
import { openDialog } from "./dialog.js";

const ACCESS = { owner: mark("owning group"), write: mark("can write"), read: mark("can read") };

/** @param {any} row */
function reach(row) {
  if (!row.groups.length && !row.member_accounts) return el("span.ad-badge", { text: t("private") });
  return el("span.ad-badge.success", { text: t("shared") });
}

/** @param {HTMLElement} box @param {any} client */
export async function renderCollections(box, client) {
  let view = await client.request("/api/admin/collections");
  if (!view.available) {
    box.append(el("p.muted", { text: t("The documents feature is off on this computer: there are no collections.") }));
    return {};
  }

  const openSharing = async (/** @type {any} */ row) => {
    const { renderGroupSharing } = await import("./documents_groups.js");
    const { body } = openDialog(/** @type {any} */ ({ title: t("{name}: shared with groups", { name: row.name }),
      wide: true, onClose: () => reload() }));
    const container = el("div");
    body.append(el("p.muted", { text: t("Owned by {owner}. You can change its groups as the administrator.",
      { owner: row.owner === "owner" ? t("you") : row.owner }) }), container);
    await renderGroupSharing(client, { id: row.id, name: row.name }, container);
  };

  const table = dataTable({
    label: t("Collections"),
    empty: t("No collection yet: people make them in the Documents panel."),
    search: (row) => [row.name, row.owner, ...row.groups.map((/** @type {any} */ group) => group.name)].join(" "),
    sort: { key: "name" },
    columns: [
      { key: "name", label: t("Collection"), render: (row) => el("strong", { text: row.name }) },
      { key: "owner", label: t("Owner"), value: (row) => (row.owner === "owner" ? t("you") : row.owner) },
      { key: "folders", label: t("Folders"), numeric: true, render: (row) => formatNumber(row.folders) },
      { key: "member_accounts", label: t("People one by one"), numeric: true,
        render: (row) => formatNumber(row.member_accounts) },
      { key: "groups", label: t("Groups and access"), value: (row) => row.groups.length,
        render: (row) => row.groups.length ? el("span.ad-chips", {}, row.groups.map((/** @type {any} */ group) =>
          el(`span.ad-chip.level-${group.access}`, { text: `${group.name} · ${t(ACCESS[
            /** @type {keyof ACCESS} */ (group.access)] || group.access)}` })))
          : el("span.muted", { text: t("none") }) },
      { key: "access", label: t("Access"), value: (row) => (row.groups.length || row.member_accounts ? 1 : 0),
        render: reach },
      { key: "edit", label: "", sortable: false, render: (row) => el("button.button.small", { type: "button",
        text: t("Shared with groups..."), "aria-label": t("Change the groups of {name}", { name: row.name }),
        onclick: () => openSharing(row) }) },
    ],
  });

  async function reload() {
    view = await client.request("/api/admin/collections");
    table.update(view.collections);
  }

  box.append(el("p.muted.ad-intro", {
    text: t("Every document collection on this computer, whoever owns it. A group with Can read searches it; Can write also chooses its folders; the owning group writes and shows who looks after it.") }),
    table.node);
  table.update(view.collections);
  return { reload };
}
