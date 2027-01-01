// @ts-check
/**
 * Application state with change notification.
 *
 * The user's preferences (model, profile, switches, voice) are remembered
 * in the browser (localStorage) to reopen the app as it was left.
 */

const PREFERENCES_KEY = "carlegid.preferences";
// "Approve all" (fullAccess) holds only for the current chat: it is never remembered from one session to the next.
// "Plan first" (planMode) is per chat too: the engine remembers it with the chat (conversation.plan_mode)
// "Explain my choices" (hintsMode) as well: remembered with the chat (conversation.hints_mode)
// The document collection the chat searches (knowledgeCollection) as well (conversation.knowledge_collection)
// "Accept edits" (acceptEdits) as well (conversation.permission_mode; components/permission_mode.js)
const NON_PERSISTENT_PREFERENCES = new Set(["fullAccess", "planMode", "acceptEdits", "autoMode", "hintsMode", "knowledgeCollection",
  "documentsOnly"]);
// Behaviour profile ids saved by older versions (same table as the engine's LEGACY_PROFILE_IDS)
const LEGACY_PROFILE_IDS = new Map([
  ["bilanciato", "balanced"],
  ["preciso", "precise"],
  ["creativo", "creative"],
  ["conciso", "concise"],
  ["sviluppatore", "developer"],
]);

export const DEFAULT_PREFERENCES = {
  model: null,
  profile: "balanced",
  think: false,
  computerAccess: true,
  fullAccess: false,
  planMode: false,        // "Plan first": read-only exploration, the answer is a plan to approve
  acceptEdits: false,     // "Accept edits": in-project file edits without asking (permission mode, per chat)
  autoMode: false,        // "Auto": the permission guardian approves the safe actions (agent.auto_mode on; per chat)
  hintsMode: false,       // "Explain my choices": occasional "> **Hint:**" notes in the answers
  knowledgeCollection: "", // document collection the chat searches ("" = all the documents)
  documentsOnly: false,   // "Documents only": answers from the documents with citations, not-found enforced (per chat)
  autoSpeak: false,
  wakeWord: false,
  companionSpeaker: true, // the avatar window's speaker: answers read aloud (off: its lips still say the words, no voice)
  companionMic: true,     // the avatar window's microphone: CarlEgid listens (off: no dictation, wake word or voice conversation)
  companionSize: "normal", // the avatar window: "normal" | "max" | "min" (docked in the bar)
  voiceInterrupt: "off",  // voice conversation: talking over the reading stops it ("off" | "reading" | "turn": the answer too)
  voiceHeadphones: false, // headphones: the interruption by voice is more sensitive (no echo from the speakers)
  voiceCommands: false,   // "speak slower / faster / shorter" said in a voice conversation changes the chat's reading
  voice: null,
  theme: "system",
  effort: "auto",         // answer effort: "auto" (estimated per request) | "fast" | "normal" | "deep" | "heavy"
  language: null,         // interface language (null = detect from the keyboard, else English)
  followUps: true,        // suggested follow-up questions under the answers
  verificationLevel: null, // coding: "off" | "light" | "standard" | "thorough" (null = engine default; projects may override)
  // Interface customisation (components/interface_settings.js); the defaults are the interface as it always was
  keybindings: {},        // the user's own shortcut combinations { actionId: "Ctrl+Shift+N" } (state/keybindings.js)
  vimMode: false,         // vim mode of the message box (components/vim_mode.js)
  statusLine: [],         // items of the status line under the box, in order (components/status_bar.js); [] = no line
  outputStyle: "default", // how the answers are written (engine/assistant/style/output_styles.py)
  preserveReasoning: false, // chat options of the model panel: the earlier answers keep their reasoning (UNS-13)
};

/** Current id of a behaviour profile: a legacy (Italian) id is mapped to the new one. */
function currentProfileId(id) {
  return LEGACY_PROFILE_IDS.get(id) || id;
}

/** The avatar's one voice switch of before (companionSilent) becomes its two switches, both as it was. */
export function migrateCompanionSilent(stored) {
  if (!("companionSilent" in stored)) return stored;
  const on = !stored.companionSilent;
  if (!("companionSpeaker" in stored)) stored.companionSpeaker = on;
  if (!("companionMic" in stored)) stored.companionMic = on;
  delete stored.companionSilent;
  return stored;
}

function loadPreferences() {
  try {
    const stored = JSON.parse(localStorage.getItem(PREFERENCES_KEY) || "{}");
    NON_PERSISTENT_PREFERENCES.forEach((name) => delete stored[name]);
    if (stored.profile) stored.profile = currentProfileId(stored.profile);
    migrateCompanionSilent(stored);
    return { ...DEFAULT_PREFERENCES, ...stored };
  } catch (_) {
    return { ...DEFAULT_PREFERENCES };
  }
}

class AppState {
  constructor() {
    this.data = {
      config: null,
      models: [],
      loadedModels: [],           // the models Ollama holds now (model_pill.js, /api/ollama/power): the selector names it
      profiles: [],
      conversations: [],
      showArchived: false,
      search: "",
      currentConversationId: null,
      currentConversation: null,
      messages: [],
      busy: false,
      user: null,                 // signed-in user (null = guest)
      projects: [],
      knowledgeCollections: [],   // document collections of the user ("Home", "Work"...): chat-level selection
      agents: [],                 // custom agents the user can call with "@name" (library_panel.js)
      domainAgents: [],           // the built-in domain agents this user may call with "@name" (same menu, after them)
      roleAgents: [],             // CarlEgid's callable roles (planner, tester...): "@name", after the domain agents
      savedPrompts: [],           // the user's saved prompts, "/name" in the message box (library_panel.js)
      chatCommands: [],           // the chat's skills and file commands, "/name args" (file_commands.js)
      modCommands: null,          // (reservedIds, send) => the "/" entries of the enabled command mods (RG-9,
                                  // interface_mods_commands.js, loaded only with interface.mods on)
      contextUsage: null,         // the open chat's last context fill {used, window} (chat_controller.js
                                  // updateContextMeter), null before the first answer
      todoCount: null,            // the open "To do for you" items (user_actions_panel.js), null until read
      outputStyles: [],           // output styles the user can choose (built-in and their own)
      currentProjectId: null,     // project open in the sidebar (null = normal history)
      temporaryChat: false,       // the next new chat will be temporary
      pendingChatTitle: null,     // "New chat with a name...": the name the next chat is created with
      preferences: loadPreferences(),
    };
    this.listeners = new Map();
  }

  get(key) {
    return this.data[key];
  }

  /** Updates one or more keys and notifies their observers. */
  set(patch) {
    Object.assign(this.data, patch);
    for (const key of Object.keys(patch)) {
      (this.listeners.get(key) || []).forEach((listener) => listener(this.data[key]));
    }
  }

  on(key, listener) {
    if (!this.listeners.has(key)) this.listeners.set(key, []);
    this.listeners.get(key).push(listener);
  }

  /** Updates the preferences and saves them in the browser. */
  setPreference(name, value) {
    // A chat saved by an older version may still carry a legacy profile id
    if (name === "profile") value = currentProfileId(value);
    const preferences = { ...this.data.preferences, [name]: value };
    const persistent = { ...preferences };
    NON_PERSISTENT_PREFERENCES.forEach((key) => delete persistent[key]);
    try { localStorage.setItem(PREFERENCES_KEY, JSON.stringify(persistent)); } catch (_) { /* storage not available */ }
    this.set({ preferences });
  }
}

export const appState = new AppState();
