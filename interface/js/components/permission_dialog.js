/**
 * Permission request: when the agent wants to perform a sensitive action
 * (code, shell, desktop, email...) it shows what it intends to do and waits for the choice.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { appendChildren, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

// Impact of a command or script (engine/security/permissions/impact/): what it really touches
const IMPACT_ROWS = [
  ["reads_outside", mark("Reads outside the project")],
  ["writes_outside", mark("Writes outside the project")],
  ["deletes_outside", mark("Deletes outside the project")],
  ["hosts", mark("Network destinations")],
  ["packages", mark("Package installs")],
  ["git_remote", mark("Git remote operations")],
  ["processes", mark("Process control")],
];
// Narrow grants (engine/security/permissions/grants.py), revocable in Settings > Folder permissions
const GRANT_LABELS = {
  allow_turn: mark("Allow for this turn"),
  allow_hour: mark("Allow for 1 hour"),
  allow_project: mark("Allow for this project"),
};

function renderImpact(impact) {
  const rows = IMPACT_ROWS.filter(([key]) => (impact[key] || []).length).map(([key, label]) => el("div.impact-row", {}, [
    el("span.impact-label", { text: t(label) }),
    el("div.impact-items", {}, impact[key].map((item) => el("code", { text: item, title: item }))),
  ]));
  if (impact.network && !(impact.hosts || []).length) {
    rows.push(el("div.impact-row", {}, [el("span.impact-label", { text: t("Network destinations") }),
      el("div.impact-items", {}, [el("code", { text: t("any host") })])]));
  }
  if (impact.network_reason) rows.push(el("p.permission-hint", { text: t("Reason given: {reason}", { reason: impact.network_reason }) }));
  if (!rows.length) rows.push(el("p.permission-hint", { text: t("Stays inside the project and the chat folders.") }));
  if (impact.no_sandbox) {
    // The task sandbox cannot isolate anything on this computer: confirmed once per project (engine/security/permissions/path_rules.py)
    rows.push(el("p.permission-hint.impact-warning", { text: t("Runs without isolation: bubblewrap is not available on this computer, so only the resource limits apply. \"Allow for this project\" asks this once per project.") }));
    if (impact.sandbox_hint) rows.push(el("p.permission-hint", { text: t("To isolate the code: {hint}", { hint: impact.sandbox_hint }) }));
  }
  return el("div.permission-impact", {}, [el("p.impact-title", { text: t("What this action touches") }), ...rows]);
}

/**
 * The permission guardian's line (agent.permission_guardian advise / auto, engine/security/permissions/guardian.py):
 * the risk, why, and where the assessment comes from (the model, or the action's impact while the model is busy).
 */
export function renderGuardian(guardian) {
  if (!guardian?.text) return null;
  const risk = ["low", "medium", "high"].includes(guardian.risk) ? guardian.risk : "medium";
  const label = { low: mark("Low risk"), medium: mark("Medium risk"), high: mark("High risk") }[risk];
  return el(`div.permission-guardian.guardian-${risk}`, { role: "note" }, [
    el("strong", { text: `${t("Guardian")} · ${t(label)}: ` }),
    el("span.guardian-text", { text: tEngine(guardian.text, guardian.text_key, guardian.text_params) }),
    guardian.note ? el("span.permission-hint.guardian-note", { text: ` (${tEngine(guardian.note, guardian.note_key, guardian.note_params)})` }) : null,
  ]);
}

/** One field of an elicitation form: {node, value()} by the schema's type (choices, yes/no, number, text). */
function elicitationInput(field) {
  if (field.type === "array") {
    const boxes = (field.items || []).map((item) => el("input", { type: "checkbox", value: String(item) }));
    return {
      node: el("div.elicitation-choices", {}, boxes.map((box) => el("label", {}, [box, document.createTextNode(` ${box.value}`)]))),
      value: () => boxes.filter((box) => box.checked).map((box) => box.value),
    };
  }
  if (field.type === "boolean") {
    const box = el("input", { type: "checkbox" });
    box.checked = field.default === true;
    return { node: box, value: () => box.checked };
  }
  if ((field.enum || []).length) {
    const select = el("select", { required: field.required }, [
      field.required ? null : el("option", { value: "", text: "" }),
      ...field.enum.map((choice) => el("option", { value: String(choice), text: String(choice) })),
    ].filter(Boolean));
    if (field.default != null) select.value = String(field.default);
    return { node: select, value: () => select.value };
  }
  const kinds = { email: "email", uri: "url", date: "date", "date-time": "datetime-local" };
  const number = field.type === "number" || field.type === "integer";
  const input = el("input", {
    type: number ? "number" : kinds[field.format] || "text", required: field.required,
    step: field.type === "integer" ? "1" : number ? "any" : undefined,
  });
  if (field.default != null) input.value = String(field.default);
  return { node: input, value: () => input.value };
}

export class PermissionDialog {
  constructor(client) {
    this.client = client;
    this.open = new Map();   // request_id -> close()
  }

  /** Shows the request; summary and warning arrive already translated from the controller. */
  show({ request_id: requestId, tool, summary, warning, folder, destructive, impact, scope, online, guardian, elicitation, once_only: onceOnly }) {
    // The same request again (a replayed stream after reattaching): one dialog only, or the first could never be closed
    if (this.open.has(requestId)) return;
    if (destructive) return this.showDestructive({ requestId, tool, summary, warning, destructive });
    if (elicitation) return this.showElicitation({ requestId, tool, warning, elicitation });
    if (online) return this.showOnline({ requestId, tool, summary, warning, online });
    const { close, body, footer } = openDialog({ title: t("{assistant} asks for permission"), closable: false });
    this.open.set(requestId, close);
    const grants = impact?.grants || [];
    appendChildren(body, [                             // appendChildren skips the missing (null) parts
      el("span.permission-tool", {}, [icon(ICONS.shield), tool]),
      warning ? el("p.error-box.permission-warning", { text: warning }) : null,
      renderGuardian(guardian),                        // null when the guardian is off
      impact ? renderImpact(impact) : null,
      el("pre.permission-summary", { text: summary }),
      grants.length ? el("p.permission-hint", {
        text: t("The time-limited permissions cover only what is listed above; active ones can be revoked in Settings > Folder permissions."),
      }) : null,
      // once_only (the likeness guard, OBJ-4): this request only, nothing remembered, no "always allow" offered
      onceOnly ? el("p.permission-hint", { text: t("This confirmation covers this request only: nothing is remembered.") })
        : el("p.permission-hint", { text: t("\"Always allow\" applies to this tool until the end of this chat.") }),
      // Path rule offered by the engine: saved in Settings > Folder permissions, where it can be removed
      folder ? el("p.permission-hint", {
        text: t("\"Always allow in this folder\" saves a permanent rule for {folder} (you can remove it in Settings).", { folder }),
      }) : null,
      // Narrower "always allow" offered by the tool (browser agent: one site, submits still ask their confirmation;
      // chat bridge: one chat of Claude Code / Codex)
      scope?.label && scope.kind === "chat" ? el("p.permission-hint", {
        text: t("\"Always allow for {chat}\" covers the messages to that chat until the end of this conversation; the other chats still ask.", { chat: scope.label }),
      }) : null,
      scope?.label && scope.kind !== "chat" ? el("p.permission-hint", {
        text: t("\"Always allow on {site}\" covers the actions of this tool on that site until the end of this chat; submitting, buying or logging in still asks.", { site: scope.label }),
      }) : null,
    ]);
    const decide = async (decision) => {
      this.dismiss(requestId);
      try {
        await this.client.resolvePermission(requestId, decision);
      } catch (error) {
        showToast(t("Permission not sent: {error}", { error: error.message }), { error: true });
      }
    };
    appendChildren(footer, [
      el("button.button.danger", { text: t("Deny"), onclick: () => decide("deny") }),
      onceOnly ? null : el("button.button", { text: t("Always allow in this chat"), onclick: () => decide("allow_always") }),
      folder && !onceOnly ? el("button.button", { text: t("Always allow in this folder"), title: folder, onclick: () => decide("allow_folder") }) : null,
      scope?.label && !onceOnly ? el("button.button", {
        text: scope.kind === "chat" ? t("Always allow for {chat}", { chat: scope.label }) : t("Always allow on {site}", { site: scope.label }),
        onclick: () => decide("allow_scope"),
      }) : null,
      ...grants.filter((grant) => GRANT_LABELS[grant] && !onceOnly).map((grant) => el("button.button", { text: t(GRANT_LABELS[grant]), onclick: () => decide(grant) })),
      grants.includes("allow_command")
        ? el("button.button.accent", { text: t("Allow this command"), onclick: () => decide("allow_command") })
        : el("button.button.accent", { text: t("Allow once"), onclick: () => decide("allow_once") }),
    ]);
  }

  /**
   * Consent to an online service of a domain agent (engine/domains/framework/online.py): asked once, then remembered with
   * the scope the user picks (this call, this chat, a time window, always); revocable in Settings > Folder permissions.
   */
  showOnline({ requestId, tool, summary, warning, online }) {
    const { close, body, footer } = openDialog({ title: t("Online service: your OK is needed"), closable: false });
    this.open.set(requestId, close);
    const hours = Number(online.window_hours) || 1;
    appendChildren(body, [
      el("span.permission-tool", {}, [icon(ICONS.shield), online.label || tool]),
      warning ? el("p.error-box.permission-warning", { text: warning }) : null,
      el("pre.permission-summary", { text: summary }),
      el("p.permission-hint", { text: t("Nothing is sent to {service} until you allow it. \"Always\" can be revoked in Settings > Folder permissions.", { service: online.label || tool }) }),
    ]);
    const decide = async (decision) => {
      this.dismiss(requestId);
      try {
        await this.client.resolvePermission(requestId, decision);
      } catch (error) {
        showToast(t("Permission not sent: {error}", { error: error.message }), { error: true });
      }
    };
    const deny = el("button.button.danger", { text: t("Deny"), onclick: () => decide("deny") });
    appendChildren(footer, [
      deny,
      el("button.button", { text: t("Allow in this chat"), onclick: () => decide("allow_always") }),
      el("button.button", { text: t("Allow for {hours} h", { hours }), onclick: () => decide("allow_hour") }),
      el("button.button", { text: t("Always allow"), onclick: () => decide("allow_scope") }),
      el("button.button.accent", { text: t("Allow once"), onclick: () => decide("allow_once") }),
    ]);
    deny.focus();                                      // Enter never gives the consent by accident
  }

  /**
   * A connected MCP server asks the user (elicitation, engine/integrations/mcp_client_features.py): a flat form whose
   * values go back with the decision, or an address to open. Never answered by itself; Decline is focused.
   */
  showElicitation({ requestId, tool, warning, elicitation }) {
    const server = elicitation.server || tool;
    const { close, body, footer } = openDialog({ title: t("{server} asks you", { server }), closable: false });
    this.open.set(requestId, close);
    const decide = async (decision, content = null) => {
      this.dismiss(requestId);
      try {
        await this.client.resolvePermission(requestId, decision, content);
      } catch (error) {
        showToast(t("Answer not sent: {error}", { error: error.message }), { error: true });
      }
    };
    const decline = el("button.button", { text: t("Decline"), onclick: () => decide("deny") });
    const intro = [
      el("span.permission-tool", {}, [icon(ICONS.shield), server]),
      warning ? el("p.error-box.permission-warning", { text: warning }) : null,
      elicitation.message ? el("p.elicitation-message", { text: elicitation.message }) : null,
      el("p.permission-hint", { text: t("The server's own words, not {assistant}'s. Give only what you want this server to have.") }),
    ];
    if (elicitation.mode === "url") {
      appendChildren(body, [...intro, el("code.elicitation-url", { text: elicitation.url, title: elicitation.url })]);
      appendChildren(footer, [decline, el("button.button.accent", {
        text: t("Open the address"),
        onclick: () => { window.open(elicitation.url, "_blank", "noopener,noreferrer"); decide("allow_once"); },
      })]);
      decline.focus();
      return;
    }
    const inputs = (elicitation.fields || []).map((field) => [field, elicitationInput(field)]);
    const form = el("form.elicitation-form", {}, inputs.map(([field, input]) => el("label.elicitation-field", {}, [
      el("span.elicitation-label", { text: field.required ? `${field.title} *` : field.title }),
      input.node,
      field.description ? el("span.permission-hint", { text: field.description }) : null,
    ])));
    const submit = () => {
      if (!form.reportValidity()) return;
      decide("allow_once", Object.fromEntries(inputs.map(([field, input]) => [field.name, input.value()])));
    };
    form.addEventListener("submit", (event) => { event.preventDefault(); submit(); });
    appendChildren(body, [...intro, form]);
    appendChildren(footer, [decline, el("button.button.accent", { text: t("Send"), onclick: submit })]);
    decline.focus();
  }

  /**
   * Destructive action (engine/security/guards/destructive_guard.py): preview of what would be lost and ONE explicit
   * "Yes, do it" for this action only. No "always allow": the engine accepts only confirm_destructive here.
   * The browser agent uses the same dialog (kind "browser") before submitting, sending, buying or logging in.
   */
  showDestructive({ requestId, tool, summary, warning, destructive }) {
    const title = destructive.kind === "browser" ? t("Confirm this web action") : t("Destructive action");
    const { close, body, footer } = openDialog({ title, closable: false });
    this.open.set(requestId, close);
    const items = (destructive.items || []).map((item) => el("div.destructive-item", {}, [
      el("p.destructive-title", { text: tEngine(item.title, item.key, item.params) }),
      item.command ? el("code.destructive-command", { text: item.command }) : null,
      item.lines?.length ? el("pre.permission-summary.destructive-lines", {
        text: item.lines.join("\n") + (item.count && item.count > item.lines.length
          ? "\n" + t("and {count} more", { count: item.count - item.lines.length }) : ""),
      }) : null,
    ]));
    appendChildren(body, [
      el("span.permission-tool", {}, [icon(ICONS.shield), tool]),
      warning ? el(`p.${destructive.severity === "light" ? "permission-hint" : "error-box"}.permission-warning`, { text: warning }) : null,
      ...items,
      el("details.destructive-request", {}, [el("summary", { text: t("Full request") }), el("pre.permission-summary", { text: summary })]),
    ]);
    const decide = async (decision) => {
      this.dismiss(requestId);
      try {
        await this.client.resolvePermission(requestId, decision);
      } catch (error) {
        showToast(t("Permission not sent: {error}", { error: error.message }), { error: true });
      }
    };
    const cancel = el("button.button", { text: t("Cancel"), onclick: () => decide("deny") });
    appendChildren(footer, [
      cancel,
      el(`button.button.${destructive.severity === "light" ? "accent" : "danger"}`, {
        text: t("Yes, do it"), onclick: () => decide("confirm_destructive"),
      }),
    ]);
    cancel.focus();                                    // Enter must never confirm by accident
  }

  /** Closes the dialog (also when the request has been resolved elsewhere). */
  dismiss(requestId) {
    const close = this.open.get(requestId);
    if (close) {
      this.open.delete(requestId);
      close();
    }
  }

  dismissAll() {
    [...this.open.keys()].forEach((id) => this.dismiss(id));
  }
}
