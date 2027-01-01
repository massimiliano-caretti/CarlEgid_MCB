// @ts-check
/**
 * The list view of the artifacts page (artifacts_page.js, the view button of artifact_home_bar.js): one row per
 * artifact, like a file list.
 *
 *   [kind icon] Title (pin)          Kind        Updated 2 days ago      You | Shared by Ada      …
 *
 * The header row names the columns (hidden on a phone, where a row keeps the icon, the title and one muted line). A row
 * opens the artifact; "…" opens the same menu as a card. Another account's artifact (Shared with you) says whose it is.
 */

import { currentLocale, mark, t } from "../i18n/index.js";
import { titleOf } from "./artifact_noun.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS, kindOf, relativeTime, shortDate } from "./artifacts_api.js";

/** The role of an account an artifact is shared with (members.py), as the lists say it. */
const ROLE_LABELS = { viewer: mark("Can view"), commenter: mark("Can comment"), editor: mark("Can edit") };

/** Who the artifact belongs to, as the row and the card say it. @param {any} item */
export function ownerLine(item) {
  if (item?.shared_with_me || item?.is_owner === false) {
    const whose = item.owner_name ? t("Shared by {name}", { name: item.owner_name }) : t("Shared with you");
    const role = ROLE_LABELS[item.role];
    return role ? `${whose} · ${t(role)}` : whose;
  }
  return item?.visibility === "shared" ? t("You · shared") : t("You");
}

/**
 * One row.
 * @param {any} item a list row
 * @param {{onOpen: (item: any) => void, onMenu?: (item: any, anchor: any) => void}} handlers
 */
export function artifactRow(item, { onOpen, onMenu }) {
  const kindName = kindOf(item);
  const kind = KINDS[kindName];
  const title = titleOf(item);
  const edited = relativeTime(item.updated_at, currentLocale());
  const shared = Boolean(item.shared_with_me || item.is_owner === false);
  const more = onMenu ? el("button.artifact-row-more", {
    type: "button", title: t("More actions"), "aria-label": t("More actions"), "aria-haspopup": "menu",
    onclick: (event) => { event.stopPropagation(); onMenu(item, event.currentTarget || more); },
  }, [icon(LUCIDE.ellipsis)]) : null;
  return el(`div.artifact-row${item.pinned ? ".pinned" : ""}`, { role: "row", "data-artifact-id": item.id, "data-kind": kindName }, [
    el("button.artifact-row-open", { type: "button", role: "gridcell", onclick: () => onOpen(item), "aria-label": t("Open {title}", { title }) }, [
      el("span.artifact-row-icon", { "aria-hidden": "true" }, [icon(kind.icon)]),
      el("span.artifact-row-title", {}, [
        el("strong", { text: title, title }),
        item.pinned ? el("span.artifact-tile-pinned", { title: t("Pinned"), "aria-label": t("Pinned") }, [icon(LUCIDE.pin)]) : null,
        el("span.artifact-row-sub", { text: [t(kind.label), edited].filter(Boolean).join(" · ") }),
      ]),
    ]),
    el("span.artifact-row-kind", { role: "gridcell", text: t(kind.label) }),
    el("span.artifact-row-updated", { role: "gridcell", text: edited, title: shortDate(item.updated_at, currentLocale()) }),
    el(`span.artifact-row-owner${shared ? ".shared" : ""}`, { role: "gridcell" }, [shared ? icon(LUCIDE.users) : null, ownerLine(item)]),
    el("span.artifact-row-actions", { role: "gridcell" }, [more]),
  ]);
}

/** The column headings of the list. */
export function rowsHeader() {
  return el("div.artifact-row.artifact-rows-header", { role: "row", "aria-hidden": "true" }, [
    el("span.artifact-row-open", { text: t("Name") }), el("span.artifact-row-kind", { text: t("Kind") }),
    el("span.artifact-row-updated", { text: t("Updated") }), el("span.artifact-row-owner", { text: t("Owner") }),
    el("span.artifact-row-actions"),
  ]);
}
