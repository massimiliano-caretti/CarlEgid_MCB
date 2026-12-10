/**
 * PC-4.3: a document collection shared with groups (Documents panel > a collection > Edit).
 *
 *  - renderGroupSharing: "Shared with groups" — how many people the collection reaches in all (a live number), its
 *    owning group, then one row per group with No access / Read / Write (real radio buttons: arrows move, Space
 *    picks) and a live badge of the people that grant reaches (and of the ones their groups' limit keeps out). Every
 *    change applies at once, like the per-person sharing above it; before opening the collection to more people the
 *    sensitive-data check runs (beforeShare).
 *  - openCollectionFolders: for an account whose group may write a collection someone else owns, its folders
 *    (chosen among its owner's) and their update.
 * Its strings are in the "collection_groups" page catalog and its look in css/documents_groups.css, both loaded on
 * first use (nothing of it at start-up). Engine: engine/api/routes/knowledge/collection_groups.py.
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { clear, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const STYLE_ID = "documents-groups-style";
const LEVELS = [["", mark("No access")], ["read", mark("Can read")], ["write", mark("Can write")]];
const RANK = { "": 0, read: 1, write: 2, owner: 3 };
let rowCount = 0;

// The engine's routes of this section (engine/api/routes/knowledge/collection_groups.py), through client.request
const base = (id) => `/api/knowledge/collections/${encodeURIComponent(id)}`;
const api = {
  groups: (client, id) => client.request(`${base(id)}/groups`),
  setGroups: (client, id, body) => client.request(`${base(id)}/groups`, { method: "PUT", body }),
  folders: (client, id) => client.request(`${base(id)}/folders`),
  reindex: (client, id) => client.request(`${base(id)}/reindex`, { method: "POST" }),
};

/** The stylesheet and the page's strings, fetched once. */
export async function prepareGroupSharing() {
  if (!document.getElementById(STYLE_ID)) {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/documents_groups.css" }));
  }
  await loadPageCatalog("collection_groups");
}

/** The badge of a group's row: whom its access reaches now (or would reach), and who is kept out. */
function badgeText(group) {
  const reach = group.access ? t("reaches {count} people", { count: group.reach })
    : t("{count} people in the group", { count: group.members });
  if (!group.limited) return reach;
  return `${reach} · ${t("{count} kept out by their groups' limits", { count: group.limited })}`;
}

/**
 * Fills `container` with the sharing of `collection` with groups. `beforeShare()` resolves false to stop a change
 * that opens the collection to more people (the sensitive-data check).
 */
export async function renderGroupSharing(client, collection, container, { beforeShare } = {}) {
  await prepareGroupSharing();
  clear(container).classList.add("dg-sharing");
  container.append(el("p.muted", { text: t("Loading...") }));
  let view;
  try {
    view = await api.groups(client, collection.id);
  } catch (error) {
    clear(container).append(el("p.muted", { text: error.message }));
    return;
  }
  const total = el("strong.dg-total-number", { text: String(view.people) });
  const status = el("span.dg-status", { role: "status", "aria-live": "polite" });
  const summary = el("div.dg-summary", {}, [
    el("span.dg-total", {}, [total, el("span", { text: ` ${t("people reach this collection")}` })]),
    status,
  ]);
  const owner = el("select.profile-select", { "aria-label": t("Owning group") });
  const rows = new Map();
  const list = el("div.dg-rows", { role: "list" });

  const access = () => Object.fromEntries(view.groups.map((group) => [group.id, group.access]));
  const paint = (next) => {
    const before = view.people;
    view = next;
    total.textContent = String(view.people);
    if (before !== view.people) {                  // the number pops (restarted: a reflow between the two)
      total.classList.remove("dg-bump");
      void total.offsetWidth;
      total.classList.add("dg-bump");
    }
    owner.value = view.owner_group || "";
    for (const group of view.groups) {
      const row = rows.get(group.id);
      if (!row) continue;
      row.node.className = `dg-row level-${group.access || "none"}`;
      row.badge.textContent = badgeText(group);
      row.badge.className = `dg-badge${group.limited ? " limited" : ""}${group.access ? " on" : ""}`;
      const owning = group.access === "owner";
      row.owning.hidden = !owning;
      for (const [value, input] of row.inputs) {
        input.checked = owning ? value === "write" : value === group.access;
        input.disabled = owning;                   // the owning group writes: changed with the select above
      }
    }
    empty.hidden = view.groups.some((group) => group.access);
  };

  const save = async (ownerGroup, grants, widened) => {
    try {
      if (widened && beforeShare && !(await beforeShare())) { paint(view); return; }
      status.textContent = t("Saving...");
      status.className = "dg-status busy";
      const body = { owner_group: ownerGroup || null,
        grants: Object.entries(grants).filter(([, level]) => level === "read" || level === "write")
          .map(([group_id, level]) => ({ group_id, access: level })) };
      paint(await api.setGroups(client, collection.id, body));
      status.textContent = t("Saved");
      status.className = "dg-status done";
    } catch (error) {
      paint(view);                                 // back to what the engine keeps
      status.textContent = "";
      status.className = "dg-status";
      showToast(error.message, { error: true });
    }
  };

  owner.append(el("option", { value: "", text: t("No owning group") }),
    ...view.groups.map((group) => el("option", { value: group.id, text: group.name })));
  owner.addEventListener("change", () => {
    const grants = access();
    const previous = view.owner_group;
    if (previous) grants[previous] = "write";      // the former owning group keeps writing until changed below
    delete grants[owner.value];
    const chosen = view.groups.find((group) => group.id === owner.value);
    save(owner.value, grants, Boolean(chosen) && RANK[chosen.access || ""] < RANK.write);
  });

  for (const group of view.groups) {
    rowCount += 1;
    const labelId = `dg-group-${rowCount}`;
    const inputs = new Map();
    const choices = LEVELS.map(([value, label]) => {
      const input = el("input", { type: "radio", name: labelId, value });
      input.addEventListener("change", () => {
        if (!input.checked) return;
        const grants = access();
        const widened = RANK[value] > RANK[grants[group.id] || ""];
        grants[group.id] = value;
        save(view.owner_group, grants, widened);
      });
      inputs.set(value, input);
      return el(`label.dg-choice.choice-${value || "none"}`, {}, [input, el("span", { text: t(label) })]);
    });
    const badge = el("span.dg-badge");
    const owning = el("span.dg-owning", { text: t("owning group: writes") });
    const node = el("div.dg-row", { role: "listitem" }, [
      el("span.dg-name", {}, [el(`span#${labelId}`, { text: group.name }), owning]),
      el("div.dg-choices", { role: "radiogroup", "aria-labelledby": labelId }, choices),
      badge,
    ]);
    rows.set(group.id, { node, badge, owning, inputs });
    list.append(node);
  }
  const empty = el("p.dg-empty", {
    text: t("Not shared with any group yet: choose Can read or Can write on a group.") });
  clear(container).append(
    el("h3", { text: t("Shared with groups") }),
    el("p.muted", { text: t("People in these groups find the collection in their chats. Can read: they search it and open its documents. Can write: they can also rename it, choose its folders and update them. Deleting it and choosing who it is shared with stay with you and the administrator.") }),
    summary,
  );
  if (!view.groups.length) {
    container.append(el("p.dg-empty", { text: t("No group yet: the administrator creates them in Settings > Users and network > Groups.") }));
    return;
  }
  container.append(
    el("label.form-field.dg-owner", {}, [el("span", { text: t("Owning group") }), owner,
      el("span.muted", { text: t("Its members may write; it shows who looks after the collection.") })]),
    list, empty);
  paint(view);
}

/** A writer's folders of a collection someone else owns: which of the owner's folders it searches, and an update. */
export async function openCollectionFolders(client, collection, onChanged) {
  await prepareGroupSharing();
  const { body, footer, close } = openDialog({ title: t("Folders of {name}", { name: collection.name }) });
  body.append(el("p.muted", { text: t("Choose which of its owner's folders this collection searches.") }));
  const box = el("div.dg-folders", {}, [el("p.muted", { text: t("Loading...") })]);
  body.append(box);
  let folders = [];
  try {
    folders = await api.folders(client, collection.id);
  } catch (error) {
    box.replaceChildren(el("p.error-box", { text: error.message }));
    return;
  }
  const chosen = new Set(folders.filter((folder) => folder.in_collection).map((folder) => folder.id));
  box.replaceChildren(...(folders.length ? folders.map((folder) => {
    const check = el("input", { type: "checkbox", checked: chosen.has(folder.id) });
    check.addEventListener("change", () => {
      if (check.checked) chosen.add(folder.id);
      else chosen.delete(folder.id);
    });
    return el("label.form-check.dg-folder", {}, [check, el("span", { text: ` ${folder.name}` }),
      el("span.muted", { text: t("{count} files", { count: folder.file_count }) })]);
  }) : [el("p.muted", { text: t("Its owner has no indexed folder yet.") })]));
  footer.append(
    el("button.button", { text: t("Update the folders"), onclick: async () => {
      try {
        const { started } = await api.reindex(client, collection.id);
        showToast(t("Updating {count} folders in the background", { count: started }));
      } catch (error) { showToast(error.message, { error: true }); }
    } }),
    el("button.button.primary", { text: t("Save"), onclick: async () => {
      try {
        await client.setKnowledgeCollectionSources(collection.id, [...chosen]);
        close();
        onChanged?.();
      } catch (error) { showToast(error.message, { error: true }); }
    } }),
  );
}
