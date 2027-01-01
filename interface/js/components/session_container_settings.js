// @ts-check
/**
 * Settings > Programming: the session container (PC-3.1, GET /api/system/session-container, owner only).
 *
 *  renderProgrammingSections(body, client)       the cloud step (cloud_step_settings.js), this section, then the
 *                                                remote workspaces' sandbox (remote_isolation_settings.js);
 *                                                returns `body` (settings_panel.js adds the language servers to it)
 *  renderSessionContainerSettings(body, client)  the state first, in plain words (on and ready, or off, or why the
 *                                                commands stay in bubblewrap), then the container runtime found, each
 *                                                open project's image with where it is declared and whether it is on
 *                                                this computer (when it is not: the command to get it and its size),
 *                                                the containers running now. Read only: the setting lives in
 *                                                config/settings.local.yaml (sandbox.session_container)
 * Words and icons together (never a colour alone); the icons are hidden from screen readers; nothing moves.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { renderCloudStepSettings } from "./cloud_step_settings.js";
import { renderRemoteIsolationSettings } from "./remote_isolation_settings.js";

const INTRO = [
  mark("With Podman or Docker, a coding session's commands run in one container kept for the whole session."),
  mark("Off by default: bubblewrap stays the sandbox, and the fallback. CarlEgid never downloads or builds an image.")];
const WHERE_SET = mark("Set in config/settings.local.yaml (sandbox.session_container, container_idle_s).");
const SOURCES = {
  devcontainer: mark("from {file}"),
  "sandbox.yaml": mark("from {file}"),
  default: mark("the sandbox's default image (agent.sandbox_container_image)"),
};

/** One "label: value" row. @param {string} label @param {any} value */
const row = (label, value) => el("div.cloud-settings-row", {}, [el("span.muted", { text: label }),
  el("span", { text: String(value) })]);

/** "Podman (rootless)", "Docker", or none. @param {any} runtime */
function runtimeText(runtime) {
  if (!runtime?.name) return t("none found: install Podman (preferred, rootless) or Docker");
  const name = runtime.name === "podman" ? "Podman" : runtime.name === "docker" ? "Docker" : runtime.name;
  return runtime.rootless === true ? t("{name} (rootless)", { name }) : runtime.rootless === false
    ? t("{name} (runs as root)", { name }) : name;
}

/** The state line: the most important fact first. @param {any} state */
function headline(state) {
  const missing = (state.projects || []).filter((project) => !project.present).length;
  if (!state.on) return { icon: "🛡", ready: false, text: t("Off: every command runs in bubblewrap.") };
  if (!state.runtime?.name) {
    return { icon: "⚠", ready: false,
      text: t("On, but neither Podman nor Docker is installed: commands run in bubblewrap.") };
  }
  if (missing) {
    return { icon: "⬇", ready: false,
      text: t("On, but some project images are not on this computer ({count}): those sessions run in bubblewrap.",
        { count: missing }) };
  }
  return { icon: "📦", ready: true, text: t("On: each coding session's commands run in its own container.") };
}

/** One project: its image, where it comes from and whether it is here. @param {any} project */
function projectItem(project) {
  const source = t(SOURCES[project.source] || SOURCES.default, { file: project.file || "" });
  if (project.error) {
    return el("li.session-project.state-error", {}, [
      el("span.session-project-icon", { "aria-hidden": "true", text: "⚠" }),
      el("strong", { text: project.name }), " · ", el("span", { text: t("cannot be used: {error}",
        { error: project.error }) })]);
  }
  const size = project.size_mb ? t("about {size} MB to download", { size: project.size_mb })
    : t("size not known in advance");
  const state = project.present ? t("on this computer") : project.build ? t("to build first")
    : t("not on this computer ({size})", { size });
  return el(`li.session-project.state-${project.present ? "present" : "missing"}`, {}, [
    el("span.session-project-icon", { "aria-hidden": "true", text: project.present ? "✓" : "⬇" }),
    el("strong", { text: project.name }), " · ", el("code", { text: project.image || "-" }),
    el("span.muted", { text: ` · ${source}` }),
    el("span.session-project-state", { text: ` · ${state}` }),
    project.get ? el("div.session-project-get", {}, [el("span.muted", { text: t("To get it once, run:") }), " ",
      el("code", { text: project.get })]) : null,
    (project.refused || []).length ? el("div.muted", { text: t("Not mounted: {items}",
      { items: project.refused.join(", ") }) }) : null]);
}

/** One running container. @param {any} item */
function runningItem(item) {
  const minutes = Math.round((Number(item.uptime_s) || 0) / 60);
  return el("li.session-running-item", {}, [
    el("span.session-project-icon", { "aria-hidden": "true", text: item.busy ? "▶" : "⏸" }),
    el("strong", { text: item.project }), " · ", el("code", { text: item.image }),
    el("span.muted", { text: ` · ${[item.busy ? t("running a command") : t("idle"),
      item.network ? t("network on") : t("network off"), t("commands: {count}", { count: item.runs || 0 }),
      t("up {minutes} min", { minutes })].join(" · ")}` })]);
}

/** @param {any} state */
function stateView(state) {
  const head = headline(state);
  const projects = state.projects || [];
  const running = state.running || [];
  return el("div.cloud-settings", {}, [
    el(`p.cloud-settings-state.state-${head.ready ? "ready" : "off"}`, { role: "status" }, [
      el("span.cloud-badge-icon", { "aria-hidden": "true", text: head.icon }), el("span", { text: head.text })]),
    row(t("Container runtime"), runtimeText(state.runtime)),
    row(t("Stops after"), t("{minutes} min without use, and when the chat is deleted or CarlEgid stops",
      { minutes: Math.round((Number(state.idle_s) || 0) / 60) })),
    row(t("Default image"), state.default_image || t("none set")),
    projects.length ? el("ul.session-projects", { "aria-label": t("Images of the open projects") },
      projects.map(projectItem)) : el("p.muted", { text: t("No project open: a project's image shows here.") }),
    running.length ? el("ul.session-projects", { "aria-label": t("Session containers running now") },
      running.map(runningItem)) : null,
    el("p.muted", { text: t(WHERE_SET) })]);
}

/**
 * Settings > Programming's "Session container" section; returns `body`.
 * @param {HTMLElement} body @param {any} client
 */
export function renderSessionContainerSettings(body, client) {
  const section = el("div", { "aria-busy": "true", "aria-live": "polite" });
  body.append(el("h4", { text: t("Session container") }),
    el("p.muted", { text: INTRO.map((text) => t(text)).join(" ") }), section);
  client.request("/api/system/session-container").then((state) => section.replaceChildren(stateView(state)))
    .catch((error) => section.replaceChildren(el("p.error-box", { text: error.message })))
    .finally(() => section.removeAttribute("aria-busy"));
  return body;
}

/** The owner's sections of Settings > Programming. @param {HTMLElement} body @param {any} client */
export function renderProgrammingSections(body, client) {
  const sections = renderSessionContainerSettings(renderCloudStepSettings(body, client), client);
  return renderRemoteIsolationSettings(sections, client);          // the remote workspaces' sandbox (PC-3.3)
}
