/**
 * The microphone of CarlEgid's companion window (the owner, 2026-11-21: "manca il pulsante del microfono"): he talks
 * to CarlEgid from the window as in the browser's companion, and the request goes to CarlEgid's chat open in VS Code.
 *
 *  - a click listens (VoiceInput: it stops by itself after the pause that follows his words, or at a second click);
 *    while it listens CarlEgid stops reading, so he never hears himself
 *  - the words, transcribed by the engine, go to POST /api/companion-feed/ask (engine/integrations/companion_asks.py):
 *    the VS Code window that opened the companion sends them as a message of its CarlEgid chat, and the answer comes
 *    back read aloud through the feed (companion_feed.js)
 *  - onState(state, text): "listening", "sent" (text), "nobody" (no VS Code window took it), "unheard" (nothing
 *    understood), "error" (text), "idle"
 */

import { VoiceInput } from "./voice_input.js";

export class CompanionEar {
  constructor({ client, voiceOutput, onState = () => {}, voiceInput = null }) {
    Object.assign(this, { client, voiceOutput, onState });
    this.voiceInput = voiceInput || new VoiceInput(client);
  }

  get listening() {
    return Boolean(this.voiceInput.recording || this.voiceInput.starting);
  }

  /** From his click: starts listening, or (listening) stops and sends what he said. */
  async toggle() {
    if (this.listening) {
      this.voiceInput.stop();
      return;
    }
    this.voiceOutput.stop();                                   // he speaks: CarlEgid is quiet
    this.onState("listening");
    let text = "";
    try {
      text = (await this.voiceInput.listen({ autoStop: true })).trim();
    } catch (error) {
      this.onState("error", String(error?.message || error));
      return;
    }
    if (!text) {
      this.onState("unheard");
      return;
    }
    const reply = await this.client.request("/api/companion-feed/ask", { method: "POST", body: { text } })
      .catch(() => null);
    this.onState(reply?.delivered ? "sent" : "nobody", text);
  }
}
