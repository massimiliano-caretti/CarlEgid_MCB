/**
 * An error about one field, shown at the field (UI audit 27/11, WCAG 3.3.1 / 4.1.2): the message under the field,
 * tied to it (aria-describedby) and announced (role="alert"), the field marked aria-invalid and given the focus. It
 * goes away as soon as the field is changed. Used in place of a toast when the error names a field of the form.
 */

import { el } from "./dom.js";

let count = 0;

/** @param {HTMLElement & {value?: string}} field @param {string} message */
export function fieldError(field, message) {
  const holder = /** @type {any} */ (field);
  let note = holder.fieldErrorNote;
  if (!note) {
    count += 1;
    note = el("p.field-error", { id: `field-error-${count}`, role: "alert" });
    field.after(note);
    holder.fieldErrorNote = note;
  }
  note.textContent = message;
  note.hidden = false;
  field.setAttribute("aria-invalid", "true");
  const described = (field.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
  if (!described.includes(note.id)) field.setAttribute("aria-describedby", [...described, note.id].join(" "));
  const clear = () => {
    note.hidden = true;
    field.removeAttribute("aria-invalid");
    field.removeEventListener("input", clear);
    field.removeEventListener("change", clear);
  };
  field.addEventListener("input", clear);
  field.addEventListener("change", clear);
  field.focus();
}
