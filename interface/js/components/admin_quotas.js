// @ts-check
/**
 * PC-4.4: the admin panel's Quotas tab (GET /api/admin/quotas, PUT /api/admin/quotas/settings, PUT
 * /api/admin/quotas/{user|group}/{id}). The switch (off: nobody is limited, whatever is written below), the default
 * of every account, the limit of each group and of each person, and today's use of everyone as meters that turn
 * amber near the limit and red at it. Per kind, a person's own limit wins, else the highest of their groups', else
 * the default; an administrator is never limited. A limit saves when its box loses the focus or on Enter.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { dataTable, formatNumber, meter } from "./admin_table.js";
import { showToast } from "./toast.js";

const KINDS = ["messages_per_day", "tokens_per_day"];

/** A limit's box: empty = no limit. @param {number | null | undefined} value @param {string} label */
function limitBox(value, label) {
  return /** @type {HTMLInputElement} */ (el("input.ad-limit", {
    type: "number", min: "0", step: "1", inputmode: "numeric", placeholder: t("no limit"), "aria-label": label,
    value: value === null || value === undefined ? "" : String(value) }));
}

/** @param {HTMLInputElement} input */
function read(input) {
  const text = input.value.trim();
  return text === "" ? null : Number(text);
}

/** @param {HTMLElement} box @param {any} client @param {{refresh?: () => void}} [options] */
export async function renderQuotas(box, client, { refresh } = {}) {
  let view = await client.request("/api/admin/quotas");
  const rowOf = (/** @type {string} */ scope, /** @type {string} */ id) =>
    view.rows.find((/** @type {any} */ row) => row.scope === scope && row.target_id === id) || {};

  /** Two limit boxes that save together, with a tick. @param {string} scope @param {any} item */
  const editor = (scope, item) => {
    const row = rowOf(scope, item.id);
    const boxes = KINDS.map((kind) => limitBox(row[kind], kind === "messages_per_day"
      ? t("Messages a day for {name}", { name: item.name }) : t("Tokens a day for {name}", { name: item.name })));
    const tick = el("span.ad-saved", { "aria-live": "polite" });
    const save = async () => {
      const body = { messages_per_day: read(boxes[0]), tokens_per_day: read(boxes[1]) };
      const before = rowOf(scope, item.id);
      if (body.messages_per_day === (before.messages_per_day ?? null)
        && body.tokens_per_day === (before.tokens_per_day ?? null)) return;
      try {
        await client.request(`/api/admin/quotas/${scope}/${encodeURIComponent(item.id)}`, { method: "PUT", body });
        tick.textContent = t("Saved");
        tick.className = "ad-saved done";
        await reload();
        refresh?.();
      } catch (error) {
        showToast(/** @type {Error} */ (error).message, { error: true });
        boxes.forEach((input, index) => { input.value = before[KINDS[index]] ?? ""; });
      }
    };
    for (const input of boxes) {
      input.addEventListener("change", save);
      input.addEventListener("keydown", (event) => { if (event.key === "Enter") input.blur(); });
    }
    return el("span.ad-limits", {}, [...boxes, tick]);
  };

  // --- the switch and the defaults -----------------------------------------------------------------------------
  const settings = view.settings;
  const enabled = el(`button.ad-switch.big${settings.enabled ? ".on" : ""}`, { type: "button", role: "switch",
    "aria-checked": String(settings.enabled), "aria-label": t("Quotas") }, [el("span.ad-switch-knob"),
    el("span.ad-switch-text", { text: settings.enabled ? t("On") : t("Off") })]);
  const defaults = KINDS.map((kind) => limitBox(settings[kind] || null, kind === "messages_per_day"
    ? t("Default messages a day") : t("Default tokens a day")));
  const state = el("p.ad-switch-state");
  const paintState = () => {
    state.textContent = view.settings.enabled
      ? t("On: the limits below apply from the next message. You and every administrator are never limited.")
      : t("Off: nobody is limited, whatever is written below. Set the limits first, then turn quotas on.");
    state.className = `ad-switch-state ${view.settings.enabled ? "on" : "off"}`;
  };
  const saveSettings = async (/** @type {boolean} */ on) => {
    const body = { enabled: on, messages_per_day: read(defaults[0]) || 0, tokens_per_day: read(defaults[1]) || 0 };
    try {
      view.settings = await client.request("/api/admin/quotas/settings", { method: "PUT", body });
      enabled.classList.toggle("on", view.settings.enabled);
      enabled.setAttribute("aria-checked", String(view.settings.enabled));
      enabled.querySelector(".ad-switch-text").textContent = view.settings.enabled ? t("On") : t("Off");
      paintState();
      await reload();
      refresh?.();
    } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
    }
  };
  enabled.addEventListener("click", () => saveSettings(!view.settings.enabled));
  for (const input of defaults) input.addEventListener("change", () => saveSettings(view.settings.enabled));
  const hours = () => Math.max(1, Math.round(view.resets_in_s / 3600));
  const reset = el("span.ad-badge", { text: t("starts again in {hours} h", { hours: hours() }) });

  // --- the groups and the people ---------------------------------------------------------------------------------
  const groups = dataTable({
    label: t("Groups"), empty: t("No group yet: make one in the Groups tab."),
    search: (group) => group.name, sort: { key: "name" },
    columns: [
      { key: "name", label: t("Group"), render: (group) => el("strong", { text: group.name }) },
      { key: "members", label: t("Members"), numeric: true, render: (group) => formatNumber(group.members) },
      { key: "limits", label: t("Messages / tokens a day"), sortable: false,
        render: (group) => editor("group", group) },
    ],
  });
  const source = (/** @type {any} */ account, /** @type {string} */ kind) => {
    const found = account.limits[kind];
    if (account.admin) return t("administrator: never limited");
    if (!found) return t("no limit");
    if (found.source === "user") return t("own limit");
    if (found.source === "group") return t("from the group {name}", { name: found.group });
    return t("the default");
  };
  const people = dataTable({
    label: t("People"), empty: t("No account yet."),
    search: (account) => [account.name, ...account.groups].join(" "), sort: { key: "messages", descending: true },
    columns: [
      { key: "name", label: t("Person"), render: (account) => el("span.ad-person-text", {}, [
        el("strong", { text: account.name }),
        el("small", { text: account.groups.join(", ") || t("in no group") })]) },
      { key: "messages", label: t("Messages today"), value: (account) => account.used.messages,
        render: (account) => el("span.ad-use", {}, [meter(account.used.messages,
          account.admin ? null : account.limits.messages_per_day?.limit),
        el("small.muted", { text: source(account, "messages_per_day") })]) },
      { key: "tokens", label: t("Tokens today"), value: (account) => account.used.tokens,
        render: (account) => el("span.ad-use", {}, [meter(account.used.tokens,
          account.admin ? null : account.limits.tokens_per_day?.limit),
        el("small.muted", { text: source(account, "tokens_per_day") })]) },
      { key: "own", label: t("Own limit (messages / tokens)"), sortable: false,
        render: (account) => (account.admin ? el("span.muted", { text: "—" }) : editor("user", account)) },
    ],
  });

  /** A table drawn again only once the focus left it (Tab from one limit to the next keeps its place). */
  const waiting = new Set();
  const redraw = (/** @type {ReturnType<typeof dataTable>} */ table, /** @type {() => any[]} */ rows) => {
    if (!table.node.contains(document.activeElement)) { table.update(rows()); return; }
    if (waiting.has(table)) return;
    waiting.add(table);
    const later = (/** @type {FocusEvent} */ event) => {
      if (table.node.contains(/** @type {Node | null} */ (event.relatedTarget))) return;
      table.node.removeEventListener("focusout", later);
      waiting.delete(table);
      table.update(rows());
    };
    table.node.addEventListener("focusout", later);
  };

  async function reload() {
    view = await client.request("/api/admin/quotas");
    redraw(groups, () => view.groups);
    redraw(people, () => view.accounts);
    reset.textContent = t("starts again in {hours} h", { hours: hours() });
  }

  box.append(
    el("section.ad-quota-switch", {}, [
      el("div.ad-quota-head", {}, [el("h2", { text: t("Daily quotas") }), enabled, reset]),
      state,
      el("div.ad-defaults", {}, [
        el("label.form-field", {}, [el("span", { text: t("Every account, messages a day") }), defaults[0]]),
        el("label.form-field", {}, [el("span", { text: t("Every account, tokens a day") }), defaults[1]]),
        el("p.muted", {
          text: t("Used when neither the person nor their groups have a limit. Empty or 0: no limit. Tokens count what is read and written, by the chats and by the agents they start. The day starts at midnight on this computer.") }),
      ]),
    ]),
    el("h2.ad-section", { text: t("Groups") }),
    el("p.muted", { text: t("A member of several groups gets the most generous of their limits.") }),
    groups.node,
    el("h2.ad-section", { text: t("People") }),
    el("p.muted", {
      text: t("A person's own limit wins over their groups'. A turn over the limit is refused with a clear message; the API answers 429.") }),
    people.node);
  paintState();
  groups.update(view.groups);
  people.update(view.accounts);
  return { reload };
}
