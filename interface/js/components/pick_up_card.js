/**
 * "Picking up where you left off": the section the morning briefing adds to its answer (engine/assistant/personal/pick_up.py).
 *
 * Up to five cards (interrupted work, open to-dos, recent chats) with Open and thumbs up / down. A vote is saved as a
 * preference for the card's topics: topics voted down leave the next briefings, topics voted up rank higher.
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { showToast } from "./toast.js";

const KIND_LABELS = {           // mark(): collected for the catalogs, translated with t() where shown
  interrupted: mark("Interrupted work"),
  todo: mark("To do for you"),
  chat: mark("Recent chat"),
};

export function renderPickUpCard(file, client) {
  const cards = file.cards || [];
  const container = el("div.scratch-card.pick-up-card", {}, [el("strong", { text: t("Picking up where you left off") })]);
  const voteButtons = new Map();

  const paint = (cardId, vote) => {
    const [up, down] = voteButtons.get(cardId) || [];
    up?.classList.toggle("active", vote === "up");
    down?.classList.toggle("active", vote === "down");
    if (up) up.dataset.vote = vote || "";
  };

  const send = async (cardId, wanted) => {
    const current = voteButtons.get(cardId)?.[0]?.dataset.vote || "";
    const vote = current === wanted ? null : wanted;          // a second click takes the vote back
    try {
      await client.request(`/api/briefing/pick-up/${encodeURIComponent(cardId)}/feedback`, { method: "POST", body: { vote } });
      paint(cardId, vote);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };

  for (const card of cards) {
    const up = el("button.icon-button.small", { title: t("More like this"), "aria-label": t("More like this"),
      onclick: () => send(card.id, "up") }, [icon(ICONS.thumbUp)]);
    const down = el("button.icon-button.small", { title: t("Less like this"), "aria-label": t("Less like this"),
      onclick: () => send(card.id, "down") }, [icon(ICONS.thumbDown)]);
    voteButtons.set(card.id, [up, down]);
    const open = card.conversation_id
      ? el("button.choice-chip", { text: card.kind === "interrupted" ? t("Continue") : t("Open"),
        onclick: () => { window.location.hash = `#/c/${card.conversation_id}`; } })
      : null;
    container.append(el("div.pick-up-item", {}, [
      el("div.pick-up-text", {}, [
        el("span.muted", { text: t(KIND_LABELS[card.kind] || card.kind) }),
        el("div", { text: card.title || "" }),
        card.text ? el("div.muted", { text: card.text }) : null,
      ]),
      el("div.pick-up-buttons", {}, [open, up, down]),
    ]));
  }
  // The votes already given (another tab, an earlier view of this briefing)
  client.request("/api/briefing/pick-up")
    .then((state) => { for (const [cardId, vote] of Object.entries(state.votes || {})) paint(cardId, vote); })
    .catch(() => {});
  return container;
}
