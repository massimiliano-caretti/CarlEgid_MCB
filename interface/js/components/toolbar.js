/**
 * Switches at the top right (since 8e grouped in the "Modes" menu, components/modes_menu.js; Settings > Interface >
 * Classic controls puts them back on the bar):
 *   behaviour profile, output style (only when not the default), answer effort, voice personality and companion, the
 *   permission mode (permission_mode.js: Ask, Accept edits, Plan first, Approve everything), Computer access, Reading
 *   the answers aloud.
 * The computer access switches are shown only to the owner.
 */

import { featureOn } from "../state/features.js";
import { mark, t } from "../i18n/index.js";
import { DEFAULT_PREFERENCES, appState } from "../state/app_state.js";
import { EFFORT_LEVELS } from "../state/effort_levels.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { personaControls } from "./companion_panel.js";
import { PERMISSION_MODES, modeOf, modeSelect, setMode } from "./permission_mode.js";
import { choiceRow, closeModesPanel, compactControls, modesControls, switchRow } from "./modes_menu.js";

// The answer effort levels (EFFORT_LEVELS) are in state/effort_levels.js: shared with the "/effort" command

// Labels and titles are translated with t() where they are shown; the wake word is a name and stays as it is
const TOGGLES = [
  {
    key: "hintsMode", label: mark("Explain choices"), iconName: "hint", codingOnly: true,
    title: mark("Explain my choices: CarlEgid adds now and then a short hint explaining a programming choice, based on the code it examined"),
  },
  {
    key: "documentsOnly", label: mark("Documents only"), iconName: "file", feature: "knowledge",
    title: mark("Documents only: the answers come from your documents with [n] citations; what they do not say is reported as not found"),
  },
  {
    key: "computerAccess", label: mark("Computer"), panelLabel: mark("Use the computer (files, terminal, desktop)"),
    iconName: "computer", ownerOnly: true, unusual: (on) => !on,
    title: mark("Allows code, shell, desktop and email (always with permission)"),
  },
  { key: "autoSpeak", label: mark("Voice"), panelLabel: mark("Read the answers aloud"), iconName: "speaker",
    title: mark("Reads the answers aloud"), feature: "voice" },
  {
    key: "wakeWord", label: "\"Ehi {assistant}\"", iconName: "mic", requires: "wake_word", feature: "voice",
    title: mark("Continuous listening: say \"Ehi {assistant}\" and then your request (local recognition). It also interrupts the reading in progress."),
  },
];

export class Toolbar {
  constructor() {
    this.root = document.getElementById("toolbar");
    for (const key of ["preferences", "profiles", "personas", "outputStyles", "config", "knowledgeCollections", "currentConversation"]) {
      appState.on(key, () => this.render());
    }
  }

  /** The controls of the bar: {answer: [select...], persona: [select, companion chip], toggles: [{spec, on, element}]}. */
  controls(compact) {
    const preferences = appState.get("preferences");
    const answer = [];
    const profiles = appState.get("profiles");
    if (profiles.length) {
      // The labels of the built-in profiles are translated; the ones of custom assistants are written by the user
      const select = el("select.profile-select", { title: t("Behaviour profile of the chat") },
        profiles.map((p) => el("option", { value: p.id, text: p.builtin ? t(p.label) : p.label, selected: p.id === preferences.profile })));
      select.addEventListener("change", () => appState.setPreference("profile", select.value));
      answer.push({ key: "profile", label: t("Behaviour"), control: select });
    }
    // Output style: chosen in Settings or with "/style"; on the classic bar only while a style other than the default is on
    // (with the default the bar is as it always was), so the user always sees that the answers are being reshaped
    const styles = appState.get("outputStyles") || [];
    const styled = preferences.outputStyle && preferences.outputStyle !== "default" && styles.some((s) => s.id === preferences.outputStyle);
    if (styles.length && (styled || compact)) {
      const style = el("select.profile-select.output-style-select", { title: t("Output style of the answers") },
        styles.map((s) => el("option", { value: s.id, text: s.builtin ? t(s.label) : s.label, selected: s.id === (preferences.outputStyle || "default") })));
      style.addEventListener("change", () => appState.setPreference("outputStyle", style.value));
      answer.push({ key: "outputStyle", label: t("Output style"), control: style });
    }
    const effort = el("select.profile-select", { title: t("How much effort to put into the answer") },
      EFFORT_LEVELS.map((level) => el("option", { value: level.value, text: t(level.label), title: t(level.title), selected: level.value === preferences.effort })));
    effort.addEventListener("change", () => appState.setPreference("effort", effort.value));
    answer.push({ key: "effort", label: t("Effort"), control: effort });
    const collections = appState.get("knowledgeCollections") || [];
    if (collections.length) {
      // Documents the chat searches: all of them, or one collection ("Home", "Work"...); remembered with the chat
      const chosen = collections.some((c) => c.id === preferences.knowledgeCollection) ? preferences.knowledgeCollection : "";
      const documents = el("select.profile-select", { title: t("Documents this chat searches") }, [
        el("option", { value: "", text: t("All documents"), selected: !chosen }),
        ...collections.map((c) => el("option", { value: c.id, text: c.name, selected: c.id === chosen })),
      ]);
      documents.addEventListener("change", () => appState.setPreference("knowledgeCollection", documents.value));
      answer.push({ key: "knowledgeCollection", label: t("Documents"), control: documents });
    }
    const config = appState.get("config") || {};
    // Computer access and automatic approval: only for the owner (they do not exist from the network)
    const owner = config.access?.owner !== false;
    const coding = Boolean(appState.get("currentConversation")?.code_folder);
    const toggles = TOGGLES.filter((item) => (!item.requires || config[item.requires]) && (!item.ownerOnly || owner)
        && (!item.feature || featureOn(config, item.feature))     // a reduced profile: its toggles only (I217)
        && !(compact && item.codingOnly && !coding))              // Explain choices: in a coding chat (8e)
      .map((toggle) => {
        const on = Boolean(preferences[toggle.key]);
        return { spec: toggle, on, element: el(`button.toggle-chip${on ? ".on" : ""}${toggle.danger ? ".danger" : ""}`, {
          title: t(toggle.title),
          "aria-pressed": String(on),
          onclick: () => appState.setPreference(toggle.key, !on),
        }, [icon(ICONS[toggle.iconName]), el("span.chip-label", { text: t(toggle.label) })]) };
      });
    // persona: voice personality and companion switch; mode: Ask / Accept edits / Plan first / Approve everything
    return { answer, persona: personaControls(), toggles, mode: modeSelect(owner) };
  }

  render() {
    clear(this.root);
    closeModesPanel();
    const compact = compactControls();
    document.body.classList.toggle("compact-controls", compact);
    const { answer, persona, toggles, mode } = this.controls(compact);
    if (!compact) {                                               // Settings > Interface > Classic controls
      this.root.append(...answer.map((item) => item.control), mode, ...persona.filter(Boolean), ...toggles.map((item) => item.element));
      return;
    }
    const preferences = appState.get("preferences");
    const [personaSelect, companionChip] = persona;
    const named = answer.filter((item) => item.control.selectedIndex >= 0 && !isDefault(item))
      .map((item) => item.control.options[item.control.selectedIndex].text);
    // in the Modes panel a switch says what it does (UI audit 27/11, the owner's B1): its panelLabel when it has one
    const switchOf = (item) => switchRow({ label: t(item.spec.panelLabel || item.spec.label), title: t(item.spec.title), on: item.on,
      danger: item.spec.danger, iconName: item.spec.iconName, onToggle: (value) => appState.setPreference(item.spec.key, value) });
    const group = (names) => toggles.filter((item) => names.includes(item.spec.key)).map(switchOf);
    const companionOn = Boolean(preferences.companion);
    const chips = toggles.filter((item) => item.spec.unusual ? item.spec.unusual(item.on) : item.on).map((item) => ({
      label: item.spec.key === "computerAccess" ? t("Computer off") : t(item.spec.label), title: t(item.spec.title),
      danger: item.spec.danger, iconName: item.spec.iconName,
      off: () => appState.setPreference(item.spec.key, item.spec.key === "computerAccess"),
    }));
    const current = PERMISSION_MODES.find((item) => item.value === modeOf(preferences));
    if (current.value !== "ask") {                                // a mode other than Ask stays visible
      chips.unshift({ label: t(current.label), title: t(current.title), danger: current.danger,
        iconName: current.value === "full" ? "bolt" : current.value === "plan" ? "plan" : "edit", off: () => setMode("ask") });
    }
    if (companionChip && companionOn) {
      chips.push({ label: t("Animated avatar"), title: companionChip.title, iconName: "brain", off: () => appState.setPreference("companion", false) });
    }
    this.root.append(...modesControls({
      label: [t("Modes"), ...named].join(" · "),
      chips,
      mcp: document.getElementById("mcp-web"),
      sections: () => [
        { title: t("Answer"), rows: [...answer.map((item) => choiceRow(item.label, item.control)),
          ...(personaSelect ? [choiceRow(t("Personality"), personaSelect)] : [])] },
        // the computer's switch inside "How it works": no section of one row named like its switch (owner's B1)
        { title: t("How it works"), rows: [choiceRow(t("Permissions"), mode), ...group(["hintsMode", "documentsOnly", "computerAccess"])] },
        { title: t("Voice"), rows: [...group(["autoSpeak", "wakeWord"]), ...(companionChip ? [switchRow({
          label: t("Animated avatar"), title: companionChip.title, on: companionOn, iconName: "brain",
          onToggle: (value) => appState.setPreference("companion", value) })] : [])] },
      ],
    }));
  }
}

/** A choice at its default is not named on the Modes button: the default profile and effort, no style, all documents. */
function isDefault({ key, control }) {
  const fallback = { profile: DEFAULT_PREFERENCES.profile, effort: DEFAULT_PREFERENCES.effort, outputStyle: "default" }[key];
  return !control.value || control.value === fallback;
}
