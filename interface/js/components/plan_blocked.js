/**
 * "Plan first is on": a change refused by the chat's plan mode (tool_result blocked "plan_mode", engine/agents/loop/
 * tools.py). One card in the answer offers to turn the mode off and go on (Accept edits for the owner, or Ask) or to
 * stay in it; the mode never changes without the click.
 *
 * Live 2026-11-17 (chat 00000000, VS Code): the switch was left on, the owner asked to make the app work, every change
 * was refused and nothing on screen said why or how to get out (the VS Code panel has the same card).
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { isOwner, modeOf, setMode } from "./permission_mode.js";

export const GO_ON_TEXT = mark("Plan first is off now: you can make the changes. Go on with my request from where you stopped.");

/** The card under the live answer (once per turn); `host` is the chat controller (stop, waitUntilIdle, send). */
export function offerPlanExit(host, turn) {
  if (modeOf() !== "plan" || !turn?.body || turn.body.querySelector(".plan-blocked-card")) return null;
  const goOn = async (mode) => {
    card.remove();
    setMode(mode);
    if (appState.get("busy")) {
      await host.stop();
      await host.waitUntilIdle();
    }
    return host.send({ text: t(GO_ON_TEXT) });
  };
  const button = (text, run, primary = false) => el(`button.btn${primary ? ".primary" : ""}`, { type: "button", text, onclick: run });
  const card = el("div.plan-blocked-card", { role: "status" }, [
    el("strong", { text: t("Plan first is on") }),
    el("p", { text: t("CarlEgid wants to change something, but with Plan first it can only read and propose a plan.") }),
    el("div.plan-blocked-actions", {}, [
      ...(isOwner() ? [button(t("Turn off and go on (accept edits)"), () => goOn("accept_edits"), true)] : []),
      button(t("Turn off and go on (ask first)"), () => goOn("ask"), !isOwner()),
      button(t("Stay in Plan first"), () => card.remove()),
    ]),
  ]);
  turn.body.append(card);
  return card;
}
