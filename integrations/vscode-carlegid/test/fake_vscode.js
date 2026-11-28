/**
 * A stand-in for the "vscode" module, enough to load and activate the extension under plain Node:
 * every unknown property is a callable / constructible proxy; the parts the tests look at are real
 * (registered commands, configuration defaults from package.json, workspace state).
 */

"use strict";

const Module = require("module");
const path = require("path");

function proxy(name) {
  const target = function () {};
  const store = new Map();
  return new Proxy(target, {
    get(_, property) {
      if (property === "then") return undefined;                      // not a promise
      if (property === Symbol.toPrimitive) return () => `[fake ${name}]`;
      if (property === Symbol.iterator) return function* empty() {};
      if (property === Symbol.hasInstance) return () => false;
      if (property === "length") return 0;
      if (!store.has(property)) store.set(property, proxy(`${name}.${String(property)}`));
      return store.get(property);
    },
    set(_, property, value) {
      store.set(property, value);
      return true;
    },
    apply() {
      return proxy(`${name}()`);
    },
    construct() {
      return proxy(`new ${name}`);
    },
  });
}

class EventEmitter {
  constructor() {
    this.listeners = new Set();
    this.event = (listener) => {
      this.listeners.add(listener);
      return { dispose: () => this.listeners.delete(listener) };
    };
  }

  fire(value) {
    for (const listener of this.listeners) listener(value);
  }

  dispose() {
    this.listeners.clear();
  }
}

function createFakeVscode({ language = "en", settings = {} } = {}) {
  const manifest = require(path.join(__dirname, "..", "package.json"));
  const defaults = {};
  for (const [key, spec] of Object.entries(manifest.contributes.configuration.properties)) {
    defaults[key.replace(/^carlegid\./, "")] = spec.default;
  }
  defaults.language = language;      // the panel's language is the fake editor's, never this machine's (LANG)
  const commands = new Map();
  const messages = [];
  const vscode = proxy("vscode");
  Object.assign(vscode, {
    EventEmitter,
    env: { language, openExternal: () => Promise.resolve(true) },
    commands: {
      registerCommand(name, handler) {
        commands.set(name, handler);
        return { dispose: () => commands.delete(name) };
      },
      executeCommand: () => Promise.resolve(undefined),
    },
    workspace: Object.assign(proxy("vscode.workspace"), {
      getConfiguration: () => ({ get: (key) => (key in settings ? settings[key] : defaults[key]) }),
      workspaceFolders: [],
      textDocuments: [],
    }),
    window: Object.assign(proxy("vscode.window"), {
      activeTextEditor: undefined,
      visibleTextEditors: [],
      tabGroups: { all: [] },
      showInformationMessage: (...args) => { messages.push(["info", ...args]); return Promise.resolve(undefined); },
      showWarningMessage: (...args) => { messages.push(["warning", ...args]); return Promise.resolve(undefined); },
      showErrorMessage: (...args) => { messages.push(["error", ...args]); return Promise.resolve(undefined); },
    }),
    languages: Object.assign(proxy("vscode.languages"), { getDiagnostics: () => [] }),
  });
  return { vscode, commands, messages };
}

/** Makes require("vscode") return the fake while `run` executes (and the extension modules load fresh). */
function withFakeVscode(fake, run) {
  const original = Module._load;
  Module._load = function load(request, ...rest) {
    if (request === "vscode") return fake;
    return original.call(this, request, ...rest);
  };
  const root = path.join(__dirname, "..");
  for (const key of Object.keys(require.cache)) {
    if (key.startsWith(root) && !key.includes(`${path.sep}test${path.sep}`)) delete require.cache[key];
  }
  const restore = () => { Module._load = original; };
  try {
    const result = run();
    if (result && typeof result.then === "function") return result.finally(restore);
    restore();
    return result;
  } catch (error) {
    restore();
    throw error;
  }
}

function fakeContext() {
  const state = new Map();
  const memento = { get: (key) => state.get(key), update: (key, value) => { state.set(key, value); return Promise.resolve(); } };
  return { subscriptions: [], workspaceState: memento, globalState: memento, extensionUri: { fsPath: path.join(__dirname, "..") }, state };
}

module.exports = { createFakeVscode, withFakeVscode, fakeContext, EventEmitter, proxy };
