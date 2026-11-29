// @ts-check
/**
 * FEAT-5: Settings > Native connectors > "Import from OpenAPI…" (POST /api/connectors/openapi/preview, then
 * POST /api/connectors/openapi): the address of a specification, or its text pasted; its operations listed with what
 * each one does (reads, writes asked one by one, the ones that cannot be offered and why, a description replaced
 * because it read like instructions to the model); the chosen ones become one connector, set like the others (on /
 * off, address, secret, writes) in the list. Loaded on the first click.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const MAX_CHOSEN = 64;

/** A connector name from a title: lower case letters, digits and _, starting with a letter. @param {string} title */
export function suggestedName(title) {
  const name = String(title || "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 30);
  return name || "api";
}

/** @param {any} client @param {(row: any) => void} done */
export function openOpenApiImport(client, done) {
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("Import tools from an OpenAPI specification"), wide: true }));
  const address = /** @type {HTMLInputElement} */ (el("input.input", { type: "url", placeholder: "https://example.org/openapi.json" }));
  const pasted = /** @type {HTMLTextAreaElement} */ (el("textarea.input", { rows: 6, placeholder: t("…or paste the specification (JSON or YAML)") }));
  const result = el("div.openapi-result");
  const read = el("button.button.primary", { type: "button", text: t("Read the specification") });
  body.append(el("p.muted", { text: t("The chosen operations become one connector: off until you turn it on, read-only unless you allow its writes, every write asked first.") }),
    address, el("details", {}, [el("summary", { text: t("Paste it instead") }), pasted]), el("div.training-buttons", {}, [read]), result);

  const source = () => (pasted.value.trim() ? { text: pasted.value } : { url: address.value.trim() });
  read.addEventListener("click", async () => {
    read.setAttribute("disabled", "");
    result.replaceChildren(el("p.muted", { text: t("Reading…") }));
    try {
      showPreview(await client.request("/api/connectors/openapi/preview", { method: "POST", body: source() }));
    } catch (error) {
      result.replaceChildren(el("p.error-box", { text: /** @type {Error} */ (error).message }));
    } finally {
      read.removeAttribute("disabled");
    }
  });

  /** @param {any} preview */
  function showPreview(preview) {
    const boxes = preview.operations.map((/** @type {any} */ op) => {
      const box = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox", value: op.name }));
      box.checked = !op.write && !op.warning;
      const notes = [op.write ? t("writes: asked one by one") : t("reads"),
        op.warning ? t("its description read like instructions to the model: replaced") : ""].filter(Boolean).join(" · ");
      return { box, row: el("label.openapi-operation", {}, [box, el("code", { text: `${op.method} ${op.path}` }),
        el("span", { text: ` ${op.summary}` }), el("span.muted", { text: ` (${notes})` })]) };
    });
    const name = /** @type {HTMLInputElement} */ (el("input.input", { value: suggestedName(preview.title), maxlength: 30 }));
    const base = /** @type {HTMLInputElement} */ (el("input.input", { type: "url", value: preview.base_url, placeholder: "https://example.org/api" }));
    const counter = el("span.muted");
    const count = () => {
      const chosen = boxes.filter((/** @type {any} */ item) => item.box.checked).length;
      counter.textContent = t("{count} chosen of {total} (at most {max})", { count: chosen, total: boxes.length, max: MAX_CHOSEN });
      return chosen;
    };
    boxes.forEach((/** @type {any} */ item) => item.box.addEventListener("change", count));
    const pick = (/** @type {boolean} */ all) => () => { boxes.forEach((/** @type {any} */ item, /** @type {number} */ i) => { item.box.checked = all && i < MAX_CHOSEN; }); count(); };
    result.replaceChildren(
      el("h4", { text: `${preview.title}${preview.version ? ` ${preview.version}` : ""}` }),
      preview.summary ? el("p.muted", { text: preview.summary }) : null,
      el("p.muted", { text: t("Sign-in: {kind}", { kind: preview.auth.kind === "none" ? t("none") : preview.auth.kind }) }),
      el("div.training-buttons", {}, [el("button.button.small", { type: "button", text: t("All"), onclick: pick(true) }),
        el("button.button.small", { type: "button", text: t("Choose none"), onclick: pick(false) }), counter]),
      el("div.openapi-operations", {}, boxes.map((/** @type {any} */ item) => item.row)),
      preview.skipped.length ? el("details", {}, [el("summary", { text: t("{count} operations cannot be offered", { count: preview.skipped.length }) }),
        ...preview.skipped.map((/** @type {any} */ item) => el("p.muted", { text: `${item.name}: ${item.reason}` }))]) : null,
      el("label", { text: t("Connector name") }), name, el("label", { text: t("Address of the API") }), base);
    count();
    const save = el("button.button.primary", { type: "button", text: t("Import") });
    save.addEventListener("click", async () => {
      if (!count()) { showToast(t("Choose at least one operation"), { error: true }); return; }
      save.setAttribute("disabled", "");
      try {
        const row = await client.request("/api/connectors/openapi", { method: "POST", body: { ...source(), name: name.value.trim(),
          base_url: base.value.trim(), operations: boxes.filter((/** @type {any} */ item) => item.box.checked).map((/** @type {any} */ item) => item.box.value) } });
        showToast(t("{name} imported: turn it on in the list", { name: row.label }));
        close();
        done(row);
      } catch (error) {
        showToast(/** @type {Error} */ (error).message, { error: true });
        save.removeAttribute("disabled");
      }
    });
    footer.replaceChildren(save);
  }
}
