/**
 * Continuous listening for the wake word "CarlEgid" (local recognition on the engine).
 *
 * When it hears it:
 *   - if CarlEgid is speaking, it stops at once (interruption, "barge-in")
 *   - it listens to the request that follows and sends it
 * The listening is suspended while the request is being recorded and resumes right after.
 */

export class WakeWordListener {
  /**
   * @param {EngineClient} client  client of the engine (address and access token)
   * @param {Function} onWake      called when the wake word is spoken
   */
  constructor(client, onWake) {
    this.client = client;
    this.onWake = onWake;
    this.active = false;
    this.paused = false;
  }

  async start() {
    if (this.active) return;
    this.active = true;
    // stop() while the microphone permission or the worklet is pending: what was opened is released here
    const session = (this.session = (this.session || 0) + 1);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
      if (session !== this.session) { stream.getTracks().forEach((track) => track.stop()); return; }
      this.stream = stream;
      const context = new AudioContext();
      this.context = context;
      await context.audioWorklet.addModule("js/audio/pcm_worklet.js");
    } catch (error) {
      // Permission refused or worklet not loaded: no longer "active" (start() would otherwise refuse forever)
      // and the microphone opened so far is released
      if (session === this.session) this.stop();
      throw error;
    }
    if (session !== this.session) return;                       // stop() already closed this context and stream
    const source = this.context.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.context, "pcm-downsampler");
    source.connect(this.node);
    this.connect();
    this.node.port.onmessage = (event) => {
      if (!this.paused && this.socket && this.socket.readyState === WebSocket.OPEN) this.socket.send(event.data);
    };
  }

  connect() {
    // ws:// or wss:// like the engine; the token is needed when connecting from the network
    const socket = new WebSocket(this.client.withToken(`${(this.client.directUrl || this.client.baseUrl).replace(/^http/, "ws")}/api/speech/wake`));
    const session = this.session;
    this.socket = socket;
    socket.binaryType = "arraybuffer";
    socket.onmessage = (event) => {
      if (socket !== this.socket) return;                       // a replaced connection never wakes CarlEgid
      const message = JSON.parse(event.data);
      if (message.event === "wake" && !this.paused) this.onWake();
      if (message.event === "error") { this.stop(); this.onError?.(message.message); }
    };
    // If the engine restarts, the connection is re-established automatically, only by the listening session that
    // owned this socket (a stop() + start() within the delay must not end up with two connections)
    socket.onclose = () => {
      if (!this.active || socket !== this.socket) return;
      setTimeout(() => { if (this.active && session === this.session && socket === this.socket) this.connect(); }, 3000);
    };
  }

  pause() { this.paused = true; }
  resume() { this.paused = false; }

  stop() {
    this.active = false;
    this.session = (this.session || 0) + 1;
    this.socket?.close();
    this.node?.disconnect();
    this.context?.close();
    this.stream?.getTracks().forEach((track) => track.stop());
    this.socket = this.node = this.context = this.stream = null;
  }
}
