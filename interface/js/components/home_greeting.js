// @ts-check
/**
 * The home of an empty chat (chat_view.js showWelcome, laid out by app_shell.js + shell.css): the greeting by the
 * time of day with the user's name, and the starter chips under the message box. A chip fills the box with a
 * starter (never sends); the starters of the general chips reuse the example requests the welcome screen had, the
 * ones of a custom assistant are its own (written by the user, shown as they are).
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";

/** The general chips: a short label, a Lucide icon and the starter put in the box (translated where shown). */
export const HOME_STARTERS = [
  { label: mark("Write"), svg: LUCIDE.penLine, text: mark("Help me write ") },
  { label: mark("Learn"), svg: LUCIDE.graduationCap,
    text: mark("Explain this topic to me step by step, with an example and a short quiz at the end: ") },
  { label: mark("Code"), svg: LUCIDE.codeXml, text: mark("Write a Python script that ") },
  { label: mark("Analyse"), svg: LUCIDE.chartColumn,
    text: mark("Analyse the file I am attaching (also zip, .mat, .rds, FASTQ, h5ad) and give me a summary with charts.") },
  { label: mark("Create"), svg: LUCIDE.sparkles,
    text: mark("Write me a short children's book inspired by Pinocchio, with 3 chapters and one illustration per chapter, and give it back as docx and PDF.") },
  { label: mark("Explore"), svg: LUCIDE.compass,
    text: mark("Find a webcam on Monte Cimone, look at the current image and tell me if there is snow.") },
];

const OWN_LABEL_WORDS = 4;

/** The part of the day of `hour` (0-23): morning 5-12, afternoon 12-18, evening otherwise. */
export function partOfDay(hour) {
  return hour >= 5 && hour < 12 ? "morning" : hour >= 12 && hour < 18 ? "afternoon" : "evening";
}

/** "Good evening, Alex" (translated), or without a name for a guest. */
export function greetingText(/** @type {Date} */ now, /** @type {string} */ name) {
  const part = partOfDay(now.getHours());
  const first = (name || "").trim().split(/\s+/)[0];
  if (!first) return part === "morning" ? t("Good morning") : part === "afternoon" ? t("Good afternoon") : t("Good evening");
  return part === "morning" ? t("Good morning, {name}", { name: first })
    : part === "afternoon" ? t("Good afternoon, {name}", { name: first }) : t("Good evening, {name}", { name: first });
}

/** The chips of the home: a custom assistant's own starters, else the general ones. */
export function homeChips(/** @type {string[]} */ own) {
  if (own.length) {
    return own.map((text) => {
      const words = text.split(/\s+/);
      const label = words.slice(0, OWN_LABEL_WORDS).join(" ") + (words.length > OWN_LABEL_WORDS ? "…" : "");
      return { label, svg: LUCIDE.messageSquare, text };
    });
  }
  return HOME_STARTERS.map((chip) => ({ label: t(chip.label), svg: chip.svg, text: t(chip.text) }));
}

/** Fills `container` (#home-starters) with the chip buttons; `onPick(text)` puts the starter in the box. */
export function renderHomeChips(/** @type {HTMLElement|null} */ container, chips, /** @type {Function} */ onPick) {
  if (!container) return;
  container.replaceChildren(...chips.map((chip) => el("button.home-chip", {
    type: "button", title: chip.text.trim(), onclick: () => onPick(chip.text),
  }, [icon(chip.svg), el("span", { text: chip.label })])));
}
