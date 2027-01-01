---
name: audiobook-podcast
description: "Turns a text into an audiobook or a podcast with one or more voices, chapters, pauses, music and an even volume. Use when the user wants a text read aloud and saved as an audio file, a podcast, or a dialogue between voices."
when_to_use: "The user wants a text read aloud and saved as an audio file, a podcast, or a dialogue between voices."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    turn this text into an audiobook
    make a podcast episode from these notes
    leggi questo capitolo e salvalo come file audio
    crea un dialogo audio tra due persone sul tema
    Prendi il testo della novella nel file e registralo come audiolibro, capitolo per capitolo
    Turn the notes in this file into a five minute podcast with two hosts
---

# Audiobook or podcast

Not for: hearing your answers aloud (speak_replies), a song (generate_music).

1. Read the whole text (`read_file`, or `read_document`). Audiobook: the words stay the author's. Podcast: write a script
   from the source: opening, 3-5 points as a conversation, closing; invent no fact and no guest.
2. Prepare the text for the ear, in a copy: numbers, dates, abbreviations and symbols in words; page numbers, notes and
   links removed; tables told in a sentence; foreign names as they sound.
3. Voices: one for a narrator, two clearly different ones for a dialogue. `text_to_audio` has the standard voices;
   `speak_with_voice` only with a voice the user saved. Never imitate a real person.
4. Try the first 20-30 seconds and listen for wrong words by transcribing them (`transcribe_audio`): fix the
   pronunciation in the text before making the rest.
5. Make one wav per paragraph or line, numbered (001, 002...), so one mistake costs one file.
6. Join with ffmpeg (`run_shell`): 0.4 s between sentences of different speakers, 0.8 s between paragraphs, 2 s between
   chapters; loudness -16 LUFS for a podcast, -19 for an audiobook; mp3 128 kbps mono or better.
7. Long text: one file per chapter, plus tags (title, author, track) with `audio_file` (edit_tags).
8. Check: transcribe a piece from the start, the middle and the end, and compare it with the text; the total length is
   about words / 150 minutes.

A text under copyright that the user does not own: fine for their own listening, say it is not for publishing.

Done when: every chapter exists, the three pieces match, and the answer gives the files with their lengths.

A tool named here that is not in your list: `find_tools` with its name.
