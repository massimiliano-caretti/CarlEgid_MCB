---
name: subtitle-translate-video
description: "Adds subtitles to an existing video or audio, translates them and, if asked, dubs it with a new voice in sync. Use when the user wants subtitles, a translation or the dubbing of an existing video or recording."
when_to_use: "The user wants subtitles, a translation or the dubbing of an existing video or recording."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    add subtitles to this video
    dub this clip into Italian
    traduci il parlato di questo filmato
    crea i sottotitoli per la mia registrazione
    Traduci i sottotitoli del file srt dal francese all'italiano senza cambiare i tempi
    This video is in German: write the subtitles in English and save them as an srt file
---

# Subtitles, translation, dubbing

Not for: a new video with a voice (skill narrated-video), the minutes of a meeting (skill meeting-minutes).

1. The original is never overwritten. Look at the file first: length, language, number of voices.
2. `subtitles` action transcribe on the file, `quality` accurate when it is under half an hour. Read the result: correct
   names, numbers and technical words from the context; what cannot be heard becomes [inaudible], never a guess.
3. Translation: translate sentence by sentence with the ones around it in view, not cue by cue; keep every cue's times
   and number. Say it the way people speak, shorter than the original if needed. Names, brands and titles stay.
4. Readable cues: at most 2 lines of 42 characters, 1 to 7 seconds, about 17 characters per second. Too long: shorten
   the words or `split`; too short: `merge`.
5. `subtitles` action validate, and fix everything it reports. Out of sync: `shift` when it is constant, `retime` when it
   grows.
6. Deliver the .srt. On the picture only if asked: ffmpeg with `run_shell`, burnt in or as a separate track, into a
   new file.
7. Dubbing: one audio per cue with `text_to_audio`; a sentence that is too long gets fewer words first, then at most 10%
   more speed. Place each at its cue's start; keep the original sound low underneath, or only its background
   (`separate_audio`). Never copy the voice of a real person without their agreement.
8. Check: compare three points (start, middle, end) between sound and text; the last cue ends before the file does.

Done when: validate reports nothing, the three points match, and the answer lists the doubtful passages with their time.

A tool named here that is not in your list: `find_tools` with its name.
