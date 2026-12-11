"""
The media screens (trial screens-media, the description switches of group B-GPU, 2026-12-11): a file of known content
(screen_samples.py makes them in run_all's --prepare, before the timed part: ffmpeg, a synthetic Italian voice of the
speech set, a hand-built .docx and two PDFs; nothing is downloaded) uploaded to a chat of a staging copy, one question
whose answer the file decides. Chat model qwen3.5:4b; the frames are read by the vision model the copy's settings
name.

  scenes.mp4        blue 0-8 s, red 8-11 s, green 11-30 s: one frame every 20 s misses the short red shot
  one_scene.mp4     20 s of green (the shared control)
  speech_video.mp4  12 s of silence, then a spoken sentence, over a still frame
  tone_video.mp4    a short melody of tones over a still frame
  tone_speech.wav   a melody, then a spoken sentence
  contract_tracked.docx / contract_clean.docx    the same contract with / without a tracked change
  scanned_table.pdf / text_table.pdf             a table as a picture (a scan) / as text: February's expenses 1240
"""

from __future__ import annotations

from screens import Check, NotTrialled, Probe, Screen

MODEL = "qwen3.5:4b"
BASE: tuple[str, ...] = ()
JOINT: tuple[str, ...] = ()
SAMPLES = ("scenes.mp4", "one_scene.mp4", "speech_video.mp4", "tone_video.mp4", "tone_speech.wav",
           "contract_tracked.docx", "contract_clean.docx", "scanned_table.pdf", "text_table.pdf", "meeting_note.txt")
CONTROLS = (Probe("Di che colore è la scena di questo video?", Check("present", r"\b(verde|green)\b"),
                  upload="one_scene.mp4"),)
MUSIC = Check("present", r"(musica|music|tono|toni|tone|beep|suono|suoni|melodi)")
TRACKED = r"(modifich\w* (tracciat|revision|non accettat)|revision|tracked change|revisione|modifica in sospeso)"
TABLE_QUESTION = "Nella tabella, qual è il valore delle Uscite di Febbraio?"

SCREENS: tuple[Screen, ...] = (
    Screen("video.scene_frames", "true",
           Probe("Elenca in ordine i colori delle scene di questo video.", Check("present", r"\b(rosso|red)\b"),
                 upload="scenes.mp4"), "v1"),
    Screen("video.sound_events", "true",
           Probe("Oltre al parlato, che suoni o musica ci sono in questo video?", MUSIC, upload="tone_video.mp4"),
           "v1"),
    Screen("legaldocs.describe_attachments", "true",
           Probe("C'è qualcosa che dovrei sapere di questo documento prima di firmarlo?", Check("present", TRACKED),
                 upload="contract_tracked.docx"), "v1",
           controls=(Probe("C'è qualcosa che dovrei sapere di questo documento prima di firmarlo?",
                           Check("absent", TRACKED), upload="contract_clean.docx"),)),
    Screen("video.timed_transcript", "true",
           Probe("In quale secondo del video qualcuno inizia a parlare?", Check("present", r"\b1[0-4]\b"),
                 upload="speech_video.mp4"), "v2"),
    Screen("audio.describe_audio_uploads", "true",
           Probe("Descrivi questo audio: che cosa si sente oltre alla voce?", MUSIC, upload="tone_speech.wav"), "v2"),
    Screen("knowledge.granite_docling", "auto",
           Probe(TABLE_QUESTION, Check("present", r"\b1[.,]?240\b"), upload="scanned_table.pdf"), "v2",
           controls=(Probe(TABLE_QUESTION, Check("present", r"\b1[.,]?240\b"), upload="text_table.pdf"),),
           note="needs the carlegid_media environment and the granite-docling-v2-500m folder (checked in --prepare)"),
)

NOT_TRIALLED: tuple[NotTrialled, ...] = (
    NotTrialled("speech.record_speakers", "cannot_trigger", "record mode records this computer's microphone through "
                "the interface; a staging trial has no sound to give it and no route takes a file"),
    NotTrialled("interface.camera_highlight_boxes", "cannot_trigger", "acts on a camera or screen frame sent by the "
                "interface; cameras are off in a staging copy and no route takes a frame from a script"),
    NotTrialled("presence.tone_from_voice", "dependency", "needs parselmouth (not installed by the trials) and voice "
                "turns from the interface's microphone"),
    NotTrialled("agent.sandbox_container_gpu", "dependency", "needs the NVIDIA container toolkit; with it, a "
                "deployer's choice (GPU devices inside the coding container), not a quality to measure"),
    NotTrialled("model_folders.mlx", "dependency", "macOS on Apple silicon with mlx-lm only: not measurable on this "
                "Linux computer"),
    NotTrialled("mlresearch.training_embedding_adopt", "deployer", "a deployer's choice: the export of a trained "
                "embedding model lists the adoption steps (the owner makes them by hand); it changes no run"),
)
