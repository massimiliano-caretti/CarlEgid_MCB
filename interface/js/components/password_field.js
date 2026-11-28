/**
 * A password input with its eye (the owner, 2026-11-06): a click shows the password, another hides it again.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const EYE = "\u{1F441}";

/** The input inside a row with the eye button after it; returns the row (the input keeps every listener). */
export function withEye(input) {
  const button = el("button.icon-button.password-eye", { type: "button", text: EYE, title: t("Show the password"),
    "aria-label": t("Show the password"), "aria-pressed": "false" });
  button.addEventListener("click", () => {
    const shown = input.type === "password";
    input.type = shown ? "text" : "password";
    button.setAttribute("aria-pressed", String(shown));
    button.title = shown ? t("Hide the password") : t("Show the password");
    button.setAttribute("aria-label", button.title);
  });
  return el("span.password-row", {}, [input, button]);
}

/** Whether a new password and its repetition match (empty never matches). */
export function samePassword(first, second) {
  return Boolean(first) && first === second;
}
