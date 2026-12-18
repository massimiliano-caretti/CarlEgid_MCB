/**
 * Stale memories in the memory panel (SG-8, engine/memory/reference_checks): a memory naming a file, a function, a
 * setting, a program or a local address that is no longer true gets a "Stale" badge with the reasons and the choice
 * Update / Delete / Ignore. Nothing is deleted without the user's click; Ignore holds while the memory's text stays
 * the same. The reasons come as codes and are translated here.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const REASONS = {
  file_missing: mark("{ref}: no longer exists"),
  module_missing: mark("{ref}: module {module} not found"),
  symbol_missing: mark("{ref}: {name} is no longer in {file}"),
  setting_missing: mark("{ref}: this setting no longer exists"),
  setting_changed: mark("{ref}: the setting is now {value}"),
  setting_secret_changed: mark("{ref}: the setting has another value now"),
  program_missing: mark("{ref}: program not found on this computer"),
  url_down: mark("{ref}: nothing answers at this address now"),
  url_gone: mark("{ref}: the address answers {status}"),
};

/** The check of a memory says something it names is stale, and the user has not chosen to ignore it. */
export function isStale(check) {
  return Boolean(check?.stale?.length) && !check.ignored;
}

/** One translated line per stale reference ("config/old.yaml: no longer exists"). */
export function staleReasons(check) {
  return (check?.stale || []).map((finding) => {
    const template = REASONS[finding.code];
    return template ? t(template, { ref: finding.ref, ...(finding.params || {}) }) : finding.ref;
  });
}

/** The "Stale" badge of a memory's header (null when nothing is stale). */
export function staleBadge(check) {
  if (!isStale(check)) return null;
  return el("span.memory-type.stale", { text: t("Stale"), title: staleReasons(check).join("\n") });
}

/** The reasons and Update / Delete / Ignore under a stale memory (null when nothing is stale). */
export function staleDecision(check, { onUpdate, onDelete, onIgnore }) {
  if (!isStale(check)) return null;
  return el("div.memory-decision.memory-stale", {}, [
    el("span", { text: t("Something this memory names is no longer true:") }),
    el("ul.memory-stale-reasons", {}, staleReasons(check).map((reason) => el("li", { text: reason }))),
    el("button.button.small.primary", { text: t("Update"), onclick: onUpdate }),
    el("button.button.small", { text: t("Delete"), onclick: onDelete }),
    el("button.button.small", { text: t("Ignore"), title: t("Keep it as it is: it is flagged again only if its text changes"), onclick: onIgnore }),
  ]);
}
