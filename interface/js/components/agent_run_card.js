/**
 * The card of a sub-agent run in the chat (engine/agents/delegation/inbox.py): which agent, whether it still works and,
 * while it works, a one-line field to write to it (POST /api/chat/{id}/runs/{run}/message). The agent reads the message
 * at its next step, never in the middle of a tool call. A run that has ended takes nothing any more: the card says so
 * and offers to send the message as the chat's next message (the answer to the question it asked, or the follow-up
 * that continues it), with one click through onChoice, as a choice chip does. The chat bar is never touched.
 *
 * A background run's card comes with delegate_task's result (stored with the chat); a run of the turn being watched
 * gets a live card when it starts. The state is read from the engine (GET .../runs/{run}), again every REFRESH_MS
 * while the run works and the card is on screen.
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";

const REFRESH_MS = 4000;
const MESSAGE_CHARS = 4000;
const STATES = {
  running: mark("still working"), waiting: mark("its question waits for your answer"), finished: mark("finished"),
  unknown: mark("no longer available"),
};

/**
 * @param {HTMLElement} box the card (div.agent-run-card)
 * @param {{conversation_id?: string, run?: string, agent?: string, label?: string}} file the card's data
 * @param {EngineClient} client
 * @param {(text: string) => void} [onChoice] sends a text as the chat's next message
 */
export function fillCard(box, file, client, onChoice) {
  const base = `/api/chat/${encodeURIComponent(file.conversation_id || "")}/runs/${encodeURIComponent(file.run || "")}`;
  const card = { state: "", notice: "", pending: "", sending: false, draft: "" };

  const sendInChat = () => {
    if (appState.get?.("busy")) { card.notice = t("Wait for CarlEgid to finish answering"); render(); return; }
    onChoice?.(card.pending);
    card.pending = "";
    card.notice = "";
    render();
  };

  const send = async (text) => {
    const message = String(text || "").trim().slice(0, MESSAGE_CHARS);
    if (!message || card.sending) return;
    card.sending = true;
    card.draft = message;
    render();
    try {
      const answer = await client.request(`${base}/message`, { method: "POST", body: { text: message } });
      card.draft = "";
      if (answer?.status === "queued") {
        card.notice = t("Sent: the agent reads it at its next step.");
      } else {
        card.state = answer?.status || card.state;
        card.pending = answer?.text || message;
        card.notice = answer?.status === "waiting"
          ? t("The agent waits for your answer: send your message in the chat as the answer.")
          : t("The agent has already finished: send your message in the chat to continue it.");
      }
    } catch (error) {
      card.notice = String(/** @type {any} */ (error)?.message || error);
    } finally {
      card.sending = false;
      render();
    }
  };

  const field = () => {
    const input = el("input.agent-run-input", {
      type: "text", value: card.draft, maxlength: String(MESSAGE_CHARS), placeholder: t("Write to the agent…"),
      "aria-label": t("Write to the agent"), oninput: (/** @type {any} */ event) => { card.draft = event.target.value; },
      onkeydown: (/** @type {KeyboardEvent} */ event) => {
        if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); send(input.value); }
      },
    });
    const button = el("button.button.small", { type: "button", text: t("Send"), disabled: card.sending,
      onclick: () => send(input.value) });
    return el("div.agent-run-field", {}, [input, button]);
  };

  const render = () => {
    const state = card.state;
    box.replaceChildren(...[                                     // null parts left out (the DOM would print "null")
      el("div.agent-run-head", {}, [
        el("strong", { text: t("Agent {agent}", { agent: file.label || file.agent || "" }) }),
        el(`span.agent-run-state${state ? `.${state}` : ""}`, { text: state ? t(STATES[state] || state) : t("Loading...") }),
      ]),
      state === "running" ? field() : null,
      card.pending ? el("div.choice-chips", {}, [
        el("button.choice-chip", { type: "button", text: t("Send it in the chat"), onclick: sendInChat })]) : null,
      card.notice ? el("p.muted.agent-run-note", { text: card.notice }) : null,
    ].filter(Boolean));
  };

  const refresh = async () => {
    try {
      const run = await client.request(base);
      if (!card.pending) card.state = run?.state || "unknown";
    } catch (_) {
      card.state = card.state || "unknown";
    }
    const typing = box.contains(document.activeElement);       // never redrawn under the person's fingers
    if (!typing) render();
    if (card.state === "running") setTimeout(() => { if (box.isConnected) refresh(); }, REFRESH_MS);
  };

  render();
  refresh();
}
