/**
 * "Try N approaches" in the composer (engine/agents/specialists/arena_turn.py).
 *
 * A small selector next to the attach button: with 2, 3 or 4 chosen, the next message runs as an Arena: CarlEgid
 * makes that many complete attempts, each in an isolated copy of the open code project, and answers with the Arena
 * card (time, tests and diff of every attempt, the winner marked). Nothing is applied until the user picks an attempt
 * on the card (permission dialog and restore point). The choice is for one message: it goes back to "One approach"
 * after sending. Shown only to the owner (network users have no computer access).
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";

export const ARENA_CHOICES = [
  [0, mark("One approach")],
  [2, mark("Try 2 approaches")],
  [3, mark("Try 3 approaches")],
  [4, mark("Try 4 approaches")],
];

export class ArenaControl {
  constructor() {
    this.select = el("select.arena-select", {
      title: t("Try N approaches: complete attempts in isolated copies of the code project, compared on a card; nothing is applied until you choose"),
      "aria-label": t("Try N approaches"),
    }, ARENA_CHOICES.map(([value, label]) => el("option", { value: String(value), text: t(label) })));
    this.select.addEventListener("change", () => this.select.classList.toggle("on", this.value() > 0));
    this.element = this.select;
    this.updateVisibility();
    appState.on("config", () => this.updateVisibility());
  }

  updateVisibility() {
    const config = appState.get("config") || {};
    this.select.hidden = config.access?.owner === false;
    if (this.select.hidden) this.reset();
  }

  value() {
    const number = Number(this.select.value) || 0;
    return this.select.hidden ? 0 : number;
  }

  /** The attempts for the message being sent (0 = a normal turn); the selector goes back to one approach. */
  take() {
    const attempts = this.value();
    this.reset();
    return attempts;
  }

  reset() {
    this.select.value = "0";
    this.select.classList.remove("on");
  }
}
