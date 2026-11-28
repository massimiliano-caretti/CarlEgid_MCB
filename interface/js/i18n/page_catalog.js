// @ts-check
/**
 * A page's own translations (interface/i18n/pages/<page>/<code>.json), fetched when the page first opens so that
 * the start-up catalog does not carry them (scripts/i18n/extract_i18n.py PAGE_CATALOGS: the strings used only by
 * that page's files live there). English needs none; an unreachable catalog leaves the page in English.
 */

import { DEFAULT_LANGUAGE, addTranslations, currentLanguage } from "./index.js";

/** @type {Map<string, Promise<void>>} */
const loaded = new Map();

/** @param {string} page */
export function loadPageCatalog(page) {
  const code = currentLanguage();
  const key = `${page}/${code}`;
  if (code === DEFAULT_LANGUAGE) return Promise.resolve();
  if (!loaded.has(key)) {
    loaded.set(key, fetch(`i18n/pages/${page}/${code}.json`, { cache: "no-cache" })
      .then((response) => (response.ok ? response.json() : {}))
      .then((entries) => addTranslations(entries))
      .catch(() => { loaded.delete(key); }));
  }
  return /** @type {Promise<void>} */ (loaded.get(key));
}
