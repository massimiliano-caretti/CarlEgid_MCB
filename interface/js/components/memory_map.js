// @ts-check
/**
 * Memory panel > Map (P33; engine/api/routes/knowledge/memory_map.py): the people, places, events and concepts of
 * your memories, found by fixed rules in the memories themselves (no model), linked to one another when memories
 * name them together. A node leads to its memories; a memory to its original records: the chat it was learned in and
 * your message there, its versions (who changed it), its corrections, the other memories of the same chat. Filters
 * by kind and by memory type, a search. Read only: nothing here changes a memory (History restores, as in the panel).
 * Loaded lazily by memory_panel.js.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { openDialog } from "./dialog.js";
import { openMemoryHistory, versionLabel } from "./memory_history.js";
import { drawMap } from "./memory_map_layout.js";

const KINDS = { person: mark("People"), place: mark("Places"), event: mark("Events"), concept: mark("Concepts") };
const KIND_ONE = { person: mark("Person"), place: mark("Place"), event: mark("Event"), concept: mark("Concept") };
const TYPES = { user: mark("User"), feedback: mark("Feedback"), project: mark("Project"), reference: mark("Reference") };
const ROLES = {
  sister: mark("sister"), brother: mark("brother"), mother: mark("mother"), father: mark("father"), boss: mark("boss"),
  friend: mark("friend"), colleague: mark("colleague"), son: mark("son"), daughter: mark("daughter"),
  husband: mark("husband"), wife: mark("wife"), partner: mark("partner"), neighbour: mark("neighbour"),
  grandfather: mark("grandfather"), grandmother: mark("grandmother"), uncle: mark("uncle"), aunt: mark("aunt"),
};
const EVENTS = {
  trip: mark("trip"), flight: mark("flight"), wedding: mark("wedding"), birthday: mark("birthday"),
  meeting: mark("meeting"), appointment: mark("appointment"), exam: mark("exam"), concert: mark("concert"),
  party: mark("party"), holiday: mark("holiday"), interview: mark("interview"), deadline: mark("deadline"),
  conference: mark("conference"), departure: mark("departure"), return: mark("return"), move: mark("move"),
  visit: mark("visit"), surgery: mark("surgery"),
};
const CORRECTIONS = {
  correction: mark("Changed by a rule learned from your correction"), proposal: mark("Changed by a proposal you saved"),
  rating: mark("Changed by the comment of a negative rating"), learned: mark("A rule learned from a correction"),
  name: mark("It corrects the spelling of a name"), name_corrected: mark("A name in it is shown with its corrected spelling"),
};
const SEARCH_DELAY_MS = 250;
const MESSAGE_WAIT_MS = 4000;

const translated = (table, key) => (table[key] ? t(table[key]) : key);

/** @param {string} iso */
function dayLabel(iso) {
  const day = new Date(`${iso}T12:00:00`);
  return Number.isNaN(day.getTime()) ? iso : day.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

/** The name of a node as shown: a date with its event word, a role translated, a name as written. */
function labelOf(node) {
  if (node.kind === "event" && node.id.startsWith("event:day:")) {
    return node.word ? `${translated(EVENTS, node.word)} · ${dayLabel(node.label)}` : dayLabel(node.label);
  }
  if (node.kind === "event") return translated(EVENTS, node.word || node.label);
  if (node.id.startsWith("person:role:")) return t("your {role}", { role: translated(ROLES, node.role) });
  return node.label;
}

function describe(node) {
  const role = node.role && !node.id.startsWith("person:role:") ? ` (${translated(ROLES, node.role)})` : "";
  return `${translated(KIND_ONE, node.kind)}: ${labelOf(node)}${role} · ${t("{count} memories", { count: node.count })}`;
}

/** Opens a chat at the message a memory came from (the chat opens from its #/c/<id> link; the message flashes). */
function openChatAt(conversationId, messageId, closeAll) {
  closeAll();
  location.hash = `#/c/${conversationId}`;
  if (!messageId) return;
  const started = Date.now();
  const look = () => {
    const target = document.querySelector(`[data-message-id="${CSS.escape(messageId)}"]`);
    if (target) {
      target.scrollIntoView({ block: "center" });
      target.classList.add("archive-flash");
      setTimeout(() => target.classList.remove("archive-flash"), 2600);
    } else if (Date.now() - started < MESSAGE_WAIT_MS) {
      setTimeout(look, 150);
    }
  };
  setTimeout(look, 150);
}

function memoryButton(memory, onOpen) {
  return el("button.memory-map-memory", { type: "button", onclick: () => onOpen(memory.id) }, [
    el(`span.memory-type.${memory.type}`, { text: translated(TYPES, memory.type) }),
    el("span.memory-item-name", { text: memory.name }),
    el("span.memory-map-description", { text: memory.description }),
  ]);
}

/**
 * The records of one memory in `side`: what it says, where it comes from, its versions and corrections.
 * @param {any} client
 */
async function showRecords(client, memoryId, side, actions) {
  clear(side);
  side.append(el("p.muted", { text: t("Loading…") }));
  /** @type {import("../types/api").MemoryRecords} */
  let records;
  try {
    records = await client.request(`/api/memory/${encodeURIComponent(memoryId)}/records`);
  } catch (error) {
    side.replaceChildren(el("p.error-text", { text: error.message }));
    return;
  }
  const memory = records.memory;
  const section = (title, children) => (children.length ? [el("h5", { text: title }), ...children] : []);
  const origin = [];
  if (records.conversation?.exists) {
    origin.push(el("div.memory-map-record", {}, [
      el("span", { text: t("Learned in the chat \"{title}\"", { title: records.conversation.title || "" }) }),
      el("button.button.small", { text: t("Open the chat"), onclick: () => openChatAt(records.conversation.id, records.message?.id, actions.closeAll) }),
    ]));
    if (records.message) {
      origin.push(el("div.memory-map-message", {}, [
        el("div.memory-item-meta", { text: t("Your last message before it was saved · {when}", { when: formatTime(records.message.created_at) }) }),
        el("div", { text: records.message.excerpt + (records.message.cut ? "…" : "") }),
      ]));
    }
  } else if (records.conversation) {
    origin.push(el("p.muted", { text: t("The chat it was learned in no longer exists.") }));
  } else {
    origin.push(el("p.muted", { text: t("Not learned in a chat: written by you or by a tool.") }));
  }
  const versions = records.versions.map((version) => el("div.memory-item-meta", { text: versionLabel(/** @type {any} */ ({ ...version, memory_id: memory.id })) }));
  const corrections = records.corrections.map((item) => el("div.memory-item-meta", {
    text: [translated(CORRECTIONS, item.kind), item.detail, item.at ? formatTime(item.at) : ""].filter(Boolean).join(" · ") }));
  const nodes = records.nodes.map((node) => el("button.button.small.memory-map-chip", {
    text: labelOf(node), onclick: () => actions.focusNode(node.id) }));
  side.replaceChildren(
    el("div.memory-item-header", {}, [
      el(`span.memory-type.${memory.type}`, { text: translated(TYPES, memory.type) }),
      el("span.memory-item-name", { text: memory.name }),
    ]),
    el("div.memory-item-description", { text: memory.description }),
    el("div.memory-item-content", { text: memory.content }),
    ...section(t("Where it comes from"), origin),
    ...section(t("In the map"), nodes.length ? [el("div.memory-map-chips", {}, nodes)] : []),
    ...section(t("Versions"), versions.length ? [...versions, el("button.button.small", {
      text: t("History"), onclick: () => openMemoryHistory(client, { id: memory.id, name: memory.name }, actions.reload) })] : []),
    ...section(t("Corrections"), corrections),
    ...section(t("From the same chat"), records.same_conversation.map((item) => memoryButton(item, actions.openMemory))),
    ...section(t("Linked memories"), records.links.map((item) => memoryButton(item, actions.openMemory))),
  );
}

/** A node in `side`: what it is and its memories (the newest first). */
function showNode(node, map, side, openMemory) {
  const memories = new Map(map.memories.map((memory) => [memory.id, memory]));
  const listed = node.memory_ids.map((id) => memories.get(id)).filter(Boolean);
  side.replaceChildren(
    el("h4", { text: labelOf(node) }),
    el("p.muted", { text: describe(node) }),
    node.count > listed.length ? el("p.muted", { text: t("The newest {shown} of {count} memories.", { shown: listed.length, count: node.count }) }) : null,
    ...listed.map((memory) => memoryButton(memory, openMemory)),
  );
}

/**
 * The map dialog. `closePanel` closes the memory panel too (opening a chat leaves both).
 * @param {any} client
 * @param {{ closePanel?: () => void, onChange?: () => void }} [options]
 */
export function openMemoryMap(client, options = {}) {
  const { body, close } = openDialog(/** @type {any} */ ({ title: t("Map of the memories"), wide: true, onClose: () => drawing?.stop() }));
  body.classList.add("memory-map-dialog");
  const search = el("input", { type: "search", placeholder: t("Search people, places, memories…"), "aria-label": t("Search") });
  const type = el("select", { "aria-label": t("Type") }, [el("option", { value: "", text: t("All memories") }),
    ...Object.entries(TYPES).map(([value, label]) => el("option", { value, text: t(label) }))]);
  const kinds = Object.entries(KINDS).map(([value, label]) => {
    const box = el("input", { type: "checkbox", checked: true, value });
    return { box, label: el(`label.memory-map-kind.${value}`, {}, [box, el("span.memory-map-dot"), t(label)]) };
  });
  const status = el("div.memory-item-meta");
  const canvas = el("div.memory-map-host");
  const side = el("div.memory-map-side", {}, [el("p.muted", { text: t("Choose a node to see its memories, then a memory to see where it comes from.") })]);
  body.append(
    el("p.muted", { text: t("People, places, events and concepts named in your memories, found by fixed rules (no model). Lines join what memories name together.") }),
    el("div.memory-map-toolbar", {}, [search, type, ...kinds.map((item) => item.label)]),
    status, el("div.memory-map-layout", {}, [canvas, side]));
  /** @type {ReturnType<typeof drawMap> | null} */
  let drawing = null;
  /** @type {import("../types/api").MemoryMap | null} */
  let current = null;
  let loading = 0;
  const actions = {
    closeAll: () => { close(); options.closePanel?.(); },
    openMemory: (id) => showRecords(client, id, side, actions),
    focusNode: (id) => {
      const node = current?.nodes.find((item) => item.id === id);
      if (!node) return;
      drawing?.select(id);
      showNode(node, current, side, actions.openMemory);
    },
    reload: () => { options.onChange?.(); load(); },
  };
  async function load() {
    const ticket = ++loading;
    const params = new URLSearchParams();
    if (search.value.trim()) params.set("q", search.value.trim());
    if (type.value) params.set("types", type.value);
    const chosen = kinds.filter((item) => item.box.checked).map((item) => item.box.value);
    if (!chosen.length) { drawing?.stop(); canvas.replaceChildren(el("p.muted", { text: t("Choose at least one kind.") })); return; }
    if (chosen.length < kinds.length) params.set("kinds", chosen.join(","));
    status.textContent = t("Loading…");
    try {
      /** @type {import("../types/api").MemoryMap} */
      const map = await client.request(`/api/memory/map${params.size ? `?${params}` : ""}`);
      if (ticket !== loading) return;
      current = map;
      drawing?.stop();
      const parts = [t("{memories} memories · {nodes} of {total} nodes", { memories: map.totals.memories, nodes: map.nodes.length, total: map.totals.nodes })];
      if (map.totals.unlinked) parts.push(t("{count} memories name nothing on the map", { count: map.totals.unlinked }));
      if (map.truncated) parts.push(t("only the most connected are shown"));
      if (map.memories_truncated) parts.push(t("only the newest {count} memories are read", { count: map.limits.memories }));
      status.textContent = parts.join(" · ");
      if (!map.nodes.length) {
        drawing = null;
        canvas.replaceChildren(el("p.muted", { text: t("Nothing on the map for this choice.") }));
        return;
      }
      drawing = drawMap(canvas, map, (node) => actions.focusNode(node.id), labelOf, describe);
    } catch (error) {
      if (ticket === loading) status.textContent = error.message;
    }
  }
  let timer = 0;
  search.addEventListener("input", () => { clearTimeout(timer); timer = window.setTimeout(load, SEARCH_DELAY_MS); });
  type.addEventListener("change", load);
  kinds.forEach((item) => item.box.addEventListener("change", load));
  load();
}
