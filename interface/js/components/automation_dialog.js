/**
 * "Turn this chat into an automation": dialog with the proposal of the engine, fully editable.
 *
 *   name, skill (the procedure distilled from the chat), parameters with their values,
 *   when it runs (time, event or manual only), tools pre-approved for the unattended runs
 *   (owner only), delivery of the result (notification, push, email: email owner only),
 *   signed webhooks called at the end (owner only, none selected by default) and the inbound trigger
 *   switch (off by default: POST /v1/triggers/<id> with a "trigger" API key, local network only).
 *
 * Buttons: "Run once now" (test of the proposal, before saving) and "Save" (skill + scheduled
 * task linked together). The same dialog edits a saved automation from the Activity panel.
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const WEEKDAYS = [mark("mon"), mark("tue"), mark("wed"), mark("thu"), mark("fri"), mark("sat"), mark("sun")];    // 0 = Monday
const OWNER_ONLY_SCHEDULES = ["event:folder", "event:email"];
const SCHEDULE_CHOICES = [
  ["manual", mark("Manual only (I run it when I want)")], ["daily", mark("Every day")], ["weekly", mark("Every week")],
  ["interval", mark("Every N minutes")], ["once", mark("Once")],
  ["event:webpage", mark("When a web page changes")], ["event:feed", mark("When a news feed (RSS) has a new item")], ["event:folder", mark("When a file arrives in a folder")],
  ["event:email", mark("When an email arrives")],
];
const DELIVERY_CHOICES = [
  ["notification", mark("Notification in CarlEgid")], ["push", mark("Notification and push to my devices")],
  ["email", mark("Notification, push and email to me")],
];

function isOwner(flag) {
  return flag ?? appState.get("config")?.access?.owner !== false;
}

/** Schedule type + fields, initialised from an existing schedule. Returns { node, value() }. */
function scheduleEditor(scheduleType, schedule, owner) {
  const initial = scheduleType === "event" ? `event:${schedule.event}` : (scheduleType || "manual");
  const select = el("select", {}, SCHEDULE_CHOICES
    .filter(([value]) => owner || !OWNER_ONLY_SCHEDULES.includes(value) || value === initial)
    .map(([value, label]) => el("option", { value, text: t(label) })));
  select.value = initial;
  const input = (attributes, value) => el("input", { ...attributes, value: value ?? attributes.value ?? "" });
  const when = input({ type: "datetime-local" }, schedule.at);
  const time = input({ type: "time", value: "08:00" }, schedule.time);
  const minutes = input({ type: "number", min: "5", value: "60" }, schedule.every_minutes);
  const pageUrl = input({ placeholder: "https://..." }, schedule.url);
  const pageContains = input({ placeholder: t("Optional: only when the page contains this text") }, schedule.contains);
  const feedUrl = input({ placeholder: "https://.../rss" }, schedule.url);
  const feedContains = input({ placeholder: t("Optional: only items that contain this text") }, schedule.contains);
  const folderPath = input({ placeholder: t("Folder, e.g. ~/Downloads") }, schedule.path);
  const folderPattern = input({ placeholder: t("Optional: file names, e.g. *.pdf") }, schedule.pattern);
  const mailFrom = input({ placeholder: t("Optional: sender") }, schedule.from);
  const mailSubject = input({ placeholder: t("Optional: word in the subject") }, schedule.subject);
  const chosenDays = new Set(schedule.weekdays || [0, 1, 2, 3, 4]);
  const days = WEEKDAYS.map((label, index) =>
    el("label.weekday", {}, [el("input", { type: "checkbox", value: String(index), checked: chosenDays.has(index) }), t(label)]));
  const fields = {
    manual: el("p.muted", { text: t("It runs only when you press \"Run now\" in the Activity panel.") }),
    once: el("label.form-field", {}, [t("When"), when]),
    daily: el("label.form-field", {}, [t("Time"), time]),
    interval: el("label.form-field", {}, [t("Every how many minutes"), minutes]),
    weekly: el("div.weekdays", {}, days),
    "event:webpage": el("div.form-grid", {}, [el("label.form-field", {}, [t("Page address"), pageUrl]), el("label.form-field", {}, [t("Text to wait for"), pageContains])]),
    "event:feed": el("div.form-grid", {}, [el("label.form-field", {}, [t("Feed address"), feedUrl]), el("label.form-field", {}, [t("Text to wait for"), feedContains])]),
    "event:folder": el("div.form-grid", {}, [el("label.form-field", {}, [t("Folder"), folderPath]), el("label.form-field", {}, [t("Files"), folderPattern])]),
    "event:email": el("div.form-grid", {}, [el("label.form-field", {}, [t("From"), mailFrom]), el("label.form-field", {}, [t("Subject"), mailSubject])]),
  };
  const dynamic = el("div.form-grid");
  const update = () => {
    clear(dynamic);
    dynamic.append(fields[select.value]);
    if (select.value === "weekly") dynamic.append(fields.daily);
  };
  select.addEventListener("change", update);
  update();
  const value = () => {
    const type = select.value;
    const details = {
      manual: {}, once: { at: when.value }, daily: { time: time.value }, interval: { every_minutes: Number(minutes.value) },
      weekly: { time: time.value, weekdays: days.map((d) => d.querySelector("input")).filter((i) => i.checked).map((i) => Number(i.value)) },
      "event:webpage": { event: "webpage", url: pageUrl.value.trim(), contains: pageContains.value.trim() },
      "event:feed": { event: "feed", url: feedUrl.value.trim(), contains: feedContains.value.trim() },
      "event:folder": { event: "folder", path: folderPath.value.trim(), pattern: folderPattern.value.trim() || "*" },
      "event:email": { event: "email", from: mailFrom.value.trim(), subject: mailSubject.value.trim() },
    }[type];
    return { schedule_type: type.startsWith("event:") ? "event" : type, schedule: details };
  };
  return { node: el("div.form-grid", {}, [el("label.form-field", {}, [t("When it runs"), select]), dynamic]), value };
}

/** Editable list of parameters (name, value, description). Returns { node, value() }. */
function parametersEditor(parameters) {
  const rows = el("div.automation-parameters");
  const addRow = (parameter = {}) => {
    const row = el("div.automation-parameter", {}, [
      el("input", { placeholder: t("name"), value: parameter.name || "", "data-field": "name" }),
      el("input", { placeholder: t("value"), value: parameter.value || "", "data-field": "value" }),
      el("input", { placeholder: t("description"), value: parameter.description || "", "data-field": "description" }),
      el("button.icon-button", { title: t("Remove"), "aria-label": t("Remove"), onclick: () => row.remove() }, [icon(ICONS.trash)]),
    ]);
    rows.append(row);
  };
  (parameters || []).forEach(addRow);
  const node = el("div.form-field", {}, [
    t("Parameters (the values used at every run)"), rows,
    el("div", {}, [el("button.button.small", { onclick: () => addRow() }, [icon(ICONS.plus), t("Add a parameter")])]),
  ]);
  const value = () => [...rows.querySelectorAll(".automation-parameter")]
    .map((row) => Object.fromEntries([...row.querySelectorAll("input")].map((field) => [field.dataset.field, field.value.trim()])))
    .filter((parameter) => parameter.name);
  return { node, value };
}

/** Pre-approved tools (owner only): checkboxes plus free names. Returns { node, value() }. */
function toolsEditor(tools, allowed, owner) {
  if (!owner) {
    return { node: el("p.muted", { text: t("Unattended runs cannot use tools that need permission (only the owner can pre-approve tools).") }), value: () => [] };
  }
  const names = [...new Set([...(tools || []), ...(allowed || [])])];
  const boxes = names.map((name) => el("label.weekday", {}, [el("input", { type: "checkbox", value: name, checked: (allowed || []).includes(name) }), name]));
  const extra = el("input", { placeholder: t("Other tools, separated by commas") });
  const node = el("div.form-field", {}, [
    t("Tools allowed without asking (the automation runs while you are away: the others are denied)"),
    names.length ? el("div.weekdays", {}, boxes) : null, extra,
  ]);
  const value = () => [
    ...boxes.map((box) => box.querySelector("input")).filter((input) => input.checked).map((input) => input.value),
    ...extra.value.split(",").map((name) => name.trim()).filter(Boolean),
  ];
  return { node, value };
}

/**
 * Webhooks to call at the end (owner only: the endpoints of Settings > Integrations) and the inbound trigger switch.
 * Returns { node, value() } with value() = { webhooks, inbound_trigger }.
 */
function integrationsEditor(client, data, owner) {
  const chosen = new Set(data.webhooks || []);
  const boxes = [];
  const hooks = el("div.weekdays");
  if (owner) {
    // Inside then(): a client without request() (or an engine without webhooks) ends in the catch, never breaks the editor
    Promise.resolve().then(() => client.request("/api/webhooks")).then(({ enabled, endpoints }) => {
      if (!endpoints.length) {
        hooks.append(el("span.muted", { text: t("No webhook configured (Settings > Integrations > Webhooks).") }));
        return;
      }
      for (const endpoint of endpoints) {
        const box = el("input", { type: "checkbox", value: endpoint.id, checked: chosen.has(endpoint.id) });
        boxes.push(box);
        hooks.append(el("label.weekday", {}, [box, endpoint.name]));
      }
      if (!enabled) hooks.append(el("span.muted", { text: t("Webhooks are turned off: nothing is sent until integrations.webhooks.enabled is true.") }));
    }).catch(() => hooks.append(el("span.muted", { text: t("Webhooks not available") })));
  }
  const trigger = el("input", { type: "checkbox", checked: Boolean(data.inbound_trigger) });
  const node = el("div.form-grid", {}, [
    owner ? el("div.form-field", {}, [t("Signed webhooks to call when it ends (n8n, Home Assistant...)"), hooks]) : null,
    el("label.weekday", {}, [trigger, t("It can be started from the local network (POST /v1/triggers/<id> with an API key of scope \"trigger\")")]),
  ]);
  const value = () => ({
    webhooks: owner ? boxes.filter((box) => box.checked).map((box) => box.value) : [],
    inbound_trigger: trigger.checked,
  });
  return { node, value };
}

/**
 * Fills the dialog with the editor of an automation.
 * data: { name, skill_text, parameters, schedule_type, schedule, tools, allowed_tools, delivery, owner, source_conversation_id }
 * save(body) saves it; onOpenConversation(id) opens a chat (test run).
 */
function renderEditor(dialog, client, data, { save, onOpenConversation, intro }) {
  const { close, body, footer } = dialog;
  const owner = isOwner(data.owner);
  clear(body);
  clear(footer);
  const name = el("input", { value: data.name || "", placeholder: t("Name of the automation") });
  const skill = el("textarea.automation-skill", { value: data.skill_text || "", spellcheck: false });
  const parameters = parametersEditor(data.parameters);
  const schedule = scheduleEditor(data.schedule_type, data.schedule || {}, owner);
  const tools = toolsEditor(data.tools, data.allowed_tools, owner);
  const integrations = integrationsEditor(client, data, owner);
  const delivery = el("select", {}, DELIVERY_CHOICES
    .filter(([value]) => owner || value !== "email")
    .map(([value, label]) => el("option", { value, text: t(label) })));
  delivery.value = data.delivery || "push";
  const status = el("div.automation-status", { hidden: true });
  body.append(
    intro ? el("p.muted", { text: intro }) : null,
    el("div.form-grid", {}, [
      el("label.form-field", {}, [t("Name"), name]),
      el("label.form-field", {}, [t("Skill: the procedure CarlEgid follows at every run"), skill]),
      parameters.node, schedule.node, tools.node,
      el("label.form-field", {}, [t("Delivery of the result"), delivery]),
      integrations.node,
    ]),
    status,
  );
  const collect = () => ({
    name: name.value.trim(), skill_text: skill.value.trim(), parameters: parameters.value(), ...schedule.value(),
    allowed_tools: tools.value(), delivery: delivery.value, source_conversation_id: data.source_conversation_id || null,
    ...integrations.value(),
  });
  const testButton = el("button.button", {
    onclick: async () => {
      testButton.disabled = true;
      try {
        const { conversation_id: conversationId } = await client.testAutomation(collect());
        status.hidden = false;
        clear(status).append(
          el("span", { text: t("Test running: the result will arrive in the notifications.") }),
          onOpenConversation ? el("button.button.small", { text: t("Open the chat"), onclick: () => { close(); onOpenConversation(conversationId); } }) : null,
        );
      } catch (error) {
        showToast(error.message, { error: true });
      } finally {
        testButton.disabled = false;
      }
    },
  }, [icon(ICONS.play), t("Run once now")]);
  const saveButton = el("button.button.primary", {
    text: t("Save"),
    onclick: async () => {
      saveButton.disabled = true;
      try {
        await save(collect());
        close();
      } catch (error) {
        showToast(error.message, { error: true });
      } finally {
        saveButton.disabled = false;
      }
    },
  });
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), testButton, saveButton);
}

/** From a conversation: asks the engine for a proposal, then shows it in the editor. */
export async function openAutomationProposal(client, conversationId, { onOpenConversation, onSaved } = {}) {
  if (!conversationId) {
    showToast(t("Open a conversation first"), { error: true });
    return;
  }
  const dialog = openDialog({ title: t("Turn into automation"), wide: true });
  dialog.body.append(el("p.muted", {}, [el("span.spinner"), " ", t("CarlEgid is reading the conversation to propose an automation...")]));
  let proposal;
  try {
    proposal = await client.automationProposal(conversationId);
  } catch (error) {
    dialog.close();
    showToast(error.message, { error: true });
    return;
  }
  if (!dialog.dialog.isConnected) return;               // closed while waiting
  renderEditor(dialog, client, proposal, {
    intro: t("Check and adjust the proposal: the skill is saved in your skills and the schedule in the Activity panel."),
    onOpenConversation,
    save: async (body) => {
      const task = await client.createAutomation(body);
      showToast(t("Automation \"{name}\" saved", { name: task.title }));
      onSaved?.(task);
    },
  });
}

/** Edits a saved automation (from the Activity panel). */
export async function openAutomationEditor(client, taskId, { onOpenConversation, onSaved } = {}) {
  let details;
  try {
    details = await client.automation(taskId);
  } catch (error) {
    showToast(error.message, { error: true });
    return;
  }
  const { task, skill, owner } = details;
  const dialog = openDialog({ title: t("Edit automation"), wide: true });
  renderEditor(dialog, client, {
    name: task.title, skill_text: skill ? skill.code : "", parameters: task.parameters, schedule_type: task.schedule_type,
    schedule: task.schedule, tools: task.allowed_tools, allowed_tools: task.allowed_tools, delivery: task.delivery, owner,
    source_conversation_id: task.source_conversation_id, webhooks: task.webhooks, inbound_trigger: task.inbound_trigger,
  }, {
    intro: skill ? t("Skill: {name}", { name: skill.name }) : t("The linked skill was deleted: the automation runs with its prompt only."),
    onOpenConversation,
    save: async (body) => {
      const saved = await client.updateAutomation(taskId, body);
      showToast(t("Automation \"{name}\" saved", { name: saved.title }));
      onSaved?.(saved);
    },
  });
  // FEAT-7: who changed it and when, a version restored (automation_history.js, loaded on the click)
  dialog.footer.prepend(el("button.button", { text: t("History"), title: t("Every change of this automation, with who made it"),
    onclick: async () => (await import("./automation_history.js")).openAutomationHistory(client, taskId, task.title, (restored) => {
      dialog.close();
      onSaved?.(restored);
    }) }));
}

/** Deletion: asks whether the linked skill goes too. Resolves to true when something was deleted. */
export function deleteAutomationDialog(client, task) {
  return new Promise((resolve) => {
    let done = false;
    const { close, body, footer } = openDialog({ title: t("Delete the automation?"), onClose: () => { if (!done) resolve(false); } });
    body.append(el("p", { text: t("\"{title}\" will no longer run. Do you also want to delete its skill? (Keeping it, CarlEgid can still reuse the procedure in the chats.)", { title: task.title }) }));
    const remove = async (deleteSkill) => {
      try {
        await client.deleteAutomation(task.id, deleteSkill);
        done = true;
        close();
        resolve(true);
      } catch (error) {
        showToast(error.message, { error: true });
      }
    };
    footer.append(
      el("button.button", { text: t("Cancel"), onclick: () => close() }),
      el("button.button", { text: t("Delete, keep the skill"), onclick: () => remove(false) }),
      el("button.button.danger", { text: t("Delete with the skill"), onclick: () => remove(true) }),
    );
  });
}
