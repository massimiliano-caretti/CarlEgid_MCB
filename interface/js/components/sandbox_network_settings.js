/**
 * Settings > Permissions: the "limited" network of the sandbox (owner only, /api/sandbox-network).
 *
 * The code the agent runs can get, instead of no network, GET / HEAD requests to an allowlist of hosts through
 * CarlEgid's filtering proxy:
 *   mode     off (as before) | offline (runs that would be offline) | all (also installs, app checks, project network)
 *   presets  package registries and documentation sites, one checkbox each
 *   hosts    extra host names, one per line ("*.example.org" = its sub-domains); the engine refuses addresses of
 *            this computer or of the local network
 * A network request the user approves explicitly keeps the full network, as before. The engine validates and saves
 * the choice (engine/sandbox/network/settings.py); this panel only builds the request and shows the answer.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/sandbox-network";
const MODE_LABELS = {            // mark(): collected for the catalogs, translated with t() where shown
  off: mark("Off: no network or the full network, as decided for each run"),
  offline: mark("Offline runs: the runs without network get the allowed hosts"),
  all: mark("All runs: also installs and app checks use only the allowed hosts"),
};
const GROUP_LABELS = { registries: mark("Package registries"), docs: mark("Documentation"), other: mark("Other") };

/** The extra hosts typed in the box: one per line (commas and spaces also separate), blanks and repeats dropped. */
export function parseHosts(text) {
  const seen = [];
  for (const part of String(text || "").split(/[\s,;]+/)) {
    const host = part.trim();
    if (host && !seen.includes(host)) seen.push(host);
  }
  return seen;
}

/** The body of the PUT request: the mode, the checked presets in the offered order, the extra hosts. */
export function buildPayload(mode, checked, hostsText, groups = []) {
  const order = groups.flatMap((group) => group.presets.map((preset) => preset.name));
  const presets = order.filter((name) => checked.has(name));
  return { mode, presets, hosts: parseHosts(hostsText) };
}

export async function renderSandboxNetworkSettings(container, client) {
  const section = el("div.sandbox-network");
  container.append(
    el("h3", { text: t("Limited network of the sandbox") }),
    el("p.muted", { text: t("The code CarlEgid runs can reach only these hosts, with read-only requests (GET / HEAD) through CarlEgid's filtering proxy. A network request you approve explicitly keeps the full network.") }),
    section,
  );

  const render = (view) => {
    clear(section);
    const mode = el("select", { "aria-label": t("Mode") },
      view.modes.map((value) => el("option", { value, text: t(MODE_LABELS[value] || value), selected: value === view.mode })));
    const checked = new Set(view.checked_presets || []);
    const groups = (view.groups || []).map((group) => el("fieldset.sandbox-network-group", {}, [
      el("legend", { text: t(GROUP_LABELS[group.name] || group.name) }),
      ...group.presets.map((preset) => {
        const box = el("input", { type: "checkbox", checked: checked.has(preset.name) });
        box.addEventListener("change", () => { if (box.checked) checked.add(preset.name); else checked.delete(preset.name); });
        return el("label.checkbox-row", { title: preset.hosts.join(", ") }, [box, el("span", { text: preset.name })]);
      }),
    ]));
    const hosts = el("textarea", {
      rows: 4, spellcheck: false, value: (view.hosts || []).join("\n"),
      placeholder: "example.org\n*.example.org", "aria-label": t("Extra hosts"),
    });
    const error = el("p.error-box", { hidden: true });
    const save = el("button.button", {
      text: t("Save"),
      onclick: async () => {
        save.disabled = true;
        try {
          const saved = await client.request(BASE, { method: "PUT", body: buildPayload(mode.value, checked, hosts.value, view.groups) });
          showToast(t("Limited network saved"));
          render(saved);
        } catch (failure) {
          error.textContent = failure.message;
          error.hidden = false;
          save.disabled = false;
        }
      },
    });
    const warnings = [];
    if (!view.enforced?.bubblewrap) warnings.push(t("bubblewrap is not available here: the limit is advice the program may ignore."));
    if (!view.enforced?.https) warnings.push(t("HTTPS inspection needs the cryptography package: without it only plain http:// works."));
    section.append(
      el("label.form-field", {}, [t("Mode"), mode]),
      ...groups,
      el("label.form-field", {}, [t("Extra hosts (one per line; *.example.org = its sub-domains; no local network addresses)"), hosts]),
      el("p.muted", { text: t("Allowed hosts now: {count}", { count: (view.allowlist || []).length }) }),
      ...warnings.map((text) => el("p.muted", { text })),
      error,
      save,
    );
  };

  try {
    render(await client.request(BASE));
  } catch (failure) {
    section.append(el("p.error-box", { text: failure.message }));
  }
}
