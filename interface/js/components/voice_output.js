/**
 * Reading answers aloud (Piper synthesis on the engine).
 *
 * Two ways of speaking:
 *   speak(text)        reads a finished text
 *   streaming          beginStream() / pushText() / flushStream() / endStream(): the answer is read
 *                      WHILE it is being written, one sentence at a time. Each sentence is sent to
 *                      the engine as soon as it is complete and played in order, so the voice starts
 *                      after the first sentence instead of at the end of the whole answer.
 * Code blocks, Markdown symbols, links, citation numbers and emoji are not read.
 *
 * Events (this.events): "play" {audio, text} when a piece starts playing, "end" {audio} when it finishes,
 * "stop" when the reading is interrupted. The animated companion uses them for lip sync and expressions.
 * getPersona(): the voice personality whose voice, speed and pitch the engine uses (null = plain voice).
 * getConversationId(): the chat being read; its "speak slower / faster" override applies (engine/assistant/speech/speech_override.py).
 */

import { currentLanguage } from "../i18n/index.js";
import { textSeconds } from "./silent_speech.js";

const MIN_SENTENCE_CHARS = 28;          // shorter fragments are joined to the next sentence
const SENTENCE_END = /([.!?…]+["»”)\]]*)(\s+|$)|\n+/;

/** Text as it should be spoken: no code, no Markdown marks, no URLs, no citation numbers. */
// Emoji are never read aloud (owner 2026-11-11): pictographs (not ©, ®, ™, ‼, ⁉, which read as text), skin tones,
// flag letters, tag characters, variation selectors, the joiner and the keycap mark (a keycap's digit stays).
// Not \p{Emoji}: it matches the digits, # and * too.
// ...and the text faces (":)", ";-)", ":D", "<3", "^_^", "xD"; the same as text_to_speech.py TEXT_FACE): "10:30" stays
const TEXT_FACE = /(?<![\w:/])(?:[:;=][-'^o]?[)(\][DPpOo3|*]+|<3+|\^_*\^|[xX]D+)(?!\w)/g;
const EMOJI = /(?![\u00A9\u00AE\u2122\u203C\u2049])\p{Extended_Pictographic}|[\p{Emoji_Modifier}\p{Regional_Indicator}\u{E0020}-\u{E007F}\uFE0E\uFE0F\u200D\u20E3]/gu;

export function speakableText(text) {
  return text
    .replace(EMOJI, " ")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/\[\d{1,3}\]/g, "")
    .replace(/https?:\/\/\S+/g, " ")
    .replace(TEXT_FACE, " ")
    .replace(/^\s{0,3}(#{1,6}|[-*+]|\d+\.)\s+/gm, "")
    .replace(/[*_~|>#]/g, "")
    .replace(/[ \t]+/g, " ")
    .trim();
}

export class VoiceOutput {
  constructor(client, getVoice) {
    this.client = client;
    this.getVoice = getVoice;
    this.audio = null;
    this.generation = 0;       // every new reading (or stop) invalidates the previous ones
    this.stream = null;        // { buffer, inCode, pending, chain } while reading a streamed answer
    this.events = new EventTarget();
    this.getPersona = () => null;
    this.getConversationId = () => null;
    this.silent = false;       // the avatar's speaker off: its mouth says the words, no voice (silent_speech.js)
    this.aloud = false;        // the avatar's speaker on while its window shows: every answer is read aloud
    this.speaker = null;       // "carlegid": CarlEgid's own voice whatever the self (its companion window, companion.html)
  }

  /** Synthesis of one piece of text with the current voice (and persona, if any). */
  synthesize(text) {
    return this.client.synthesize(text, this.getVoice(), { persona: this.getPersona(), language: currentLanguage(),
      conversationId: this.getConversationId(), speaker: this.speaker });
  }

  get speaking() {
    return Boolean((this.audio && !this.audio.paused) || this.miming || (this.stream && this.stream.pending > 0));
  }

  /** Reads a finished text; the promise resolves when the reading ends (or is interrupted). */
  async speak(text) {
    this.stop();
    const generation = this.generation;
    const spoken = speakableText(text || "");
    if (!spoken) return;
    if (this.silent) return this.mime(spoken, generation);
    const blob = await this.synthesize(spoken);
    if (generation !== this.generation) return;     // stopped or replaced while synthesising
    await this.play(blob, spoken);
  }

  async play(blob, text = "") {
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    this.audio = audio;
    this.events.dispatchEvent(new CustomEvent("play", { detail: { audio, text } }));
    await new Promise((resolve) => {
      audio.addEventListener("ended", resolve, { once: true });
      audio.addEventListener("pause", resolve, { once: true });
      audio.addEventListener("error", resolve, { once: true });
      audio.play().catch(resolve);
    });
    URL.revokeObjectURL(url);
    this.events.dispatchEvent(new CustomEvent("end", { detail: { audio } }));
  }

  /** Silent: "play" (no audio, the text and its length) and "end" after that time, unless stopped meanwhile. */
  async mime(text, generation = this.generation) {
    const seconds = textSeconds(text);
    this.miming = true;
    this.events.dispatchEvent(new CustomEvent("play", { detail: { audio: null, text, silent: true, seconds } }));
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, seconds * 1000);
      this.endMime = () => { clearTimeout(timer); resolve(); };
    });
    this.miming = false;
    if (generation === this.generation) this.events.dispatchEvent(new CustomEvent("end", { detail: { audio: null } }));
  }

  // ------------------------------------------------------------ streaming
  beginStream() {
    this.stop();
    // carry: backticks at the end of a piece, kept until the next one ("``" + "`" must still open a code block)
    this.stream = { buffer: "", carry: "", inCode: false, pending: 0, chain: Promise.resolve(), generation: this.generation,
      segment: 0 };
  }

  /** The message being written was withdrawn (message_withdrawn): its text not read yet is dropped, queued sentences
   *  of it included, and never joins the next message (17/11: its last words were read with the rewritten answer). */
  withdraw() {
    if (!this.stream) return;
    Object.assign(this.stream, { buffer: "", carry: "", inCode: false, segment: this.stream.segment + 1 });
  }

  /** Adds a piece of the answer; complete sentences are queued for reading. */
  pushText(text) {
    const stream = this.stream;
    if (!stream) return;
    let incoming = stream.carry + text;
    stream.carry = incoming.match(/`{1,2}$/)?.[0] || "";
    incoming = incoming.slice(0, incoming.length - stream.carry.length);
    for (const part of incoming.split(/(```)/)) {
      if (part === "```") { stream.inCode = !stream.inCode; continue; }       // code blocks are skipped entirely
      if (!stream.inCode) stream.buffer += part;
    }
    let match;
    let searchFrom = 0;
    while ((match = SENTENCE_END.exec(stream.buffer.slice(searchFrom)))) {
      const end = searchFrom + match.index + match[0].length;
      if (end < MIN_SENTENCE_CHARS) { searchFrom = end; continue; }          // too short: wait for more text
      this.enqueue(stream.buffer.slice(0, end));
      stream.buffer = stream.buffer.slice(end);
      searchFrom = 0;
    }
  }

  /** End of a message: what is left in the buffer is read even without final punctuation. */
  flushStream() {
    if (!this.stream) return;
    if (!this.stream.inCode) this.stream.buffer += this.stream.carry;
    this.stream.carry = "";
    this.enqueue(this.stream.buffer);
    this.stream.buffer = "";
    this.stream.inCode = false;
  }

  enqueue(text) {
    const stream = this.stream;
    const spoken = speakableText(text);
    if (!stream || !spoken) return;
    stream.pending += 1;
    const { segment } = stream;
    const current = () => stream.generation === this.generation && stream.segment === segment;
    if (this.silent) {                                   // the avatar's mouth only: the sentences in order, no synthesis
      stream.chain = stream.chain.then(async () => {
        if (current()) await this.mime(spoken, stream.generation);
        stream.pending -= 1;
      });
      return;
    }
    // Synthesis starts at once (while the previous sentence is still playing); playback keeps the order
    const audio = this.synthesize(spoken).catch(() => null);
    stream.chain = stream.chain.then(async () => {
      const blob = await audio;
      if (!current()) { stream.pending -= 1; return; }
      if (this.silent) await this.mime(spoken, stream.generation);     // the speaker turned off meanwhile: the lips
      else if (blob) await this.play(blob, spoken);
      stream.pending -= 1;
    });
  }

  /** The avatar's speaker turned off mid-reading: the voice stops at once, the rest of the answer goes on its lips. */
  hush() {
    if (!this.audio) return;
    this.audio.pause();                                  // play() resolves on "pause": the next sentence follows
    this.audio = null;
  }

  /** Resolves when everything queued has been read (or the reading was stopped). */
  async endStream() {
    const stream = this.stream;
    if (!stream) return;
    this.flushStream();
    await stream.chain;
    if (this.stream === stream) this.stream = null;
  }

  stop() {
    this.generation += 1;
    this.stream = null;
    if (this.audio) {
      this.audio.pause();
      this.audio = null;
    }
    this.endMime?.();
    this.events.dispatchEvent(new CustomEvent("stop"));
  }
}
