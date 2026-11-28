# Companion faces: hers and CarlEgid's

The companion window shows who answers:

| Chat bar | Who answers | Face | Voice |
|---|---|---|---|
| **the person's button** green (her self on) | the synthetic person | her animated photograph / 3D head, moved by her own state | her reading voice (or her persona's) |
| **Garr** green (her self off) | plain CarlEgid | CarlEgid's own animated photograph / 3D head, moved by the cue of his words | CarlEgid's male voice |

Everything else is the same for both faces: lip-sync from the audio with visemes (the jaw and lips from the phonemes,
`integrations.avatar_photo.visemes`), blinking, breathing, idle head motion, gaze (ahead, pointer, the speaker's face
through the webcam) and the 3D head button when that face has a 3D head. The VS Code client shows no face and reads
nothing aloud, so nothing changes there.

## How the switch works

1. The person's / Garr buttons change her self (`POST /api/personality`). The companion window learns it from the person's
   button itself (`self_watch.js`: one MutationObserver on that button's `on` class, attached at once or at the
   first click on the row; the button's own 60 s poll is followed too) and, when its window opens, compares it with
   the face it shows.
2. The companion window asks `GET /api/avatar-photo` again. The engine reads the self of the owner's person and
   (`engine/integrations/avatar_faces.py`) loads his or her photograph into **the same** private AvaSynPer instance
   (`load_image`) and the matching 3D head (`load_avatar_3d`, read-only). The reply says `who` and whether that face
   has its own 3D head; the buttons' tooltips follow ("his" / "her"), and the window's title becomes "CarlEgid".
3. Every expression request (`POST /api/avatar-photo/expression`, every 30 s and at each change of state) checks the
   face again, so a restarted AvaSynPer or another client is corrected. Her face comes from her state; his from the
   cue of the words he says (`companion_mood.js`: happy, sad, surprised, thoughtful), mild and held 8 s.
4. `POST /api/speech/synthesize` reads with CarlEgid's voice while the reader's own self is off and the persona has
   no voice of its own (`engine/assistant/speech/answering_voice.py`). A Kokoro voice tells its phonemes' timings,
   so his lips get visemes like hers.

### Why one instance

Measured on 2026-11-16 (a test AvaSynPer beside the live one, key banks cached): switching the portrait takes
0.5-1.8 s and the 3D head 0.1-0.4 s; one instance holding both faces idles at ~1 % CPU and ~540 MB RSS, against
~310 MB for hers alone. A second instance would add its own start (~8 s), ~310 MB, idle loop and webcam for a face
that is never shown at the same time. The only one-off cost: AvaSynPer builds the key bank of a new portrait in the
background the first time it is loaded (about 15 minutes of niced CPU here), then keeps it on disk by the photo's
content (a regenerated photo is a new portrait).

## Settings

| Key | Default | Meaning |
|---|---|---|
| `integrations.avatar_photo.carlegid_photo` | `~/facce di CarlEgid/1_frontale.png` | CarlEgid's frontal head-and-shoulders photo. Missing: her face stays, as before |
| `integrations.avatar_photo.carlegid_head_3d` | `""` | his saved 3D head; `""` = `<storage_dir>/carlegid_head.npz` when built |
| `speech.carlegid_voice` | `nicola` | his voice (Kokoro `im_nicola`, Italian, male); `""` = the reading voice as before |
| `speech.carlegid_voice_fallback` | `riccardo` | used when `carlegid_voice` is not installed (Piper `it_IT-riccardo-x_low`) |

Her own face keeps its keys (`photo`, `head_3d`, `mode`, `gaze`, `visemes`...). CarlEgid's face needs hers to be set
(`photo`): without it AvaSynPer's own sample portrait could not come back.

## His 3D head

Put his views in his folder with her file names (`1_frontale`, `2_tre_quarti_sinistra`, `3_tre_quarti_destra`,
`4_profilo_sinistro`, `5_profilo_destro`, `6_dal_basso_mento_alzato`, `7_da_dietro`, `8_dall_alto`, `.png`), then,
while nobody uses CarlEgid:

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/dev/build_carlegid_head.py --views "~/facce di CarlEgid"

It builds in its own process with a temporary 3D folder (her saved head is never touched), needs at least three views
(`--min-views`), keeps any previous head beside the new one, and the engine loads it the next time his face is shown.
