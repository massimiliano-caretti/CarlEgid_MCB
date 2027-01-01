/**
 * Settings > Connectors: how each connector is isolated and whether its program is pinned (security review
 * 2026-12-18, SR26-28 / SR26-29; engine/integrations/mcp_isolation.py and mcp_provenance.py). One line per connector:
 *   - in the sandbox / not in the sandbox (the ones added before stay so until switched) / remote;
 *   - its program: pinned (path + SHA-256, shown on hover), changed (its tools ask once more), not verifiable (remote);
 *   - the sandbox switch of a local connector added from the interface (off = it runs as before, outside);
 *   - when a sandboxed connector fails: that it runs in the sandbox and how to switch it off.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { askConfirm } from "./dialog.js";
import { showToast } from "./toast.js";

const ISOLATION = { sandboxed: mark("in the sandbox"), not_sandboxed: mark("not in the sandbox"), remote: mark("remote server") };
const PROGRAM = {
  verified: mark("program pinned"), new: mark("program pinned"),
  changed: mark("program changed since approved: its tools ask once more"), not_verifiable: mark("program not verifiable"),
};

/** The isolation and program line of a connector (null for an entry without them, e.g. an older engine). */
export function connectorTrust(server, client, refresh) {
  const isolation = server.isolation || "";
  if (!ISOLATION[isolation]) return null;
  const provenance = server.provenance || {};
  const parts = [t(ISOLATION[isolation]), PROGRAM[provenance.state] ? t(PROGRAM[provenance.state]) : ""].filter(Boolean);
  const title = (provenance.components || []).map((item) => `${item.role}: ${item.path}\nSHA-256 ${item.sha256}`).join("\n");
  const sandboxed = isolation === "sandboxed";
  const toggle = async () => {
    if (sandboxed && !(await askConfirm(t("Run {name} outside the sandbox? It will see your files and programs like any program of your account.", { name: server.name }), { label: t("Run outside the sandbox"), danger: true }))) return;
    try {
      refresh(await client.request(`/api/mcp/servers/${encodeURIComponent(server.name)}/sandbox`, { method: "POST", body: { on: !sandboxed } }));
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  return el("div.memory-item-meta", { title }, [
    el("span", { text: parts.join(" · ") }),
    server.removable && isolation !== "remote" ? el("button.button.small", { style: "margin-left:8px", onclick: toggle,
      text: sandboxed ? t("Run outside the sandbox") : t("Run in the sandbox") }) : null,
    server.sandbox_note ? el("p.muted", { text: server.sandbox_note }) : null,
  ]);
}
