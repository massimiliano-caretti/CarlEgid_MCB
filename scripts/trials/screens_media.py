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
  object_photo.png  a drawn red box on a plain white ground (the photo-to-3D screen)
"""

from __future__ import annotations

from screens import Check, NotTrialled, Probe, Screen

MODEL = "qwen3.5:4b"
# the "cameras" feature kept in every copy (staging turns it off; its routes act only on request): the camera
# screen's frames go through its route without a copy of its own
BASE = ("features.disabled=[channels, automations, desktop, home, browser, backends]",)
JOINT: tuple[str, ...] = ()
SAMPLES = ("scenes.mp4", "one_scene.mp4", "speech_video.mp4", "tone_video.mp4", "tone_speech.wav",
           "contract_tracked.docx", "contract_clean.docx", "scanned_table.pdf", "text_table.pdf", "meeting_note.txt",
           "boxes_frame.jpg", "two_voices.wav", "object_photo.png")
# synthetic triggers (screen_triggers.py): a frame through the camera route, two synthetic voices through the
# record-mode routes
WHERE = "Dove si trova il quadrato rosso?"             # a locate question (\bdove si trova): "Dov'è" is not one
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
    Screen("interface.camera_highlight_boxes", "true",
           Probe(WHERE, Check("metric", "box_hit"), upload="boxes_frame.jpg", prime="boxes"), "v2",
           note="the interface's own rule, replayed: boxes asked only when the setting is on and "
                                  "the question is a locate one; box_hit = a box holds the red square's centre"),
    Screen("speech.record_speakers", "true",
           Probe("", Check("metric", "speakers"), upload="two_voices.wav", prime="record"), "v2",
           note="two synthetic voices in one WAV through /api/record (start, chunk, stop); without a diarization "
                "backend (sherpa-onnx or pyannote, not installed by the trials) the run says so: not_measured"),
    Screen("scene3d.object_code", "true",
           Probe("Fammi un video 3D di 2 secondi, qualità preview, di un idrante rosso in uno studio.",
                 Check("all", (Check("tool", "create_3d_scene"), Check("status", r"Blender code|codice Blender")))),
           "v2", off_copy="m3d-off", requires=("scene3d.enabled=true",),
           note="TODO_LIST OBJ-1: a thing the object library lacks (a fire hydrant) is built from Blender code the "
                "model writes; both arms render a 2 s preview video (minutes of GPU), the on arm also writes and "
                "checks the object's code (its status line); the object's size and look are read off the answer's "
                "note by hand"),
    Screen("model3d.photo_to_3d", "true",
           Probe("Ricostruisci un modello 3D da questa foto: create_3d_model con l'argomento photo uguale al file "
                 "allegato.", Check("all", (Check("tool", "create_3d_model"),
                                           Check("status", r"3D model from the photograph|modello 3D dalla foto")))),
           "v2",
           note="TODO_LIST OBJ-3: TripoSR (about 15 s and 2 GB of VRAM) through the likeness guard; the photo argument "
                "is not in the tool's schema (a schema change waits for the owner's OK), so the probe names it; the off "
                "arm is refused with the switch's reason. Needs <models_dir>/TripoSR and the carlegid_media "
                "environment; the GLB's mark (route photo) and its look are read by hand"),
)

NOT_TRIALLED: tuple[NotTrialled, ...] = (
    NotTrialled("presence.tone_from_voice", "dependency", "needs parselmouth (not installed by the trials) and voice "
                "turns from the interface's microphone"),
    NotTrialled("agent.sandbox_container_gpu", "dependency", "needs the NVIDIA container toolkit; with it, a "
                "deployer's choice (GPU devices inside the coding container), not a quality to measure"),
    NotTrialled("model_folders.mlx", "dependency", "macOS on Apple silicon with mlx-lm only: not measurable on this "
                "Linux computer"),
    NotTrialled("mlresearch.training_embedding_adopt", "deployer", "a deployer's choice: the export of a trained "
                "embedding model lists the adoption steps (the owner makes them by hand); it changes no run"),
)
