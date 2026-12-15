/**
 * The Skills page's "Official repositories" tab (SKC-1): the skills published in the configured GitHub repositories
 * (agent.skill_catalog_sources, default anthropics/skills). Nothing is fetched until the owner presses Load; the
 * engine reads GitHub (cached a day), never the browser. Each skill shows its licence plainly (some official skills
 * are source-available, not open source) and a link to its page; Install shows the files, their size and the licence
 * first, and writes the skill only after the owner confirms (the engine checks it strictly, never runs it).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEditorApi } from "./skill_editor_api.js";
import { formatSize, licenseBadge, locationSelect, normalizeName } from "./skill_editor_creator.js";

/** "Try again at HH:MM" of a refused source, or its message. */
export function errorText(error) {
  if (error.retry_at) {
    const time = new Date(error.retry_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return t("{source}: GitHub's limit is reached, try again at {time}", { source: error.source, time });
  }
  return `${error.source}: ${error.text}`;
}

/** The confirmation of an install: files, total size, licence, where; installs only on Install. */
export async function openCatalogInstall(client, skill, { conversationId = null, onInstalled } = {}) {
  let places;
  try { places = await skillEditorApi.locations(client, conversationId); } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
  const { body, footer, close } = openDialog({ title: t("Install {name}?", { name: skill.name }), wide: true });
  const location = locationSelect(places.locations);
  const name = el("input", { spellcheck: false, placeholder: t("New name (optional)"), "aria-label": t("New name (optional)") });
  const install = el("button.button.primary", { text: t("Install") });
  body.append(el("div.skill-import", {}, [
    el("p.skill-editor-hint", { text: skill.description }),
    licenseBadge(skill.license, skill.license_url),
    el("p.skill-editor-hint", { text: t("Files: {count}", { count: skill.files.length }) + ` · ${formatSize(skill.total_bytes)}` }),
    el("ul.skill-import-files", {}, skill.files.map((file) => el("li", { text: `${file.path} · ${formatSize(file.size)}` }))),
    el("p.skill-editor-note", { text: t("The scripts of an imported skill are written, never run: read them before using the skill.") }),
    el("label.form-field", {}, [el("span", { text: t("Where to save it") }), location]),
    el("label.form-field", {}, [el("span", { text: t("New name (optional)") }), name]),
  ]));
  install.addEventListener("click", async () => {
    install.disabled = true;
    try {
      const result = await skillEditorApi.install(client, { source: skill.source, path: skill.path, location: location.value,
        conversation_id: conversationId, name: normalizeName(name.value), confirm_bytes: skill.total_bytes });
      showToast(t("Imported: {path}", { path: result.path }));
      onInstalled?.(result);
      close();
    } catch (error) {
      showToast(error.message, { error: true });
      install.disabled = false;
    }
  });
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), install);
  return { close, install, name, location };
}

function skillRow(client, skill, options) {
  return el("div.memory-item.skill-row", { "data-search": `${skill.name} ${skill.description}`.toLowerCase() }, [
    el("div.memory-item-header", {}, [
      el("span.memory-type", { text: skill.source }),
      el("span.memory-item-name", { text: skill.name }),
      licenseBadge(skill.license, skill.license_url),
      el("div.memory-item-actions", {}, [
        el("a.button.small", { href: skill.url, target: "_blank", rel: "noopener noreferrer", text: t("Source page") }),
        el("button.button.small", { text: t("Install"), disabled: !skill.installable,
          title: skill.installable ? null : t("Too large, or it holds a symbolic link: it cannot be installed"),
          onclick: () => openCatalogInstall(client, skill, options) }),
      ]),
    ]),
    skill.description ? el("div.memory-item-description", { text: skill.description }) : null,
  ]);
}

/** Fills the tab: the sources and Load; after Load the search box and the skills. */
export function renderCatalog(client, box, options = {}) {
  const list = el("div.skill-list");
  const errors = el("ul.skill-editor-issues");
  const search = el("input.skill-search", { type: "search", placeholder: t("Search skills"), "aria-label": t("Search skills"), hidden: true });
  const count = el("span.skill-editor-hint");
  const load = el("button.button.primary", { text: t("Load catalog") });
  let skills = [];
  const filter = () => {
    const words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const row of list.children) {
      row.hidden = !words.every((word) => (row.dataset?.search || row.getAttribute("data-search") || "").includes(word));
      if (!row.hidden) shown += 1;
    }
    count.textContent = t("{shown} of {count} skills", { shown, count: skills.length });
  };
  search.addEventListener("input", filter);
  const fetchCatalog = async (refresh = false) => {
    load.disabled = true;
    try {
      const found = await skillEditorApi.catalog(client, refresh);
      skills = found.skills;
      list.replaceChildren(...skills.map((skill) => skillRow(client, skill, options)));
      errors.replaceChildren(...found.errors.map((error) => el("li.error", { text: errorText(error) })));
      search.hidden = false;
      load.textContent = t("Load again");
      filter();
    } catch (error) {
      errors.replaceChildren(el("li.error", { text: error.message }));
    } finally {
      load.disabled = false;
    }
  };
  load.addEventListener("click", () => fetchCatalog(skills.length > 0));
  box.replaceChildren(
    el("p.muted", { text: t("Skills published in official repositories. Nothing is downloaded until you press Load; installing one asks first and shows its license.") }),
    el("div.skill-page-toolbar", {}, [search, count, load]),
    errors,
    list,
  );
  return { load, search, list, fetchCatalog };
}
