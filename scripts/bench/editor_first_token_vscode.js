/**
 * PC-2.4, the VS Code side of scripts/bench/editor_first_token.py: the extension's own send path under Node.
 *
 * The extension's modules load with the test stand-in of the "vscode" module (integrations/vscode-carlegid/test/
 * fake_vscode.js); everything from CarlEgidApp.send to the "event" it emits for the first token is the shipped code:
 * src/app.js (context, chat, body), lib/engine_client.js, lib/local_fetch.js (TLS with the pinned authority),
 * lib/sse.js. Not run here: the webview (the panel's postMessage and the frame that draws the text).
 *
 *   node editor_first_token_vscode.js ENGINE_URL CA_FILE RUNS PAUSE_MS WORK_DIR
 *
 * One JSON line per send on stdout: {run, t_send, t_first, t_shown} (seconds since the epoch, this machine's clock).
 */

"use strict";

const fs = require("fs");
const path = require("path");

const EXTENSION = path.join(__dirname, "..", "..", "integrations", "vscode-carlegid");
const { createFakeVscode, withFakeVscode, fakeContext } = require(path.join(EXTENSION, "test", "fake_vscode"));

const now = () => (performance.timeOrigin + performance.now()) / 1000;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function main() {
  const [engineUrl, caFile, runs, pauseMs, work] = process.argv.slice(2);
  const fake = createFakeVscode({ settings: { engineUrl, shareContext: true, model: "auto" } });
  fake.vscode.workspace.workspaceFolders = [{ uri: { fsPath: work } }];
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require(path.join(EXTENSION, "src", "app"));
    const context = fakeContext();
    if (caFile) await context.globalState.update("carlegid.localAuthority", fs.readFileSync(caFile, "utf8"));
    await context.workspaceState.update("carlegid.conversationId", "c1");          // the workspace's chat, kept
    const app = new CarlEgidApp(context);
    // The panel opens (ChatPanel.start): the capabilities and the chat's history, as the panel asks them
    const features = await app.client.capabilities().then((c) => c.features).catch(() => []);
    if (typeof app.conversation === "function") await app.conversation("c1");
    else await app.client.request("/api/conversations/c1");
    try {
      const { prewarm } = require(path.join(EXTENSION, "src", "prewarm"));
      await prewarm(app, features);
    } catch (error) {
      if (error.code !== "MODULE_NOT_FOUND") throw error;                           // before PC-2.4: no pre-warm
    }
    for (let run = 0; run < Number(runs); run += 1) {
      await sleep(Number(pauseMs));
      let first = null;
      const listener = app.on("event", (event) => { if (event.type === "token" && first === null) first = now(); });
      const sent = now();
      await app.send(`hello ${run}`);
      listener.dispose();
      process.stdout.write(`${JSON.stringify({ run, t_send: sent, t_first: first, t_shown: first })}\n`);
    }
  });
}

main().catch((error) => {
  process.stderr.write(`${error && error.stack ? error.stack : error}\n`);
  process.exit(1);
});
