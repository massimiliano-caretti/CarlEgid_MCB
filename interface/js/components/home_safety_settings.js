/**
 * Settings > Home safety (owner only): the state of home safety (engine/assistant/home_safety), arming, the test of
 * the alert path and the last decisions, labels only (engine/api/routes/devices/home_safety.py). Not a medical or
 * certified safety device; it never calls emergency numbers, and no alert leaves the computer until the owner
 * chooses the contacts. Switched on in config/settings.yaml (home_safety.*).
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { formatTime } from "../utils/dates.js";
import { clear, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/home-safety";
const DECISIONS = {
  suspicion: mark("suspicion"), alarm: mark("alarm"), repeat: mark("repeat"), dismissed: mark("dismissed"),
  armed: mark("armed"), disarmed: mark("disarmed"), test_alert: mark("test alert"),
  second_look: mark("second look"), look_failed: mark("look failed"),
};
const SENSES = { sound: mark("Incident sounds"), pose: mark("Falls (skeleton)"), long_lie: mark("Long lie"),
  voice_check: mark("Voice check after a fall"), distress_phrase: mark("Distress phrase"),
  distress_gesture: mark("Distress gesture"), intrusion: mark("Intrusion"),
  interaction: mark("Aggression (two skeletons)"), vision_check: mark("Second look (vision model)") };

const when = (at) => (at ? formatTime(new Date(Number(at) * 1000)) : "");

function senseLine(sense) {
  const name = t(SENSES[sense.name] || sense.name);
  if (!sense.built) return t("{name}: not built yet ({item})", { name, item: sense.item });
  if (!sense.on) return t("{name}: off ({setting})", { name, setting: sense.setting });
  if (sense.ready) return t("{name}: ready", { name });
  return t("{name}: on, still needs {needs}", { name, needs: sense.needs.join(", ") });
}

function eventLine(row) {
  const signal = row.signal || {};
  const parts = [when(row.at), t(DECISIONS[row.decision] || row.decision || "?")];
  if (signal.kind) parts.push(`${signal.kind} · ${signal.score}${signal.media ? ` · ${t("media playing")}` : ""}`);
  if (row.alert) parts.push(t("alert: {status}", { status: row.alert }));
  if (row.silent) parts.push(t("silent"));
  return parts.join(" · ");
}

export async function renderHomeSafetySettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Home safety") }),
    el("p.muted", { text: t("Home safety reads what CarlEgid hears at home (a thud, glass breaking, a scream) as safety signals, offline, keeping only labels: never a sound or an image, never who it is. It is an aid, not a medical device nor a certified safety or alarm system: it never calls emergency numbers by itself, and no alert leaves this computer until you choose the contacts.") }),
    section);

  const action = (label, handler) => el("button.button.small", {
    text: label,
    onclick: async () => { try { await handler(); } catch (error) { showToast(error.message, { error: true }); } },
  });

  const refresh = async () => {
    clear(section);
    let state;
    try { state = await client.request(BASE); } catch (error) { section.append(el("p.error-box", { text: error.message })); return; }
    if (!state.enabled) {
      section.append(el("p.muted", { text: t("Home safety is off (home_safety.enabled in config/settings.yaml).") }));
      return;
    }
    section.append(
      el("p", {}, [el("strong", { text: state.armed ? t("Armed") : t("Disarmed") }),
        state.away ? ` · ${t("the home empty")}` : "",
        state.changed_at ? ` · ${t("since {when}", { when: when(state.changed_at) })}` : ""]),
      el("div.form-row", {}, [
        action(state.armed ? t("Disarm") : t("Arm"), async () => {
          await client.request(`${BASE}/armed`, { method: "PUT", body: { armed: !state.armed } });
          refresh();
        }),
        state.armed ? "" : action(t("Arm, the home empty"), async () => {
          await client.request(`${BASE}/armed`, { method: "PUT", body: { armed: true, away: true } });
          refresh();
        }),
        action(t("Test the alert"), async () => {
          const result = await client.request(`${BASE}/test-alert`, { method: "POST" });
          showToast(tEngine(result.message, result.message_key, result.message_params));
          refresh();
        }),
      ]),
      el("h4", { text: t("Senses") }),
      el("ul", { style: "margin:4px 0 8px 18px;padding:0" }, state.senses.map((sense) => el("li", { text: senseLine(sense) }))),
      el("h4", { text: t("Alert paths") }),
      el("ul", { style: "margin:4px 0 8px 18px;padding:0" }, state.alert_paths.map((path) => el("li", {
        text: t("{name}: {switch} · not configured: waiting for your choice of contacts", {
          name: path.name, switch: path.on ? t("on") : t("off") }) }))),
      el("h4", { text: t("Last decisions") }),
      state.last.length
        ? el("ul", { style: "margin:4px 0 8px 18px;padding:0" }, state.last.map((row) => el("li", { text: eventLine(row) })))
        : el("p.muted", { text: t("Nothing logged yet.") }),
    );
  };
  await refresh();
}
