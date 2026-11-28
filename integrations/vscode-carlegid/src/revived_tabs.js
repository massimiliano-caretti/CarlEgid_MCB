/**
 * The CarlEgid tabs VS Code restores after a window reload. A webview tab with no serializer came back as a blank
 * page (owner, 2026-11-11: "pannello vuoto o bianco"): a chat tab is drawn again (the workspace's chat first, then
 * chats of their own, ChatPanel.show(_, revived)); a run page or a player, built for one moment, is closed instead
 * of staying blank. package.json's onWebviewPanel activation events make VS Code activate the extension for them.
 */

"use strict";

const vscode = require("vscode");

/** @param {{ panel: object, openSeparatePanel: (revived: object) => object }} chats */
function reviveTabs({ panel, openSeparatePanel }) {
  if (typeof vscode.window.registerWebviewPanelSerializer !== "function") return [];
  const revive = async (tab) => (panel.panel ? openSeparatePanel(tab) : panel.show(false, tab));
  const close = async (tab) => tab.dispose();
  return [
    vscode.window.registerWebviewPanelSerializer("carlegid.chat", { deserializeWebviewPanel: revive }),
    vscode.window.registerWebviewPanelSerializer("carlegid.run", { deserializeWebviewPanel: close }),
    vscode.window.registerWebviewPanelSerializer("carlegid.audio", { deserializeWebviewPanel: close }),
  ];
}

module.exports = { reviveTabs };
