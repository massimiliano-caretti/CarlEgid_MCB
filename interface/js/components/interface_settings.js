/**
 * Settings sections of the interface customisation:
 *   - "Appearance" (UNS-20): theme, contrast, accent colour, font, text size, motion and wallpaper; the editor
 *     (appearance_editor.js, its stylesheet and its translations) loads the first time its section opens;
 *   - the search box of Settings (settingsFilterBox, in the dialog's header): its code (settings_search.js) loads at
 *     the first letter typed;
 *   - "Interface": keyboard shortcuts (rebind, conflicts refused, reset to the defaults), vim mode of the message box,
 *     the items of the status line under the box, the Entity's living form in the top bar (F063: its default is
 *     interface.entity_avatar, off);
 *   - "Output styles": how the answers are written, chosen next to the behaviour profiles (built-in styles and the
 *     user's own, engine/assistant/style/output_styles.py).
 * Everything is a preference of the interface (saved in the browser like the theme); the output styles chosen are sent
 * with each message. Defaults: today's shortcuts, vim off, no status line, the default output style.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { ACTIONS, comboFromEvent, effectiveBindings, findConflicts, normalizeCombo, rebind } from "../state/keybindings.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { entityAvatarOn } from "./companion_panel.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { statusItems } from "./status_bar.js";
import { showToast } from "./toast.js";

export const DEFAULT_OUTPUT_STYLE = "default";

/** Label of an output style: the built-in ones are translated, the custom ones are the user's text. */
export function outputStyleLabel(style) {
  return style.builtin ? t(style.label) : style.label;
}

// --------------------------------------------------------------------------- interface

// --------------------------------------------------------------------------- appearance and search (UNS-20)

/** The search box of Settings: finds the sections and the single settings by their words in this language. */
export function settingsFilterBox() {
  const input = el("input.settings-filter", { type: "search", placeholder: t("Search the settings"),
    "aria-label": t("Search the settings"), autocomplete: "off", spellcheck: "false" });
  const start = () => import("./settings_search.js").then((search) => search.attachSettingsSearch(input));
  input.addEventListener("input", start, { once: true });
  return input;
}

/** Settings > Appearance: what it holds, the editor loaded at the first opening, the first start's step again. */
function renderAppearanceSection(body) {
  const editor = el("details.appearance-settings", {}, [
    el("summary", { text: t("Theme, contrast, accent colour, font, text size, motion and wallpaper") })]);
  editor.addEventListener("toggle", async () => {
    if (!editor.open || editor.dataset.loaded) return;
    editor.dataset.loaded = "1";
    (await import("./appearance_editor.js")).renderAppearanceEditor(editor);
  });
  body.append(el("h3", { text: t("Appearance") }),
    el("p.muted", { text: t("Kept with your account, so the same look follows you to every browser. Each change shows at once.") }),
    editor, el("button.button", { style: "margin-top:8px", text: t("Show the welcome step again"),
      onclick: async () => (await import("./appearance_editor.js")).openAppearanceStep({ again: true }) }));
}

export function renderInterfaceSettings(body) {
  renderAppearanceSection(body);
  const shortcuts = el("div");
  const options = el("div");
  body.append(el("h3", { text: t("Interface") }), el("h4", { text: t("Keyboard shortcuts") }),
    el("p.muted", { text: t("Click a shortcut and press the new keys. A combination already in use is refused. Esc, ↑ and Shift+Enter belong to the message box and stay fixed.") }),
    shortcuts, options);
  renderShortcuts(shortcuts);
  renderOptions(options);
}

function renderShortcuts(section) {
  const overrides = appState.get("preferences").keybindings || {};
  const bindings = effectiveBindings(overrides);
  const conflicts = findConflicts(bindings);
  clear(section);
  const label = (id) => t(ACTIONS.find((action) => action.id === id)?.description || id);
  if (conflicts.length) {
    section.append(el("p.error-box", { text: conflicts.map((c) => t("{keys} is used by: {actions}", { keys: c.keys, actions: c.actions.map(label).join(", ") })).join(" · ") }));
  }
  const rows = ACTIONS.map((action) => {
    const custom = bindings[action.id] !== normalizeCombo(action.keys);
    const change = el("button.button", { text: bindings[action.id], title: t("Change the shortcut") });
    change.addEventListener("click", () => captureCombo(change, (combo) => {
      const result = rebind(appState.get("preferences").keybindings || {}, action.id, combo);
      if (result.error) {
        showToast(result.conflict ? t("{keys} is already used by \"{action}\"", { keys: normalizeCombo(combo), action: label(result.conflict) }) : t(result.error), { error: true });
      } else {
        appState.setPreference("keybindings", result.overrides);
      }
      renderShortcuts(section);
    }));
    const reset = el("button.icon-button", { title: t("Back to {keys}", { keys: action.keys }), hidden: !custom,
      onclick: () => {
        const next = { ...(appState.get("preferences").keybindings || {}) };
        delete next[action.id];
        appState.setPreference("keybindings", next);
        renderShortcuts(section);
      } }, [icon(ICONS.undo)]);
    return el("tr", {}, [el("td", { text: t(action.description) }), el("td", {}, [change, reset])]);
  });
  section.append(el("table.commands-table", {}, [el("tbody", {}, rows)]),
    el("button.button", { style: "margin-top:8px", disabled: !Object.keys(overrides).length,
      onclick: () => { appState.setPreference("keybindings", {}); renderShortcuts(section); showToast(t("Shortcuts back to the defaults")); } },
    [t("Reset all shortcuts")]));
}

/** The next key combination pressed (Esc cancels); the dialog's own Esc and the page shortcuts do not see it. */
function captureCombo(button, onCombo) {
  const previous = button.textContent;
  button.textContent = t("Press the keys…");
  const onKey = (event) => {
    const combo = comboFromEvent(event);
    if (!combo) return;                                   // a modifier alone: wait for the key
    event.preventDefault();
    event.stopImmediatePropagation();
    window.removeEventListener("keydown", onKey, true);
    if (event.key === "Escape") { button.textContent = previous; return; }
    onCombo(combo);
  };
  window.addEventListener("keydown", onKey, true);
}

function renderOptions(section) {
  const preferences = appState.get("preferences");
  const classic = el("input", { type: "checkbox", checked: Boolean(preferences.classicControls) });
  classic.addEventListener("change", () => appState.setPreference("classicControls", classic.checked));
  // F063: the Entity's living form beside the chat's title (interface.entity_avatar is the default of this switch)
  const entity = el("input", { type: "checkbox", checked: entityAvatarOn(preferences) });
  entity.addEventListener("change", () => appState.setPreference("entityAvatar", entity.checked));
  const vim = el("input", { type: "checkbox", checked: Boolean(preferences.vimMode) });
  vim.addEventListener("change", () => appState.setPreference("vimMode", vim.checked));
  const chosen = Array.isArray(preferences.statusLine) ? preferences.statusLine : [];
  const items = statusItems().map((item) => {
    const box = el("input", { type: "checkbox", checked: chosen.includes(item.id) });
    box.addEventListener("change", () => {
      const current = Array.isArray(appState.get("preferences").statusLine) ? appState.get("preferences").statusLine : [];
      const next = box.checked ? [...current.filter((id) => id !== item.id), item.id] : current.filter((id) => id !== item.id);
      // Kept in the order of the list, whatever the order of the clicks
      const order = statusItems().map((entry) => entry.id);
      appState.setPreference("statusLine", next.sort((a, b) => order.indexOf(a) - order.indexOf(b)));
    });
    return el("label.checkbox-row", {}, [box, t(item.label)]);
  });
  section.append(
    el("h4", { text: t("Top bar") }),
    el("label.checkbox-row", {}, [classic, t("Classic controls: every switch on the top bar, as before (off: they are in the Modes menu)")]),
    el("label.checkbox-row", {}, [entity, t("Living form of CarlEgid beside the chat's title: an abstract light that breathes, thinks, speaks and listens with it (a click makes it large; still with less motion)")]),
    el("h4", { text: t("Message box") }),
    el("label.checkbox-row", {}, [vim, t("Vim mode: Esc for NORMAL (h j k l, w b e, 0 $, dd, x, u...), i or a to write again")]),
    el("h4", { text: t("Status line") }),
    el("p.muted", { text: t("Small line under the message box with the items you choose. None chosen: no line.") }),
    ...items,
  );
}

// --------------------------------------------------------------------------- output styles

export async function renderOutputStyleSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Output styles") }),
    el("p.muted", { text: t("An output style changes how the answers are written (explanations, exercises, structure), on top of the behaviour profile. The default style leaves the answers as they always were.") }),
    section);
  const refresh = async () => {
    let styles;
    try {
      styles = await client.outputStyles();
    } catch (error) {
      section.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    appState.set({ outputStyles: styles });
    const current = appState.get("preferences").outputStyle || DEFAULT_OUTPUT_STYLE;
    if (!styles.some((style) => style.id === current)) appState.setPreference("outputStyle", DEFAULT_OUTPUT_STYLE);
    clear(section);
    const select = el("select", {}, styles.map((style) => el("option", { value: style.id, text: outputStyleLabel(style),
      selected: style.id === (appState.get("preferences").outputStyle || DEFAULT_OUTPUT_STYLE) })));
    select.addEventListener("change", () => appState.setPreference("outputStyle", select.value));
    section.append(el("label.form-field", {}, [t("Output style of the answers"), select]));
    for (const style of styles) {
      const actions = style.builtin ? [] : [
        el("button.icon-button", { title: t("Edit"), onclick: () => editOutputStyle(client, style, refresh) }, [icon(ICONS.edit)]),
        el("button.icon-button", {
          title: t("Delete"),
          onclick: async () => {
            if (!(await confirmDialog(t("Delete output style"), t("Delete the output style \"{name}\"?", { name: style.label }), t("Delete"), true))) return;
            try {
              await client.deleteOutputStyle(style.id);
              if (appState.get("preferences").outputStyle === style.id) appState.setPreference("outputStyle", DEFAULT_OUTPUT_STYLE);
              refresh();
            } catch (error) { showToast(error.message, { error: true }); }
          },
        }, [icon(ICONS.trash)]),
      ];
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: outputStyleLabel(style) }),
          style.builtin ? el("span.memory-type", { text: t("built-in") }) : null,
          el("div.memory-item-actions", {}, actions),
        ]),
        style.description ? el("div.memory-item-description", { text: style.builtin ? t(style.description) : style.description }) : null,
        style.builtin ? null : el("div.memory-item-content", { text: style.directives }),
      ]));
    }
    section.append(el("button.button", { style: "margin-top:10px", onclick: () => editOutputStyle(client, null, refresh) }, [icon(ICONS.plus), t("New output style")]));
  };
  await refresh();
}

function editOutputStyle(client, style, refresh) {
  const { close, body, footer } = openDialog({ title: style ? t("Edit output style") : t("New output style") });
  const label = el("input", { value: style?.label || "", placeholder: t("Name, e.g. Lab notebook") });
  const description = el("input", { value: style?.description || "" });
  const directives = el("textarea", { value: style?.directives || "", placeholder: t("How the answers should be written, e.g. numbered steps and a final checklist") });
  body.append(el("div.form-grid", {}, [
    el("label.form-field", {}, [t("Name"), label]),
    el("label.form-field", {}, [t("Description"), description]),
    el("label.form-field", {}, [t("Instructions"), directives]),
  ]));
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
    text: t("Save"),
    onclick: async () => {
      if (!label.value.trim()) return showToast(t("A name is needed"), { error: true });
      try {
        await client.saveOutputStyle({ id: style?.id || null, label: label.value.trim(), description: description.value.trim(), directives: directives.value.trim() });
        close();
        refresh();
      } catch (error) { showToast(error.message, { error: true }); }
    },
  }));
}
