/**
 * The line between two days of a chat (the owner, 2026-11-21: "the line that marks the end of one day and the start
 * of the next, with the date, the weekday and the time"), shared by the web chat (components/chat_view.js) and the
 * VS Code chat panel (media/chat_turns.js):
 *
 *   dayKey(when)              "2026-11-21": the local calendar day of an ISO time, a Date or a number ("" if none)
 *   dayLabel(when, locale)    "sabato 21 novembre 2026 · 06:11": weekday, date and time in the UI's language
 *                             (Intl.DateTimeFormat; an unknown locale falls back to the system's)
 *   new DayTracker()          next(when) -> the Date of a message that starts a new local day after the previous
 *                             one (null otherwise: the first message, the same day, no time); reset(when) sets the
 *                             previous message (a chat drawn in parts), `last` is it (a Date or null).
 *
 * Pure module (no DOM). The file is a UMD script: an ES module import (web interface) or a <script> (VS Code webview)
 * sets globalThis.CarlEgidDayDivider; node's require() also returns it. The copies (interface/js/utils/day_divider.js,
 * the canonical one, and integrations/vscode-carlegid/lib/day_divider.js) must stay byte-identical: a test checks it.
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.CarlEgidDayDivider = api;      // also under node: an ES module importing this file sees it as CommonJS
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DATE_PARTS = { weekday: "long", day: "numeric", month: "long", year: "numeric" };
  const TIME_PARTS = { hour: "2-digit", minute: "2-digit" };

  /** A valid Date of `when` (ISO text, Date, epoch ms), or null. */
  function toDate(when) {
    if (when === null || when === undefined || when === "") return null;
    const date = when instanceof Date ? when : new Date(when);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function dayKey(when) {
    const date = toDate(when);
    if (!date) return "";
    const pad = (value) => String(value).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  function format(date, locale, parts) {
    try {
      return new Intl.DateTimeFormat(locale || undefined, parts).format(date);
    } catch (_) {
      return new Intl.DateTimeFormat(undefined, parts).format(date);     // a locale tag Intl does not know
    }
  }

  function dayLabel(when, locale) {
    const date = toDate(when);
    return date ? `${format(date, locale, DATE_PARTS)} · ${format(date, locale, TIME_PARTS)}` : "";
  }

  class DayTracker {
    constructor(last = null) {
      this.last = toDate(last);
    }

    reset(when = null) {
      this.last = toDate(when);
    }

    next(when) {
      const date = toDate(when);
      if (!date) return null;
      const crossed = Boolean(this.last) && dayKey(this.last) !== dayKey(date);
      this.last = date;
      return crossed ? date : null;
    }
  }

  return { dayKey, dayLabel, DayTracker };
}));
