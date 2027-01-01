/**
 * Folder permissions: rules that allow, ask or deny the agent's tools on a path.
 *
 *   e.g.  file writes inside src       -> allow (no permission dialog)
 *         anything under ~/.ssh        -> deny  (refused without asking)
 *         commands run in ~/projects   -> ask   (always the dialog)
 *
 * The most specific path wins; at the same path deny beats ask, which beats allow.
 * Personal rules are listed in Settings; project rules in the project settings (they
 * apply only to the chats of that project and relative paths start from its folder).
 * Owner only: the rules concern the files of this computer.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { showToast } from "./toast.js";
import { fieldError } from "../utils/field_error.js";

const ACTION_LABELS = { allow: mark("Allow"), ask: mark("Ask"), deny: mark("Deny") };
const SCOPE_LABELS = {
  file_write: mark("File writes"),
  file_read: mark("File reads"),
  shell: mark("Commands (folder where they run)"),
  all: mark("Everything"),
};

function rulesPath(projectId) {
  return projectId ? `/api/permission-rules?project_id=${encodeURIComponent(projectId)}` : "/api/permission-rules";
}

/**
 * Renders the list of rules with the form to add one.
 * @param {HTMLElement} container where the section is appended
 * @param {EngineClient} client
 * @param {{ projectId?: string|null }} options project rules (otherwise the personal ones)
 */
export async function renderPermissionRules(container, client, { projectId = null } = {}) {
  const list = el("div.permission-rules");
  container.append(
    el("h3", { text: projectId ? t("Folder permissions of the project") : t("Folder permissions") }),
    el("p.muted", {
      text: projectId
        ? t("Rules valid only in the chats of this project. Relative paths start from the project folder.")
        : t("Allow, ask or deny CarlEgid's actions on a folder (e.g. allow edits in a project's src, deny ~/.ssh). The most specific path wins; at the same path Deny wins. Relative paths start from the project open in the chat."),
    }),
    list,
  );

  const refresh = async () => {
    let rules = [];
    try {
      ({ rules } = await client.request(rulesPath(projectId)));
    } catch (error) {
      list.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    clear(list);
    if (!rules.length) list.append(el("p.muted", { text: t("No rules: every action follows the normal permissions.") }));
    for (const rule of rules) {
      list.append(el("div.memory-item.permission-rule", {}, [el("div.memory-item-header", {}, [
        el(`span.rule-action.rule-${rule.action}`, { text: t(ACTION_LABELS[rule.action] || rule.action) }),
        el("span.memory-type", { text: t(SCOPE_LABELS[rule.scope] || rule.scope) }),
        el("code.rule-path", { text: rule.path, title: rule.path }),
        el("div.memory-item-actions", {}, [el("button.icon-button", {
          title: t("Remove"), "aria-label": t("Remove"),
          onclick: async () => {
            try { await client.request(`/api/permission-rules/${encodeURIComponent(rule.id)}`, { method: "DELETE" }); refresh(); }
            catch (error) { showToast(error.message, { error: true }); }
          },
        }, [icon(ICONS.trash)])]),
      ])]));
    }
    list.append(addForm());
  };

  const addForm = () => {
    const action = el("select", { "aria-label": t("Action") },
      Object.entries(ACTION_LABELS).map(([value, label]) => el("option", { value, text: t(label) })));
    const scope = el("select", { "aria-label": t("Applies to") },
      Object.entries(SCOPE_LABELS).map(([value, label]) => el("option", { value, text: t(label) })));
    const path = el("input", { placeholder: projectId ? t("Folder, e.g. src") : t("Folder, e.g. ~/.ssh or /home/me/project/src"), autocomplete: "off" });
    const add = el("button.button", {}, [icon(ICONS.plus), t("Add rule")]);
    add.addEventListener("click", async () => {
      if (!path.value.trim()) { fieldError(path, t("Write the folder the rule applies to")); return; }
      add.disabled = true;
      try {
        await client.request("/api/permission-rules", {
          method: "POST", body: { action: action.value, scope: scope.value, path: path.value.trim(), project_id: projectId },
        });
        refresh();
      } catch (error) {
        showToast(error.message, { error: true });
        add.disabled = false;
      }
    });
    return el("div.form-row.permission-rule-form", {}, [
      el("label.form-field", {}, [t("Action"), action]),
      el("label.form-field", {}, [t("Applies to"), scope]),
      el("label.form-field.rule-path-field", {}, [t("Path"), path]),
      add,
    ]);
  };

  await refresh();
  if (!projectId) await renderGrants(container, client);
  else await renderProjectNetwork(container, client, projectId);
}

/** Project switch: its tests and scripts may use the network (a revocable project grant, engine/sandbox/core/). */
async function renderProjectNetwork(container, client, projectId) {
  const toggle = el("input", { type: "checkbox" });
  container.append(el("label.checkbox-row", {}, [toggle, t("Tests and scripts of this project may use the network")]));
  try {
    const data = await client.request(`/api/permission-rules/grants?project_id=${encodeURIComponent(projectId)}`);
    toggle.checked = Boolean(data.project_network);
  } catch (error) {
    toggle.disabled = true;
  }
  toggle.addEventListener("change", async () => {
    try {
      await client.request("/api/permission-rules/project-network", { method: "POST", body: { project_id: projectId, enabled: toggle.checked } });
    } catch (error) {
      toggle.checked = !toggle.checked;
      showToast(error.message, { error: true });
    }
  });
}

const SANDBOX_WARNINGS = {
  missing: mark("bubblewrap is not installed: the code run by CarlEgid has resource limits only, no file system or network isolation."),
  namespaces: mark("bubblewrap cannot create namespaces on this system: the code run by CarlEgid has resource limits only."),
  apparmor: mark("bubblewrap cannot create namespaces: AppArmor restricts unprivileged user namespaces on this system, so the code run by CarlEgid has resource limits only. Run carlegid doctor for the one-time fix (an AppArmor profile for bwrap), then restart CarlEgid."),
  container_refused: mark("The container sandbox is selected but not ready (no Podman / Docker, or its image is not downloaded yet): the agent's commands are refused until it is."),
};
const GRANT_KIND_LABELS = {
  command: mark("This command"),
  turn: mark("This turn"),
  hour: mark("1 hour"),
  project: mark("This project"),
};
const CATEGORY_LABELS = {
  file_write: mark("Writes outside the project"),
  file_read_outside: mark("Reads outside the project"),
  delete: mark("Deletes outside the project"),
  network: mark("Network destinations"),
  package_install: mark("Package installs"),
  git_remote: mark("Git remote operations"),
  process_control: mark("Process control"),
};

/**
 * Active impact grants (engine/security/permissions/grants.py) with Revoke, and the state of the sandbox of the agent's
 * code (engine/sandbox/core/): when bubblewrap is missing the warning and the install hint are shown here.
 */
async function renderGrants(container, client) {
  const list = el("div.permission-grants");
  const status = el("div.sandbox-status");
  container.append(
    el("h3", { text: t("Active permissions") }),
    el("p.muted", { text: t("Permissions given from the dialog for a command, a turn, one hour or a project. They cover only the listed paths, hosts and packages.") }),
    status,
    list,
  );
  const refresh = async () => {
    let data;
    try {
      data = await client.request("/api/permission-rules/grants");
    } catch (error) {
      list.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    const sandbox = data.sandbox || {};
    const warning = SANDBOX_WARNINGS[sandbox.warning_code] ? t(SANDBOX_WARNINGS[sandbox.warning_code]) : sandbox.warning;
    // Container fallback (Podman / Docker) when bubblewrap is missing: in use, or the image to pull by hand
    const container = sandbox.container || {};
    const containerNote = sandbox.backend === "container"
      ? t("The agent's code runs in a {runtime} container ({image}).", { runtime: container.runtime, image: container.image })
      : container.hint ? t("Or isolate it with a container: run {command} once (CarlEgid never downloads it by itself).", { command: container.hint }) : "";
    // First use of the container sandbox: the image is downloaded only on this click, its size said on the button
    const pull = container.pull_offer ? el("button.button.small", {
      text: container.image_size_mb
        ? t("Download the sandbox image ({image}, about {size} MB)", { image: container.image, size: container.image_size_mb })
        : t("Download the sandbox image ({image})", { image: container.image }),
      onclick: async (event) => {
        event.currentTarget.disabled = true;
        try {
          await client.request("/api/permission-rules/sandbox-image", { method: "POST" });
          showToast(t("Sandbox image downloaded."));
        } catch (error) { showToast(error.message, { error: true }); }
        refresh();
      },
    }) : null;
    status.replaceChildren(...(warning && sandbox.backend !== "container" ? [el("p.error-box", {
      text: warning + (sandbox.install_hint ? ` ${t("Install it with: {command}", { command: sandbox.install_hint })}` : ""),
    })] : []), ...(containerNote ? [el("p.muted", { text: containerNote })] : []), ...(pull ? [pull] : []));
    clear(list);
    if (!(data.grants || []).length) list.append(el("p.muted", { text: t("No active permissions.") }));
    for (const grant of data.grants || []) {
      const what = Object.entries(grant.categories || {}).map(([category, targets]) =>
        `${t(CATEGORY_LABELS[category] || category)}: ${(targets || []).join(", ")}`).join(" · ");
      const expires = grant.expires_at ? t("until {time}", { time: new Date(grant.expires_at * 1000).toLocaleString() }) : "";
      list.append(el("div.memory-item.permission-rule", {}, [el("div.memory-item-header", {}, [
        el("span.rule-action.rule-allow", { text: t(GRANT_KIND_LABELS[grant.kind] || grant.kind) }),
        el("code.rule-path", { text: what, title: what }),
        expires ? el("span.memory-type", { text: expires }) : null,
        el("div.memory-item-actions", {}, [el("button.button.small", {
          text: t("Revoke"),
          onclick: async () => {
            try { await client.request(`/api/permission-rules/grants/${encodeURIComponent(grant.id)}`, { method: "DELETE" }); refresh(); }
            catch (error) { showToast(error.message, { error: true }); }
          },
        })]),
      ].filter(Boolean))]));
    }
    // The OK given to online services of the domain agents (engine/domains/framework/online.py)
    for (const consent of data.online || []) {
      const scope = t(ONLINE_SCOPE_LABELS[consent.scope] || consent.scope);
      const expires = consent.expires_at ? t("until {time}", { time: new Date(consent.expires_at * 1000).toLocaleString() }) : "";
      list.append(el("div.memory-item.permission-rule", {}, [el("div.memory-item-header", {}, [
        el("span.rule-action.rule-allow", { text: scope }),
        el("code.rule-path", { text: t("Online: {service}", { service: consent.label || consent.service }) }),
        expires ? el("span.memory-type", { text: expires }) : null,
        el("div.memory-item-actions", {}, [el("button.button.small", {
          text: t("Revoke"),
          onclick: async () => {
            try { await client.request(`/api/permission-rules/online/${encodeURIComponent(consent.service)}`, { method: "DELETE" }); refresh(); }
            catch (error) { showToast(error.message, { error: true }); }
          },
        })]),
      ].filter(Boolean))]));
    }
  };
  await refresh();
}

const ONLINE_SCOPE_LABELS = {
  always: mark("Always"),
  window: mark("Time window"),
  chat: mark("This chat"),
};
