/**
 * "Stop everything of mine" (SR26-19, engine/agents/runs/stop_everything.py) at the top of the Activity panel's Running
 * and Scheduled tabs: ONE button with one short confirmation, then the hold shown until Resume.
 *
 *   not held   [Stop everything of mine] and what it does in one line
 *   held       a banner "Your automatic runs are on hold since ..." with [Resume]
 *
 * GET /api/runs/hold, POST /api/runs/stop-everything {confirm: true}, POST /api/runs/resume. The chat's own Stop and
 * the composer are untouched: this acts on the person's background and scheduled runs only.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { askConfirm } from "./dialog.js";
import { showToast } from "./toast.js";

/** The toast after a stop: how many runs ended, what is still ending or left running, and the hold. */
export function stoppedText(result) {
  const stopped = result.stopped || {};
  const count = ["scheduled", "background", "woken", "detached", "projects"].reduce((sum, kind) => sum + (stopped[kind] || 0), 0);
  const parts = [count === 0 ? t("Nothing of yours was running. Your automatic runs are on hold until you press Resume.")
    : count === 1 ? t("Stopped 1 run. Your automatic runs are on hold until you press Resume.")
      : t("Stopped {count} runs. Your automatic runs are on hold until you press Resume.", { count })];
  if (result.still_stopping) parts.push(t("{count} still stopping.", { count: result.still_stopping }));
  if (result.left?.length) parts.push(t("Left running: {jobs}", { jobs: result.left.map((job) => job.title).join(", ") }));
  return parts.join(" ");
}

/**
 * Draws the control into `section` (redrawn after every press).
 * @param {HTMLElement} section @param {EngineClient} client
 * @param {{onChange?: () => void}} [options] called after a stop or a resume (the panel refreshes its list)
 */
export async function renderRunsHold(section, client, { onChange } = {}) {
  let hold;
  try {
    hold = await client.request("/api/runs/hold");
  } catch (_) {
    section.replaceChildren();                       // an older engine: no control
    return;
  }
  const redraw = () => { renderRunsHold(section, client, { onChange }); onChange?.(); };
  section.className = hold.held ? "runs-hold held" : "runs-hold";
  if (hold.held) {
    section.replaceChildren(
      el("span.runs-hold-text", { role: "status", text: t("Your automatic runs are on hold since {time}: scheduled tasks, background wakes and resumptions wait until you resume them.", { time: hold.since ? formatTime(hold.since) : "-" }) }),
      el("button.button.small", { text: t("Resume"), onclick: async () => {
        try {
          await client.request("/api/runs/resume", { method: "POST" });
          showToast(t("Automatic runs resumed"));
        } catch (error) { showToast(error.message, { error: true }); }
        redraw();
      } }),
    );
    return;
  }
  section.replaceChildren(
    el("button.button.small.danger", { text: t("Stop everything of mine"), onclick: async () => {
      const confirmed = await askConfirm(
        t("Your background runs, your running scheduled tasks and their programs stop now, the permissions given to them for this turn end, and your automatic runs stay on hold until you press Resume. Your open chat goes on. What they already did is not undone."),
        { title: t("Stop everything of mine"), label: t("Stop everything"), danger: true });
      if (!confirmed) return;
      try {
        const result = await client.request("/api/runs/stop-everything", { method: "POST", body: { confirm: true } });
        showToast(stoppedText(result));
      } catch (error) { showToast(error.message, { error: true }); }
      redraw();
    } }),
    el("span.muted", { text: t("Stops your background and scheduled runs and holds them until you resume.") }),
  );
}
