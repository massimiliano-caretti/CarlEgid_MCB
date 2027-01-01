/**
 * AudioWorklet: converts the microphone audio to 16-bit mono PCM at 16 kHz
 * (the format expected by the wake word recogniser) and sends it
 * to the main thread in blocks of about 100 ms.
 */

const TARGET_RATE = 16000;
const BLOCK_SAMPLES = 1600;

class PcmDownsampler extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET_RATE;
    this.position = 0;
    this.buffer = new Int16Array(BLOCK_SAMPLES);
    this.filled = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    // Simple downsampling (enough for speech recognition)
    while (this.position < channel.length) {
      const sample = Math.max(-1, Math.min(1, channel[Math.floor(this.position)]));
      this.buffer[this.filled++] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
      if (this.filled === BLOCK_SAMPLES) {
        this.port.postMessage(this.buffer.buffer.slice(0));
        this.filled = 0;
      }
      this.position += this.ratio;
    }
    this.position -= channel.length;
    return true;
  }
}

registerProcessor("pcm-downsampler", PcmDownsampler);
