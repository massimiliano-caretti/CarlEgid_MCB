/**
 * Media player panel next to the chat ("media canvas").
 *
 *  - opened when CarlEgid plays something (play_media, or show_to_user with a video); it lives outside the chat
 *    column, so it keeps playing across new messages and chat switches; its queue and position are remembered in
 *    the browser, so a reload restores it (paused, with a "click to play" overlay)
 *  - official embeds only, driven through their documented postMessage protocols (the same messages their JS
 *    player APIs send): YouTube via youtube-nocookie, Vimeo, Dailymotion, the SoundCloud widget; HTML5 audio/video
 *    for direct files, podcast episodes and the local files served by the engine. No third-party script runs in
 *    this page and nothing is downloaded: messages are accepted only from the player's own iframe and origin
 *  - commands from the engine ("media" stream events of media_control and of the instant commands), from the
 *    buttons, and from short typed/spoken commands while CarlEgid is busy (recognised by /api/media/command)
 *  - the state (title, source, position, duration, playing/paused, volume, queue) goes with every message
 *    (snapshot()), so the model knows what is playing ("rimettilo dall'inizio" works)
 *  - autoplay with sound needs a user gesture: the click on Send counts; otherwise a "click to play" overlay
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";

const STORAGE_KEY = "carlegid.mediaPlayer";
const HANDLED_KEY = "carlegid.mediaPlayer.handled";
const MAX_HANDLED_IDS = 200;              // ids of the stream events already executed (a reconnection replays them)
const AUTOPLAY_CHECK_MS = 3500;           // an embed that is not playing after this long needs a click
const SAVE_EVERY_MS = 5000;               // position saved at most this often while playing
const VOLUME_DEFAULT = 80;

export const PROVIDER_ORIGINS = {
  youtube: ["https://www.youtube-nocookie.com", "https://www.youtube.com"],
  vimeo: ["https://player.vimeo.com"],
  dailymotion: ["https://www.dailymotion.com", "https://geo.dailymotion.com"],
  soundcloud: ["https://w.soundcloud.com"],
};
const EMBED_PROVIDERS = new Set(Object.keys(PROVIDER_ORIGINS));
const FILE_PROVIDERS = new Set(["audio", "video"]);

const PLAYER_ICONS = {
  play: '<path d="M7 4l13 8-13 8z"/>',
  pause: '<path d="M7 4h3v16H7zM14 4h3v16h-3z"/>',
  next: '<path d="M5 4l10 8-10 8zM18 4v16"/>',
  previous: '<path d="M19 4L9 12l10 8zM6 4v16"/>',
  volume: '<path d="M11 5L6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/>',
  muted: '<path d="M11 5L6 9H3v6h3l5 4z"/><path d="M16 9l5 6M21 9l-5 6"/>',
  queue: '<path d="M4 6h16M4 12h10M4 18h10M17 15l4 3-4 3z"/>',
  collapse: '<path d="M6 9l6 6 6-6"/>',
  expand: '<path d="M6 15l6-6 6 6"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
};

// ---------------------------------------------------------------------------
// Pure helpers (tests/unit/tools/media/test_media_player.py runs them with Node)
// ---------------------------------------------------------------------------

/** "1:23" -> 83, "1:02:03" -> 3723, "90" -> 90; null when unreadable. */
export function parseTimestamp(text) {
  const value = String(text ?? "").trim().replace(/s$/i, "");
  if (/^\d+(\.\d+)?$/.test(value)) return Number(value);
  if (!/^\d{1,3}(:\d{1,2}){1,2}$/.test(value)) return null;
  return value.split(":").reduce((total, part) => total * 60 + Number(part), 0);
}

/** Target position of a seek: "+30" / "-10" relative, "1:23" or 83 absolute; clamped to [0, duration]. */
export function resolveSeek(value, position = 0, duration = null) {
  const text = String(value ?? "").trim();
  let target;
  if (/^[+-]\d+(\.\d+)?$/.test(text)) target = (position || 0) + Number(text);
  else target = parseTimestamp(text);
  if (target === null || Number.isNaN(target)) return null;
  target = Math.max(0, target);
  return duration ? Math.min(target, Math.max(0, duration - 1)) : target;
}

/** New volume 0-100: "+15" / "-15" relative, "40" absolute. */
export function resolveVolume(value, current = VOLUME_DEFAULT) {
  const text = String(value ?? "").trim();
  if (!/^[+-]?\d{1,3}$/.test(text)) return null;
  const next = /^[+-]/.test(text) ? (current ?? VOLUME_DEFAULT) + Number(text) : Number(text);
  return Math.max(0, Math.min(100, Math.round(next)));
}

/** m:ss or h:mm:ss. */
export function formatTime(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "--:--";
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = String(total % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${secs}` : `${minutes}:${secs}`;
}

function safeUrl(url) {
  return typeof url === "string" && (/^https?:\/\//i.test(url) || url.startsWith("/api/files/")) ? url : "";
}

/** A media item checked field by field (items come from the engine, from the chat history or from storage). */
export function cleanItem(raw) {
  if (!raw || typeof raw !== "object") return null;
  const provider = String(raw.provider || "");
  if (!EMBED_PROVIDERS.has(provider) && !FILE_PROVIDERS.has(provider)) return null;
  const item = {
    provider,
    media_id: String(raw.media_id || ""),
    url: safeUrl(raw.url),
    source_url: safeUrl(raw.source_url) || (typeof raw.source_url === "string" && raw.source_url.startsWith("/") ? raw.source_url : ""),
    title: String(raw.title || "").slice(0, 200),
    subtitle: String(raw.subtitle || "").slice(0, 120),
    duration: Number.isFinite(raw.duration) ? raw.duration : null,
    local: Boolean(raw.local),
  };
  if (FILE_PROVIDERS.has(provider) && !item.url) return null;
  if (provider === "soundcloud" && !/^https:\/\/soundcloud\.com\/[\w./-]+$/.test(item.media_id)) return null;
  if (["youtube", "vimeo", "dailymotion"].includes(provider) && !/^[\w-]{3,20}$/.test(item.media_id)) return null;
  return item;
}

/** Media item of an embed URL of an older video preview (before previews carried "media"). */
function itemFromEmbedUrl(embed, title, source) {
  let match = /youtube(?:-nocookie)?\.com\/embed\/([\w-]+)/.exec(embed || "");
  if (match) return cleanItem({ provider: "youtube", media_id: match[1], title, source_url: source });
  match = /player\.vimeo\.com\/video\/(\d+)/.exec(embed || "");
  if (match) return cleanItem({ provider: "vimeo", media_id: match[1], title, source_url: source });
  match = /dailymotion\.com\/embed\/video\/([\w]+)/.exec(embed || "");
  if (match) return cleanItem({ provider: "dailymotion", media_id: match[1], title, source_url: source });
  return null;
}

/** True for the previews the media player plays instead of the side canvas. */
export function isMediaPreview(preview) {
  return Boolean(preview) && ["media", "video_embed", "video_file"].includes(preview.preview_kind);
}

/** Media items of a preview (play_media: "items"; show_to_user video: "media" or the embed URL). */
export function itemsFromPreview(preview) {
  if (!isMediaPreview(preview)) return [];
  const title = preview.title || "";
  if (preview.preview_kind === "media") return (preview.items || []).map(cleanItem).filter(Boolean);
  const raw = preview.media ? { title, ...preview.media } : null;
  const item = raw ? cleanItem({ ...raw, title: raw.title || title })
    : preview.preview_kind === "video_file" ? cleanItem({ provider: "video", url: preview.video_url, title, source_url: preview.source_url })
      : itemFromEmbedUrl(preview.embed_url, title, preview.source_url);
  return item ? [item] : [];
}

/** URL of the official embed for an item (null for direct files). origin: this page, for the YouTube API. */
export function embedUrl(item, origin, { autoplay = true, start = 0 } = {}) {
  const auto = autoplay ? 1 : 0;
  const at = Math.max(0, Math.floor(start || 0));
  const id = encodeURIComponent(item.media_id);
  switch (item.provider) {
    case "youtube":
      return `https://www.youtube-nocookie.com/embed/${id}?enablejsapi=1&origin=${encodeURIComponent(origin)}` +
        `&rel=0&playsinline=1&autoplay=${auto}${at ? `&start=${at}` : ""}`;
    case "vimeo":
      return `https://player.vimeo.com/video/${id}?api=1&dnt=1&autoplay=${auto}${at ? `#t=${at}s` : ""}`;
    case "dailymotion":
      return `https://www.dailymotion.com/embed/video/${id}?api=postMessage&autoplay=${auto}${at ? `&start=${at}` : ""}`;
    case "soundcloud":
      return `https://w.soundcloud.com/player/?url=${encodeURIComponent(item.media_id)}&auto_play=${autoplay}` +
        "&visual=true&show_comments=false&hide_related=true";
    default:
      return null;
  }
}

/**
 * Messages to post to an embed for a player action (play, pause, seek, volume, mute, unmute, listen).
 * arg: seconds for seek, 0-100 for volume. Returns a list of strings ([] when the provider has no such command).
 */
export function providerCommand(provider, action, arg) {
  const json = (value) => JSON.stringify(value);
  if (provider === "youtube") {
    const call = (func, args = []) => json({ event: "command", func, args });
    return {
      play: [call("playVideo")], pause: [call("pauseVideo")], seek: [call("seekTo", [arg, true])],
      volume: [call("setVolume", [arg])], mute: [call("mute")], unmute: [call("unMute")],
      listen: [json({ event: "listening", id: 1, channel: "widget" })],
    }[action] || [];
  }
  if (provider === "vimeo") {
    const call = (method, value) => json(value === undefined ? { method } : { method, value });
    return {
      play: [call("play")], pause: [call("pause")], seek: [call("setCurrentTime", arg)], volume: [call("setVolume", arg / 100)],
      mute: [call("setMuted", true)], unmute: [call("setMuted", false)],
      listen: ["timeupdate", "play", "pause", "ended"].map((name) => call("addEventListener", name))
        .concat([call("getVideoTitle"), call("getDuration")]),
    }[action] || [];
  }
  if (provider === "soundcloud") {
    const call = (method, value) => json(value === undefined ? { method } : { method, value });
    return {
      play: [call("play")], pause: [call("pause")], seek: [call("seekTo", Math.round(arg * 1000))], volume: [call("setVolume", arg)],
      mute: [call("setVolume", 0)], unmute: [call("setVolume", arg ?? VOLUME_DEFAULT)],
      listen: ["playProgress", "play", "pause", "finish"].map((name) => call("addEventListener", name))
        .concat([call("getCurrentSound"), call("getDuration")]),
    }[action] || [];
  }
  if (provider === "dailymotion") {
    const call = (command, parameters = []) => json({ command, parameters });
    return {
      play: [call("play")], pause: [call("pause")], seek: [call("seek", [arg])], volume: [call("volume", [arg / 100])],
      mute: [call("muted", [true])], unmute: [call("muted", [false])], listen: [],
    }[action] || [];
  }
  return [];
}

function decodeMessage(data) {
  if (data && typeof data === "object") return data;
  if (typeof data !== "string") return null;
  try { return JSON.parse(data); } catch (_) { /* not JSON */ }
  if (data.includes("=")) return Object.fromEntries(new URLSearchParams(data));     // Dailymotion: "event=timeupdate&time=3"
  return null;
}

/**
 * State change carried by a message of an embed: {position, duration, playing, ended, ready, title, volume, muted}
 * (only the known fields), or null for messages that say nothing about the playback.
 */
export function parseProviderMessage(provider, data) {
  const message = decodeMessage(data);
  if (!message) return null;
  const update = {};
  const number = (value) => (value === undefined || value === null || value === "" || !Number.isFinite(Number(value)) ? undefined : Number(value));
  if (provider === "youtube") {
    if (message.event === "onReady") update.ready = true;
    const info = message.event === "onStateChange" ? { playerState: message.info } : message.info;
    if (info && typeof info === "object") {
      if (number(info.currentTime) !== undefined) update.position = number(info.currentTime);
      if (number(info.duration)) update.duration = number(info.duration);
      if (info.playerState !== undefined) {
        update.playing = info.playerState === 1 || info.playerState === 3;
        if (info.playerState === 0) update.ended = true;
      }
      if (info.videoData && info.videoData.title) update.title = String(info.videoData.title);
      if (number(info.volume) !== undefined) update.volume = number(info.volume);
      if (typeof info.muted === "boolean") update.muted = info.muted;
    }
  } else if (provider === "vimeo") {
    const name = message.event || message.method;
    if (name === "ready") update.ready = true;
    if (name === "timeupdate" || name === "playProgress") {
      if (number(message.data?.seconds) !== undefined) update.position = number(message.data.seconds);
      if (number(message.data?.duration)) update.duration = number(message.data.duration);
    }
    if (name === "play") update.playing = true;
    if (name === "pause") update.playing = false;
    if (name === "ended" || name === "finish") Object.assign(update, { ended: true, playing: false });
    if (message.method === "getVideoTitle" && message.value) update.title = String(message.value);
    if (message.method === "getDuration" && number(message.value)) update.duration = number(message.value);
  } else if (provider === "soundcloud") {
    const name = message.method;
    if (name === "ready") update.ready = true;
    if (name === "playProgress" && number(message.value?.currentPosition) !== undefined) update.position = number(message.value.currentPosition) / 1000;
    if (name === "play") update.playing = true;
    if (name === "pause") update.playing = false;
    if (name === "finish") Object.assign(update, { ended: true, playing: false });
    if (name === "getDuration" && number(message.value)) update.duration = number(message.value) / 1000;
    if (name === "getCurrentSound" && message.value?.title) update.title = String(message.value.title);
  } else if (provider === "dailymotion") {
    const name = message.event;
    if (name === "apiready") update.ready = true;
    if (number(message.time) !== undefined) update.position = number(message.time);
    if (number(message.duration)) update.duration = number(message.duration);
    if (name === "play" || name === "playing") update.playing = true;
    if (name === "pause") update.playing = false;
    if (name === "end" || name === "video_end") Object.assign(update, { ended: true, playing: false });
  }
  return Object.keys(update).length ? update : null;
}

/** Small playlist: the current item and what comes next. */
export class MediaQueue {
  constructor(items = [], index = 0) {
    this.items = items.map(cleanItem).filter(Boolean);
    this.index = this.items.length ? Math.max(0, Math.min(index, this.items.length - 1)) : -1;
  }

  get current() { return this.index >= 0 ? this.items[this.index] : null; }
  get length() { return this.items.length; }

  /** Plays now: the items go right after the current one and the first of them becomes current. */
  playNow(items) {
    const clean = items.map(cleanItem).filter(Boolean);
    if (!clean.length) return null;
    this.items.splice(this.index + 1, 0, ...clean);
    this.index += 1;
    return this.current;
  }

  /** Adds at the end; with nothing playing the first added item becomes current. */
  add(items) {
    const clean = items.map(cleanItem).filter(Boolean);
    this.items.push(...clean);
    if (this.index < 0 && this.items.length) this.index = 0;
    return clean.length;
  }

  next() {
    if (this.index + 1 >= this.items.length) return null;
    this.index += 1;
    return this.current;
  }

  previous() {
    if (this.index <= 0) return null;
    this.index -= 1;
    return this.current;
  }

  jump(index) {
    if (index < 0 || index >= this.items.length) return null;
    this.index = index;
    return this.current;
  }

  /** Keeps only the current item. */
  clearUpcoming() {
    const current = this.current;
    this.items = current ? [current] : [];
    this.index = current ? 0 : -1;
  }

  clear() {
    this.items = [];
    this.index = -1;
  }
}

/** The state sent to the engine with every message (engine/assistant/media_player.py normalize_state). */
export function engineSnapshot(state, queue) {
  const item = queue.current;
  if (!item) return null;
  return {
    title: state.title || item.title || item.source_url,
    provider: item.provider,
    source_url: item.local ? item.title : item.source_url,
    position: Number.isFinite(state.position) ? Math.round(state.position) : null,
    duration: Number.isFinite(state.duration) ? Math.round(state.duration) : item.duration,
    playing: Boolean(state.playing),
    volume: state.volume,
    muted: Boolean(state.muted),
    queue: queue.items.slice(queue.index + 1, queue.index + 6).map((entry) => entry.title || entry.source_url),
    queue_index: queue.index,
    queue_length: queue.length,
  };
}

/** Label of an instant command (chat card, toast). */
export function commandLabel(action, value) {
  const labels = {
    play: () => t("Playing"), resume: () => t("Playing"), pause: () => t("Paused"),
    restart: () => t("Restarted from the beginning"), seek: () => t("Moved to {position}", { position: value }),
    volume: () => t("Volume {value}", { value }), mute: () => t("Muted"), unmute: () => t("Sound on"),
    next: () => t("Next item"), previous: () => t("Previous item"), close: () => t("Player closed"),
    show_queue: () => t("Queue"), clear_queue: () => t("Queue cleared"),
  };
  return (labels[action] || (() => action))();
}

export const COMMAND_SYMBOLS = { play: "▶", resume: "▶", pause: "⏸", restart: "⏮", seek: "⏩", volume: "🔊", mute: "🔇",
  unmute: "🔈", next: "⏭", previous: "⏮", close: "⏹", show_queue: "☰", clear_queue: "☰" };

function storage() {
  try { return globalThis.localStorage || null; } catch (_) { return null; }
}

function readJson(key, fallback) {
  try { return JSON.parse(storage()?.getItem(key) || "null") ?? fallback; } catch (_) { return fallback; }
}

function writeJson(key, value) {
  try { storage()?.setItem(key, JSON.stringify(value)); } catch (_) { /* storage full or blocked */ }
}

// ---------------------------------------------------------------------------
// The panel
// ---------------------------------------------------------------------------

export class MediaPlayer {
  constructor({ client, root = null, toast = null } = {}) {
    this.client = client;
    this.toast = toast;
    this.root = root;
    this.queue = new MediaQueue();
    this.state = { title: "", position: 0, duration: null, playing: false, volume: VOLUME_DEFAULT, muted: false };
    this.collapsed = false;
    this.showingQueue = false;
    this.handled = new Set(readJson(HANDLED_KEY, []));
    this.frame = null;               // iframe of an embed
    this.media = null;               // <audio>/<video> of a direct file
    this.lastSave = 0;
    this.gesture = false;            // the user interacted with the page (autoplay with sound is allowed)
    this.onMessage = (event) => this.receive(event);
    if (typeof document !== "undefined" && document.addEventListener) {
      const mark = () => { this.gesture = true; };
      document.addEventListener("pointerdown", mark, true);
      document.addEventListener("keydown", mark, true);
    }
    if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("message", this.onMessage);
  }

  /** True while something is loaded in the player. */
  get active() { return Boolean(this.queue.current); }

  /** State for the engine (null when the player is closed). */
  snapshot() { return engineSnapshot(this.state, this.queue); }

  canAutoplay() {
    const activation = globalThis.navigator?.userActivation;
    return this.gesture || Boolean(activation && activation.hasBeenActive);
  }

  // ------------------------------------------------------------ entry points
  /** A preview of a stream event: executed once (a reconnection replays the events of the turn). */
  handlePreviewEvent(preview) {
    if (!isMediaPreview(preview)) return false;
    if (preview.id && this.seen(preview.id)) return true;
    return this.playPreview(preview);
  }

  /** A preview opened by the user (chip in the chat, "Watch here"): always played. */
  playPreview(preview) {
    const items = itemsFromPreview(preview);
    if (!items.length) return false;
    if (preview.queue && this.active) {
      const added = this.queue.add(items);
      this.toast?.(t("Added to the queue: {count}", { count: added }));
      this.save();
      this.render();
      return true;
    }
    this.queue.playNow(items);
    this.load({ autoplay: this.canAutoplay() });
    return true;
  }

  /** "media" stream event: {id, action, value}. */
  handleEvent(event) {
    if (!event || (event.id && this.seen(event.id))) return;
    this.command(event.action, event.value);
  }

  seen(id) {
    if (this.handled.has(id)) return true;
    this.handled.add(id);
    // Bounded in memory too, like in the storage: the oldest ids go first (a Set keeps the insertion order)
    for (const old of this.handled) {
      if (this.handled.size <= MAX_HANDLED_IDS) break;
      this.handled.delete(old);
    }
    writeJson(HANDLED_KEY, [...this.handled]);
    return false;
  }

  /** Executes a player action (media_control, instant commands, buttons). */
  command(action, value = null) {
    if (!this.active && action !== "close") return false;
    switch (action) {
      case "play": case "resume": this.play(); break;
      case "pause": this.pause(); break;
      case "restart": this.seek(0); this.play(); break;
      case "seek": {
        const target = resolveSeek(value, this.state.position, this.state.duration);
        if (target !== null) this.seek(target);
        break;
      }
      case "volume": {
        const volume = resolveVolume(value, this.state.volume);
        if (volume !== null) this.setVolume(volume);
        break;
      }
      case "mute": this.setMuted(true); break;
      case "unmute": this.setMuted(false); break;
      case "next": if (this.queue.next()) this.load({ autoplay: true }); else this.toast?.(t("No next item in the queue")); break;
      case "previous": if (this.queue.previous()) this.load({ autoplay: true }); else this.seek(0); break;
      case "close": this.close(); break;
      case "show_queue": this.collapsed = false; this.showingQueue = true; this.render(); break;
      case "clear_queue": this.queue.clearUpcoming(); this.save(); this.render(); break;
      default: return false;
    }
    return true;
  }

  // ------------------------------------------------------------ playback
  load({ autoplay = true, start = 0 } = {}) {
    const item = this.queue.current;
    if (!item) return this.close();
    this.teardown();
    Object.assign(this.state, { title: item.title, position: start, duration: item.duration, playing: false });
    this.wantPlaying = autoplay;
    this.blocked = !autoplay;
    this.embedReady = false;
    this.ensureDom();
    if (FILE_PROVIDERS.has(item.provider)) this.loadFile(item, autoplay, start);
    else this.loadEmbed(item, autoplay, start);
    this.save();
    this.render();
  }

  loadFile(item, autoplay, start) {
    const url = item.url.startsWith("/api/") ? this.client.withToken(this.client.url(item.url)) : item.url;
    const media = el(item.provider === "video" ? "video" : "audio", { src: url, controls: true, preload: "metadata", playsinline: true });
    media.volume = (this.state.volume ?? VOLUME_DEFAULT) / 100;
    media.muted = this.state.muted;
    const sync = () => {
      this.update({ position: media.currentTime, duration: Number.isFinite(media.duration) ? media.duration : null, playing: !media.paused });
    };
    ["timeupdate", "durationchange", "play", "pause"].forEach((name) => media.addEventListener(name, sync));
    media.addEventListener("loadedmetadata", () => { if (start) media.currentTime = start; });
    media.addEventListener("ended", () => this.update({ ended: true, playing: false }));
    media.addEventListener("volumechange", () => this.update({ volume: Math.round(media.volume * 100), muted: media.muted }));
    this.media = media;
    this.stage.prepend(media);
    if (autoplay) this.play();
  }

  loadEmbed(item, autoplay, start) {
    const frame = el("iframe", {
      src: embedUrl(item, globalThis.location?.origin || "", { autoplay, start }),
      allow: "autoplay; encrypted-media; picture-in-picture; fullscreen",
      allowfullscreen: true,
      referrerpolicy: "strict-origin-when-cross-origin",
      title: item.title || t("Media player"),
    });
    frame.addEventListener("load", () => {
      this.post("listen");
      if (this.state.muted) this.post("mute");
      else if (this.state.volume !== null) this.post("volume", this.state.volume);
    });
    this.frame = frame;
    this.stage.prepend(frame);
    clearTimeout(this.autoplayTimer);
    if (autoplay) {
      // A browser that refuses autoplay with sound leaves the embed waiting: offer the click
      this.autoplayTimer = setTimeout(() => {
        if (this.frame === frame && !this.state.playing) { this.blocked = true; this.render(); }
      }, AUTOPLAY_CHECK_MS);
    }
  }

  post(action, arg) {
    const item = this.queue.current;
    if (!this.frame || !item || !this.frame.contentWindow) return;
    const origin = PROVIDER_ORIGINS[item.provider]?.[0];
    for (const message of providerCommand(item.provider, action, arg)) this.frame.contentWindow.postMessage(message, origin);
  }

  /** Messages of the embeds: only from the current iframe and the provider's origin. */
  receive(event) {
    const item = this.queue.current;
    if (!this.frame || !item || event.source !== this.frame.contentWindow) return;
    if (!(PROVIDER_ORIGINS[item.provider] || []).includes(event.origin)) return;
    const update = parseProviderMessage(item.provider, event.data);
    if (!update) return;
    if (update.ready) {
      this.post("listen");
      if (this.wantPlaying && !this.blocked) this.post("play");
    }
    this.update(update);
  }

  update(change) {
    const { ready, ended, ...fields } = change;
    if (ready) this.embedReady = true;
    const renamed = Boolean(fields.title) && fields.title !== this.state.title;
    const toggled = fields.playing !== undefined && fields.playing !== this.state.playing;
    if (fields.title && this.queue.current && !this.queue.current.title) this.queue.current.title = fields.title;
    Object.assign(this.state, fields);
    if (fields.playing) { this.blocked = false; clearTimeout(this.autoplayTimer); }
    if (ended) {
      this.state.playing = false;
      if (this.queue.next()) { this.load({ autoplay: true }); return; }
    }
    const now = Date.now();
    if (!this.state.playing || now - this.lastSave > SAVE_EVERY_MS) { this.lastSave = now; this.save(); }
    if (renamed || toggled) this.render();
    else this.renderStatus();
  }

  play() {
    this.wantPlaying = true;
    if (this.media) {
      const started = this.media.play();
      // Autoplay refused (no user gesture yet): "click to play"
      if (started && started.catch) started.catch(() => { this.blocked = true; this.state.playing = false; this.render(); });
    } else {
      this.post("play");
    }
    this.state.playing = true;
    this.renderStatus();
  }

  pause() {
    this.wantPlaying = false;
    if (this.media) this.media.pause();
    else this.post("pause");
    this.state.playing = false;
    this.save();
    this.renderStatus();
  }

  seek(seconds) {
    if (this.media) this.media.currentTime = seconds;
    else this.post("seek", seconds);
    this.state.position = seconds;
    this.renderStatus();
  }

  setVolume(volume) {
    this.state.volume = volume;
    if (this.media) { this.media.volume = volume / 100; this.media.muted = false; }
    else { this.post("volume", volume); if (this.state.muted) this.post("unmute", volume); }
    this.state.muted = false;
    this.save();
    this.renderStatus();
  }

  setMuted(muted) {
    this.state.muted = muted;
    if (this.media) this.media.muted = muted;
    else this.post(muted ? "mute" : "unmute", this.state.volume);
    this.save();
    this.renderStatus();
  }

  /** The user clicked the "click to play" overlay: a gesture, so the browser lets the sound start. */
  clickToPlay() {
    this.gesture = true;
    this.blocked = false;
    const item = this.queue.current;
    if (this.frame && item && !this.embedReady) {
      // Reload the embed with autoplay on: a click inside the page counts for the iframe that is created now
      this.load({ autoplay: true, start: this.state.position || 0 });
      return;
    }
    this.play();
    this.render();
  }

  teardown() {
    clearTimeout(this.autoplayTimer);
    if (this.media) { this.media.pause(); this.media.removeAttribute("src"); this.media.remove(); }
    if (this.frame) this.frame.remove();
    this.media = null;
    this.frame = null;
  }

  close() {
    this.teardown();
    this.queue.clear();
    this.state.playing = false;
    this.showingQueue = false;
    this.save();
    if (this.root) this.root.hidden = true;
    globalThis.document?.body?.classList?.remove("media-open");
  }

  // ------------------------------------------------------------ persistence
  save() {
    if (!this.queue.current) {
      try { storage()?.removeItem(STORAGE_KEY); } catch (_) { /* storage blocked */ }
      return;
    }
    writeJson(STORAGE_KEY, {
      items: this.queue.items, index: this.queue.index, position: this.state.position || 0,
      volume: this.state.volume, muted: this.state.muted, collapsed: this.collapsed,
    });
  }

  /** After a reload: the last player comes back paused, at its position, with "click to play". */
  restore() {
    const saved = readJson(STORAGE_KEY, null);
    if (!saved || !Array.isArray(saved.items) || !saved.items.length) return false;
    this.queue = new MediaQueue(saved.items, saved.index || 0);
    if (!this.queue.current) return false;
    this.state.volume = resolveVolume(String(saved.volume ?? VOLUME_DEFAULT), VOLUME_DEFAULT);
    this.state.muted = Boolean(saved.muted);
    this.collapsed = Boolean(saved.collapsed);
    this.load({ autoplay: false, start: Number(saved.position) || 0 });
    return true;
  }

  // ------------------------------------------------------------ DOM
  ensureDom() {
    if (!this.root) this.root = globalThis.document?.getElementById("media-panel") || null;
    if (!this.root || this.stage) return;
    const button = (name, label, onclick) => el("button.icon-button.media-button", { title: label, "aria-label": label, onclick },
      [icon(PLAYER_ICONS[name])]);
    this.titleNode = el("strong.media-title");
    this.subtitleNode = el("small.media-subtitle.muted");
    this.collapseButton = button("collapse", t("Collapse the player"), () => this.toggleCollapsed());
    this.queueButton = button("queue", t("Queue"), () => { this.showingQueue = !this.showingQueue; this.render(); });
    this.overlay = el("button.media-overlay", { onclick: () => this.clickToPlay() },
      [icon(PLAYER_ICONS.play), el("span", { text: t("Click to play") })]);
    this.stage = el("div.media-stage", {}, [this.overlay]);
    this.playButton = button("play", t("Play"), () => (this.state.playing ? this.pause() : (this.blocked ? this.clickToPlay() : this.play())));
    this.muteButton = button("volume", t("Mute"), () => this.setMuted(!this.state.muted));
    this.timeNode = el("span.media-time", { text: "--:--" });
    this.seekBar = el("input.media-seek", { type: "range", min: 0, max: 100, step: 1, value: 0, "aria-label": t("Position") });
    this.seekBar.addEventListener("change", () => this.seek(Number(this.seekBar.value)));
    this.volumeBar = el("input.media-volume", { type: "range", min: 0, max: 100, step: 5, value: this.state.volume ?? VOLUME_DEFAULT, "aria-label": t("Volume") });
    this.volumeBar.addEventListener("input", () => this.setVolume(Number(this.volumeBar.value)));
    this.queueList = el("ol.media-queue");
    this.root.replaceChildren(
      el("div.media-header", {}, [
        el("div.media-heading", {}, [this.titleNode, this.subtitleNode]),
        this.queueButton, this.collapseButton,
        button("close", t("Close the player"), () => this.close()),
      ]),
      this.stage,
      el("div.media-controls", {}, [
        button("previous", t("Previous"), () => this.command("previous")), this.playButton,
        button("next", t("Next"), () => this.command("next")),
        this.timeNode, this.seekBar, this.muteButton, this.volumeBar,
      ]),
      this.queueList,
    );
  }

  toggleCollapsed() {
    this.collapsed = !this.collapsed;
    this.save();
    this.render();
  }

  render() {
    if (!this.root || !this.stage) return;
    const item = this.queue.current;
    this.root.hidden = !item;
    globalThis.document?.body?.classList?.toggle("media-open", Boolean(item) && !this.collapsed);
    if (!item) return;
    this.root.classList.toggle("collapsed", this.collapsed);
    this.root.classList.toggle("audio-only", item.provider === "audio");
    this.collapseButton.replaceChildren(icon(this.collapsed ? PLAYER_ICONS.expand : PLAYER_ICONS.collapse));
    this.collapseButton.title = this.collapsed ? t("Expand the player") : t("Collapse the player");
    this.titleNode.textContent = this.state.title || item.title || t("Media player");
    this.titleNode.title = item.local ? item.title : item.source_url;
    this.subtitleNode.textContent = [item.subtitle, this.queue.length > 1 ? t("{index} of {count}", { index: this.queue.index + 1, count: this.queue.length }) : ""]
      .filter(Boolean).join(" · ");
    this.overlay.hidden = !this.blocked;
    this.queueButton.hidden = this.queue.length < 2;
    this.queueList.hidden = !this.showingQueue || this.queue.length < 2;
    this.queueList.replaceChildren(...this.queue.items.map((entry, index) => el(`li${index === this.queue.index ? ".current" : ""}`, {}, [
      el("button", { text: entry.title || entry.source_url, onclick: () => { if (this.queue.jump(index)) this.load({ autoplay: true }); } }),
    ])));
    this.renderStatus();
  }

  renderStatus() {
    if (!this.stage) return;
    const { position, duration, playing, muted, volume } = this.state;
    this.playButton.replaceChildren(icon(playing ? PLAYER_ICONS.pause : PLAYER_ICONS.play));
    this.playButton.title = playing ? t("Pause") : t("Play");
    this.playButton.setAttribute("aria-label", this.playButton.title);     // the accessible name follows the state too
    this.muteButton.replaceChildren(icon(muted ? PLAYER_ICONS.muted : PLAYER_ICONS.volume));
    this.muteButton.title = muted ? t("Unmute") : t("Mute");
    this.muteButton.setAttribute("aria-label", this.muteButton.title);
    this.timeNode.textContent = `${formatTime(position)} / ${formatTime(duration)}`;
    this.seekBar.hidden = !duration;
    if (duration) {
      this.seekBar.max = String(Math.floor(duration));
      if (globalThis.document?.activeElement !== this.seekBar) this.seekBar.value = String(Math.floor(position || 0));
    }
    if (globalThis.document?.activeElement !== this.volumeBar) this.volumeBar.value = String(muted ? 0 : (volume ?? VOLUME_DEFAULT));
  }
}
