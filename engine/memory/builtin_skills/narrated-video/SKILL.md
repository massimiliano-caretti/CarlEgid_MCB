---
name: narrated-video
description: "Makes a narrated video: script, voice, pictures or clips for every sentence, music, subtitles, final assembly and check. Use when the user wants an explainer, promotional or documentary video with a speaking voice."
when_to_use: "The user wants an explainer, promotional or documentary video with a speaking voice."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    make an explainer video with a voice-over
    create a promo video with music and narration
    fai un documentario breve con una voce che racconta
    video di presentazione parlato con immagini
    Prepara un video di un minuto e mezzo con immagini e voce narrante che spiega come nasce un vulcano
    Make a two minute video about our village with pictures, a narrator and captions
---

# Narrated video

Not for: subtitles or dubbing of an existing video (skill subtitle-translate-video), a clip without a voice
(generate_video), a 3D scene (skill 3d-scene).

1. Script first: 130-140 spoken words are one minute. First sentence = why watch; one idea per sentence; last sentence =
   what to remember or do. Facts and numbers only from the user or from sources you read. Longer than one minute: show
   the script and wait for the user's yes, because the pictures take long.
2. Table of scenes: sentence, what is seen, seconds. One picture every 4-8 seconds, never a text to read that differs
   from the voice.
3. Voice: `text_to_audio`, one file per scene, wav. Its real length decides the scene's length: read it with
   `audio_file` (info). Spell out abbreviations and numbers that the voice would misread.
4. Pictures: `generate_image` in one common style (the same style words in every prompt), or the user's own photos.
   Look at each one with `analyze_image`; make again the ones with wrong subjects or strange writing. A clip with
   `generate_video` only for the one or two scenes that need movement.
5. Assembly with ffmpeg through `run_shell`: every picture shown for its voice file's length plus 0.3 s, a slow zoom,
   short fades, 1920x1080, 30 frames per second, H.264 and AAC.
6. Music, if wanted: `add_audio_to_video` with the original audio kept, or a user's file, at least 15 dB under the voice.
7. `subtitles` (transcribe on the final video), then correct names against the script.
8. Check the result with `analyze_video`: the voice is complete, pictures match the sentences, the last word is not cut.

Done when: the final file was checked after the last assembly, and the answer gives its length, its place, and which
pictures are generated.

A tool named here that is not in your list: `find_tools` with its name.
