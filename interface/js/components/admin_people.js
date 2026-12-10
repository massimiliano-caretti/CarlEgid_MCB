// @ts-check
/**
 * PC-4.4: the admin panel's People tab (GET / PATCH /api/admin/people). Every account with its role, groups, how it
 * signs in (its own password, the company's provider, the directory, provisioned by SCIM), its last sign-in and
 * activity, and a switch that disables it (signed out at once). The owner's own account and your own keep their
 * role and are never disabled here, and the last administrator always stays: the engine refuses, the row says why.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { dataTable, fullTime, highlight, timeAgo } from "./admin_table.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const SOURCES = { local: mark("Own password"), sso: mark("Company sign-in"), ldap: mark("Directory (LDAP)"),
  scim: mark("Provisioned (SCIM)") };
const FILTERS = [["all", mark("Everyone")], ["admin", mark("Administrators")], ["disabled", mark("Disabled")],
  ["external", mark("Company accounts")]];

/** @param {HTMLElement} box @param {any} client @param {{refresh?: () => void}} [options] */
export async function renderPeople(box, client, { refresh } = {}) {
  let view = await client.request("/api/admin/people");
  let filter = "all";
  /** @type {ReturnType<typeof dataTable>} */
  let table;

  const save = async (/** @type {any} */ person, /** @type {any} */ change) => {
    try {
      const updated = await client.request(`/api/admin/people/${encodeURIComponent(person.id)}`,
        { method: "PATCH", body: change });
      view.people = view.people.map((/** @type {any} */ row) => (row.id === updated.id ? updated : row));
      showToast(change.disabled === true ? t("{name} is disabled and signed out", { name: updated.name })
        : change.disabled === false ? t("{name} can sign in again", { name: updated.name })
          : t("{name} is now {role}", { name: updated.name, role: roleName(updated.role) }));
      refresh?.();
    } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
    }
    draw();
  };

  const roleName = (/** @type {string} */ role) => (role === "admin" ? t("administrator") : t("user"));
  const locked = (/** @type {any} */ person) => person.owner || person.id === view.you;

  const roleCell = (/** @type {any} */ person) => {
    const select = /** @type {HTMLSelectElement} */ (el("select.ad-select", {
      "aria-label": t("Role of {name}", { name: person.name }), disabled: locked(person),
      title: person.owner ? t("The owner's account keeps its administrator role") : person.id === view.you
        ? t("You cannot change your own role here") : "" }, [
      el("option", { value: "user", text: t("user") }), el("option", { value: "admin", text: t("administrator") })]));
    select.value = person.role;
    select.addEventListener("change", async () => {
      const promote = select.value === "admin";
      const ok = await confirmDialog(promote ? t("Make {name} an administrator?", { name: person.name })
        : t("Take the administrator role from {name}?", { name: person.name }),
      promote ? t("An administrator can do everything you can: accounts, settings, every chat on this computer.")
        : t("They keep their chats and documents, and get the limits of their groups."), t("Change the role"), promote);
      if (ok) save(person, { role: select.value });
      else select.value = person.role;
    });
    return select;
  };

  const statusCell = (/** @type {any} */ person) => {
    const on = !person.disabled;
    const toggle = el(`button.ad-switch${on ? ".on" : ""}`, {
      type: "button", role: "switch", "aria-checked": String(on),
      "aria-label": t("{name} may sign in", { name: person.name }), disabled: on && locked(person) }, [
      el("span.ad-switch-knob"), el("span.ad-switch-text", { text: on ? t("Active") : t("Disabled") })]);
    toggle.addEventListener("click", async () => {
      if (on && !(await confirmDialog(t("Disable {name}?", { name: person.name }),
        t("They are signed out at once and cannot sign in until you enable the account again. Nothing of theirs is deleted."),
        t("Disable"), true))) return;
      save(person, { disabled: on });
    });
    return toggle;
  };

  const personCell = (/** @type {any} */ person) => {
    const query = table?.query() || "";
    return el("div.ad-person", {}, [
      el("span.ad-avatar", { "aria-hidden": "true", text: (person.name || "?").slice(0, 1).toUpperCase() }),
      el("span.ad-person-text", {}, [
        el("strong", {}, [highlight(person.name, query)]),
        el("small", {}, ["@", highlight(person.username, query)]),
      ]),
      person.owner ? el("span.ad-badge.accent", { text: t("owner") }) : null,
      person.id === view.you ? el("span.ad-badge", { text: t("you") }) : null,
      person.two_step ? el("span.ad-badge.success", {
        text: t("two-step"), title: t("Signs in with an authenticator code too") }) : null,
    ]);
  };

  const sourceName = (/** @type {any} */ person) =>
    t(SOURCES[/** @type {keyof SOURCES} */ (person.source)] || person.source);
  table = dataTable({
    label: t("People"),
    empty: t("No account yet: people create one from the sign-in page, or you add them in Settings > Users and network."),
    search: (person) => [person.name, person.username, person.role, person.source,
      ...person.groups.map((/** @type {any} */ group) => group.name)].join(" "),
    sort: { key: "name" },
    columns: [
      { key: "name", label: t("Person"), render: personCell },
      { key: "role", label: t("Role"), render: roleCell },
      { key: "groups", label: t("Groups"),
        value: (person) => person.groups.map((/** @type {any} */ g) => g.name).join(", "),
        render: (person) => person.groups.length
          ? el("span.ad-chips", {}, person.groups.map((/** @type {any} */ group) =>
            el("span.ad-chip", { text: group.name })))
          : el("span.muted", { text: t("none") }) },
      { key: "source", label: t("Signs in with"), value: sourceName,
        render: (person) => el(`span.ad-source.${person.source}`, { text: sourceName(person) }) },
      { key: "last_sign_in", label: t("Last sign-in"), value: (person) => person.last_sign_in || "",
        render: (person) => el("time", { datetime: person.last_sign_in || "", title: fullTime(person.last_sign_in),
          text: timeAgo(person.last_sign_in) }) },
      { key: "last_active", label: t("Last active"), value: (person) => person.last_active || "",
        render: (person) => el("time", { datetime: person.last_active || "", title: fullTime(person.last_active),
          text: timeAgo(person.last_active) }) },
      { key: "disabled", label: t("May sign in"), value: (person) => (person.disabled ? 1 : 0), render: statusCell },
    ],
    toolbar: [el("div.ad-segments", { role: "radiogroup", "aria-label": t("Show") }, FILTERS.map(([value, label]) => {
      const button = el("button.ad-segment", { type: "button", role: "radio", "aria-checked": String(value === filter),
        text: t(label), onclick: () => {
          filter = value;
          for (const item of button.parentElement?.children || []) {
            item.setAttribute("aria-checked", String(item === button));
          }
          draw();
        } });
      return button;
    }))],
  });

  function draw() {
    const keep = (/** @type {any} */ person) => filter === "all" || (filter === "admin" && person.role === "admin")
      || (filter === "disabled" && person.disabled) || (filter === "external" && person.source !== "local");
    table.update(view.people.filter(keep));
  }

  box.append(el("p.muted.ad-intro", {
    text: t("New accounts are made in Settings > Users and network (or with an invite code). A company sign-in never makes anyone an administrator: only you give that role.") }),
    table.node);
  draw();
  return {
    reload: async () => { view = await client.request("/api/admin/people"); draw(); },
  };
}
