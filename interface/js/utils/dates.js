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

export function formatTime(isoDate) {
  return new Date(isoDate).toLocaleString(currentLocale(), { dateStyle: "medium", timeStyle: "short" });
}
