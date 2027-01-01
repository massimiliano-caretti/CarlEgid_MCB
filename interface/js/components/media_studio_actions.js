// @ts-check
/**
 * The Media studio's actions (UNS-11), as data: each tab's actions, the fields of each and the engine operation the
 * filled form calls (engine/api/media_studio/operations.py: one operation = one chat tool and its action). Only
 * what an operation lists reaches its tool; the tool checks the rest.
 *
 *   field kinds   text, textarea, number, select, checkbox, file (kind: audio / video / image / any), voice,
 *                 language; `when(values)` shows a field only for some choices
 *   submit(values) -> {operation, args, files}   files: {field: file id of the studio chat}
 *   ops           the operations an action may call (their readiness decides what the form says)
 */

import { mark } from "../i18n/index.js";

export const TABS = [
  { id: "audio", label: mark("Audio") },
  { id: "translate", label: mark("Translate") },
  { id: "video", label: mark("Video") },
];

export const LANGUAGES = ["it", "en", "fr", "es", "de", "pt", "ru", "zh", "ja", "nl", "pl", "ro", "el", "tr", "ar", "uk"];
const AUDIO_FORMATS = ["mp3", "wav", "flac", "ogg", "opus", "m4a", "aiff"];
const EDIT_FORMATS = ["", "wav", "flac", "mp3", "m4a", "ogg", "opus", "aiff"];
const PLATFORMS = ["", "spotify", "youtube", "apple_music", "amazon_music", "tidal", "deezer", "soundcloud", "podcast",
  "ebu_r128"];
const SOUNDTRACKS = [["none", mark("No soundtrack")], ["music", mark("Music")], ["ambience", mark("Ambience")],
  ["narration", mark("Narration")]];
const QUALITY = { name: "quality", kind: "select", label: mark("Recognition"),
  options: [["fast", mark("Fast")], ["accurate", mark("Accurate (slower)")]] };
const SOURCE = { name: "file", kind: "file", accept: "audio", label: mark("Recording"), required: true };
const narration = (values) => values.audio === "narration";
const withAudio = (values) => values.audio && values.audio !== "none";

/** The values of the named fields, without the empty ones. */
function pick(values, ...names) {
  return Object.fromEntries(names.filter((name) => values[name] !== "" && values[name] !== undefined && values[name] !== null)
    .map((name) => [name, values[name]]));
}

const one = (values, name = "file") => (values[name] ? { [name]: values[name] } : {});

export const ACTIONS = {
  audio: [
    { id: "speak", label: mark("Speak"), hint: mark("Text read aloud into an audio file, with a standard voice or a voice you saved."),
      ops: ["speak", "speak_voice"],
      fields: [
        { name: "text", kind: "textarea", label: mark("Text"), required: true, rows: 6 },
        { name: "voice", kind: "voice", label: mark("Voice") },
        { name: "language", kind: "language", label: mark("Language"), when: (v) => String(v.voice || "").startsWith("saved:") },
        { name: "expressiveness", kind: "number", label: mark("Expressiveness (0-1)"), min: 0, max: 1, step: 0.1, value: 0.5,
          when: (v) => String(v.voice || "").startsWith("saved:") },
        { name: "format", kind: "select", label: mark("Format"), options: ["mp3", "wav", "ogg"] },
      ],
      submit: (v) => (String(v.voice || "").startsWith("saved:")
        ? { operation: "speak_voice", args: { ...pick(v, "text", "language", "expressiveness"), voice: v.voice.slice(6),
          format: v.format === "ogg" ? "mp3" : v.format }, files: {} }
        : { operation: "speak", args: pick(v, "text", "voice", "format"), files: {} }) },
    { id: "clone", label: mark("Clone a voice"), ops: ["clone"],
      hint: mark("5 to 30 seconds of clean speech become a voice you can use in Speak. Only your own voice, or the voice of someone who agreed."),
      fields: [
        { name: "name", kind: "text", label: mark("Voice name"), required: true },
        { name: "sample", kind: "file", accept: "audio", label: mark("Sample"), required: true },
        { name: "consent", kind: "checkbox", label: mark("This is my own voice, or its owner agreed"), required: true },
      ],
      submit: (v) => ({ operation: "clone", args: { name: v.name, consent: Boolean(v.consent) }, files: one(v, "sample") }) },
    { id: "music", label: mark("Music"), ops: ["music"], hint: mark("A new piece from a description of its style, with lyrics or instrumental."),
      fields: [
        { name: "style", kind: "text", label: mark("Style"), required: true, placeholder: mark("e.g. acoustic folk, warm guitar, 90 bpm") },
        { name: "lyrics", kind: "textarea", label: mark("Lyrics ([verse], [chorus]; empty: instrumental)"), rows: 5 },
        { name: "seconds", kind: "number", label: mark("Seconds"), min: 5, max: 240, step: 5, value: 60 },
      ],
      submit: (v) => ({ operation: "music", args: pick(v, "style", "lyrics", "seconds"), files: {} }) },
    { id: "transcribe", label: mark("Transcribe"), ops: ["transcribe", "subtitles"],
      hint: mark("Speech of a recording or a video to text, or to timed subtitles."),
      fields: [
        { ...SOURCE, accept: "media" },
        { name: "output", kind: "select", label: mark("Result"),
          options: [["text", mark("Plain text")], ["srt", "SRT"], ["vtt", "WebVTT"]] },
        { name: "language", kind: "language", label: mark("Language"), auto: true },
        QUALITY,
      ],
      submit: (v) => (v.output === "srt" || v.output === "vtt"
        ? { operation: "subtitles", args: { format: v.output, ...pick(v, "language", "quality") }, files: one(v) }
        : { operation: "transcribe", args: pick(v, "language", "quality"), files: one(v) }) },
    { id: "edit", label: mark("Edit"), ops: ["edit_trim", "edit_clean", "edit_loudness", "edit_tags", "waveform", "spectrogram"],
      hint: mark("A new file from a recording: the original is never changed."),
      fields: [
        SOURCE,
        { name: "mode", kind: "select", label: mark("What to do"), options: [
          ["edit_trim", mark("Cut, speed and key")], ["edit_clean", mark("Clean up")], ["edit_loudness", mark("Loudness")],
          ["edit_tags", mark("Tags")], ["waveform", mark("Waveform picture")], ["spectrogram", mark("Spectrogram picture")]] },
        { name: "start", kind: "number", label: mark("From (s)"), min: 0, step: 0.1, when: (v) => v.mode === "edit_trim" },
        { name: "end", kind: "number", label: mark("To (s)"), min: 0, step: 0.1, when: (v) => v.mode === "edit_trim" },
        { name: "tempo", kind: "number", label: mark("Speed (1 = as it is)"), min: 0.25, max: 4, step: 0.05, value: 1,
          when: (v) => v.mode === "edit_trim" },
        { name: "semitones", kind: "number", label: mark("Key (semitones)"), min: -24, max: 24, step: 1, value: 0,
          when: (v) => v.mode === "edit_trim" },
        { name: "denoise", kind: "select", label: mark("Noise reduction"), when: (v) => v.mode === "edit_clean",
          options: [["", mark("No reduction")], ["light", mark("Light")], ["medium", mark("Medium")], ["strong", mark("Strong")]] },
        { name: "highpass_hz", kind: "number", label: mark("Low cut (Hz)"), min: 10, max: 1000, step: 10, when: (v) => v.mode === "edit_clean" },
        { name: "declick", kind: "checkbox", label: mark("Remove clicks"), when: (v) => v.mode === "edit_clean" },
        { name: "declip", kind: "checkbox", label: mark("Repair clipping"), when: (v) => v.mode === "edit_clean" },
        { name: "platform", kind: "select", label: mark("Loudness for"), options: PLATFORMS,
          when: (v) => v.mode === "edit_loudness" || v.mode === "edit_clean" },
        { name: "lufs", kind: "number", label: mark("Or a target in LUFS"), min: -40, max: -5, step: 0.5,
          when: (v) => v.mode === "edit_loudness" },
        { name: "title", kind: "text", label: mark("Title"), when: (v) => v.mode === "edit_tags" },
        { name: "artist", kind: "text", label: mark("Artist"), when: (v) => v.mode === "edit_tags" },
        { name: "album", kind: "text", label: mark("Album"), when: (v) => v.mode === "edit_tags" },
        { name: "date", kind: "text", label: mark("Year"), when: (v) => v.mode === "edit_tags" },
        { name: "genre", kind: "text", label: mark("Genre"), when: (v) => v.mode === "edit_tags" },
        { name: "format", kind: "select", label: mark("Format"), options: EDIT_FORMATS,
          when: (v) => ["edit_trim", "edit_clean", "edit_loudness"].includes(v.mode) },
      ],
      submit: (v) => {
        const mode = v.mode || "edit_trim";
        const files = one(v);
        if (mode === "edit_trim") return { operation: mode, args: pick(v, "start", "end", "tempo", "semitones", "format"), files };
        if (mode === "edit_clean") return { operation: mode, files, args: { ...pick(v, "platform", "format"),
          options: pick({ ...v, declick: v.declick || "", declip: v.declip || "" }, "denoise", "highpass_hz", "declick", "declip") } };
        if (mode === "edit_loudness") return { operation: mode, args: pick(v, "platform", "lufs", "format"), files };
        if (mode === "edit_tags") return { operation: mode, args: { tags: pick(v, "title", "artist", "album", "date", "genre") }, files };
        return { operation: mode, args: {}, files };
      } },
    { id: "separate", label: mark("Separate"), ops: ["separate_stems", "separate_karaoke"],
      hint: mark("A song split into its parts on this computer. The models' licence is unclear: personal, non-commercial use only."),
      fields: [
        SOURCE,
        { name: "mode", kind: "select", label: mark("Parts"), options: [["separate_karaoke", mark("Vocals and the backing track")],
          ["separate_stems", mark("Vocals, drums, bass and other")]] },
        { name: "quality", kind: "select", label: mark("Quality"), options: [["", mark("Automatic (best on the GPU)")],
          ["fast", mark("Fast")], ["best", mark("Accurate (slower)")]] },
      ],
      submit: (v) => ({ operation: v.mode || "separate_karaoke", args: pick(v, "quality"), files: one(v) }) },
    { id: "convert", label: mark("Convert"), ops: ["convert"], hint: mark("Another format, a part of it, or the sound of a video."),
      fields: [
        { ...SOURCE, accept: "media" },
        { name: "format", kind: "select", label: mark("Format"), options: AUDIO_FORMATS },
        { name: "bitrate_kbps", kind: "number", label: mark("Bit rate (kbit/s, empty: automatic)"), min: 8, max: 512, step: 8 },
        { name: "start", kind: "number", label: mark("From (s)"), min: 0, step: 0.1 },
        { name: "end", kind: "number", label: mark("To (s)"), min: 0, step: 0.1 },
        { name: "normalize", kind: "checkbox", label: mark("Even out the loudness") },
      ],
      submit: (v) => ({ operation: "convert", args: pick({ ...v, normalize: v.normalize || "" }, "format", "bitrate_kbps", "start", "end", "normalize"),
        files: one(v) }) },
  ],
  translate: [
    { id: "translate_text", label: mark("Text"), ops: ["translate_text"],
      hint: mark("Draft translations on this computer, paragraph by paragraph: read them before you use them."),
      fields: [
        { name: "text", kind: "textarea", label: mark("Text"), required: true, rows: 8 },
        { name: "source_language", kind: "language", label: mark("From"), required: true },
        { name: "target_language", kind: "language", label: mark("To"), required: true },
        { name: "engine", kind: "select", label: mark("Engine"), options: [["", mark("Automatic")], ["argos", "Argos Translate"], ["opus_mt", "OPUS-MT"]] },
      ],
      submit: (v) => ({ operation: "translate_text", args: pick(v, "text", "source_language", "target_language", "engine"), files: {} }) },
    { id: "translate_file", label: mark("File"), ops: ["translate_file"],
      hint: mark("A translation or localisation file (PO, XLIFF, JSON, subtitles...): a new copy with the drafts marked."),
      fields: [
        { name: "file", kind: "file", accept: "any", label: mark("File"), required: true },
        { name: "source_language", kind: "language", label: mark("From") },
        { name: "target_language", kind: "language", label: mark("To"), required: true },
        { name: "engine", kind: "select", label: mark("Engine"), options: [["", mark("Automatic")], ["argos", "Argos Translate"], ["opus_mt", "OPUS-MT"]] },
      ],
      submit: (v) => ({ operation: "translate_file", args: pick(v, "source_language", "target_language", "engine"), files: one(v) }) },
  ],
  video: [
    { id: "video_generate", label: mark("Generate"), ops: ["video_generate"],
      hint: mark("A short clip from a description in English, optionally animating a picture. Slow: it uses the GPU."),
      fields: [
        { name: "prompt", kind: "textarea", label: mark("Scene and motion (English)"), required: true, rows: 4 },
        { name: "start_image", kind: "file", accept: "image", label: mark("Picture to animate (optional)") },
        { name: "duration_seconds", kind: "number", label: mark("Seconds"), min: 1, max: 30, step: 1 },
        { name: "audio", kind: "select", label: mark("Soundtrack"), options: SOUNDTRACKS },
        { name: "narration_text", kind: "textarea", label: mark("Narration"), rows: 3, when: narration },
        { name: "audio_style", kind: "text", label: mark("Music mood (English)"), when: withAudio },
      ],
      submit: (v) => ({ operation: "video_generate", args: pick(v, "prompt", "duration_seconds", "audio", "narration_text", "audio_style"),
        files: one(v, "start_image") }) },
    { id: "video_extend", label: mark("Extend"), ops: ["video_extend"],
      hint: mark("A video continued from its last frame: each step a new file, the original kept."),
      fields: [
        { name: "file", kind: "file", accept: "video", label: mark("Video"), required: true },
        { name: "prompt", kind: "textarea", label: mark("What happens next (English)"), required: true, rows: 3 },
        { name: "times", kind: "number", label: mark("Steps (1-5)"), min: 1, max: 5, step: 1, value: 1 },
        { name: "audio", kind: "select", label: mark("Soundtrack"), options: SOUNDTRACKS },
        { name: "narration_text", kind: "textarea", label: mark("Narration"), rows: 3, when: narration },
        { name: "audio_style", kind: "text", label: mark("Music mood (English)"), when: withAudio },
      ],
      submit: (v) => ({ operation: "video_extend", args: pick(v, "prompt", "times", "audio", "narration_text", "audio_style"), files: one(v) }) },
    { id: "video_soundtrack", label: mark("Soundtrack"), ops: ["video_soundtrack"],
      hint: mark("Music, ambience or a narration fitted to a video's length: a new file, the video kept."),
      fields: [
        { name: "file", kind: "file", accept: "video", label: mark("Video"), required: true },
        { name: "audio", kind: "select", label: mark("Soundtrack"), options: SOUNDTRACKS.slice(1) },
        { name: "narration_text", kind: "textarea", label: mark("Narration"), rows: 3, when: narration },
        { name: "audio_style", kind: "text", label: mark("Music mood (English)") },
        { name: "keep_original_audio", kind: "checkbox", label: mark("Keep the video's own sound") },
      ],
      submit: (v) => ({ operation: "video_soundtrack", files: one(v),
        args: pick({ ...v, keep_original_audio: v.keep_original_audio || "" }, "audio", "narration_text", "audio_style", "keep_original_audio") }) },
    { id: "video_resize", label: mark("Resolution"), ops: ["video_resize"],
      hint: mark("A copy of a video at another resolution: audio and length unchanged, the original kept."),
      fields: [
        { name: "file", kind: "file", accept: "video", label: mark("Video"), required: true },
        { name: "resolution", kind: "select", label: mark("Resolution"), value: "1080p",
          options: [["480p", "480p"], ["720p", "720p (HD)"], ["1080p", "1080p (Full HD)"], ["1440p", "1440p"], ["2160p", "2160p (4K)"]] },
        { name: "fit", kind: "select", label: mark("Proportions"), options: [["keep", mark("Keep them (no bars)")],
          ["pad", mark("16:9 frame with bars")], ["crop", mark("16:9 frame, edges cut")]] },
      ],
      submit: (v) => ({ operation: "video_resize", args: pick(v, "resolution", "fit"), files: one(v) }) },
    { id: "video_subtitles", label: mark("Subtitles"), ops: ["video_subtitles"], hint: mark("Timed subtitles from the speech of a video."),
      fields: [
        { name: "file", kind: "file", accept: "media", label: mark("Video"), required: true },
        { name: "format", kind: "select", label: mark("Format"), options: [["srt", "SRT"], ["vtt", "WebVTT"]] },
        { name: "language", kind: "language", label: mark("Language"), auto: true },
        QUALITY,
      ],
      submit: (v) => ({ operation: "video_subtitles", args: pick(v, "format", "language", "quality"), files: one(v) }) },
  ],
};

/** The tab and the label of an operation (the results list names each job by its action). */
export function actionOf(operation) {
  for (const [tab, actions] of Object.entries(ACTIONS)) {
    const found = actions.find((action) => action.ops.includes(operation));
    if (found) return { tab, action: found };
  }
  return null;
}
