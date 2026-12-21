/**
 * Grouping of the chats in the history by time (like ChatGPT).
 */

import { currentLocale, t } from "../i18n/index.js";

const DAY_MS = 24 * 60 * 60 * 1000;

function startOfToday() {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
}

/** Label of the group an ISO date belongs to. */
export function groupLabel(isoDate) {
  const time = new Date(isoDate).getTime();
  const today = startOfToday();
  if (time >= today) return t("Today");
  if (time >= today - DAY_MS) return t("Yesterday");
  if (time >= today - 7 * DAY_MS) return t("Previous 7 days");
  if (time >= today - 30 * DAY_MS) return t("Previous 30 days");
  return new Date(isoDate).toLocaleDateString(currentLocale(), { month: "long", year: "numeric" });
}

/** Groups the conversations keeping their order; the pinned ones go in a group of their own. */
export function groupConversations(conversations) {
  const groups = [];
  const byLabel = new Map();
  for (const conversation of conversations) {
    const label = conversation.pinned ? t("Pinned") : groupLabel(conversation.updated_at);
    if (!byLabel.has(label)) {
      const group = { label, items: [] };
      byLabel.set(label, group);
      groups.push(group);
    }
    byLabel.get(label).items.push(conversation);
  }
  return groups;
}

// One formatter per locale: toLocaleString builds a new Intl.DateTimeFormat at every call, about 0.1 ms each, and a
// long chat formats the time of every message (PERF-7: 65 ms of a 1,000-message chat). Same text as toLocaleString.
const timeFormats = new Map();

export function formatTime(isoDate) {
  const date = new Date(isoDate);
  if (Number.isNaN(date.getTime())) return date.toLocaleString();                  // "Invalid Date", as before
  const locale = currentLocale();
  let format = timeFormats.get(locale);
  if (!format) timeFormats.set(locale, format = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }));
  return format.format(date);
}
