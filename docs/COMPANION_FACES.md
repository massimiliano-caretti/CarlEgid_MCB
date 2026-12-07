# Companion face: CarlEgid's animated photograph

The companion window shows CarlEgid's own animated photograph / 3D head, moved by the cue of its words, and reads
aloud with CarlEgid's voice. While its photograph is missing, the configured photograph (`photo`) is shown instead,
as before: nothing fails.

Lip-sync from the audio with visemes (the jaw and lips from the phonemes, `integrations.avatar_photo.visemes`),
blinking, breathing, idle head motion, gaze (ahead, pointer, the speaker's face through the webcam) and the 3D head
button when the face has a 3D head. The VS Code client shows no face and reads nothing aloud, so nothing changes
there.

## How the face is kept

1. The companion window asks `GET /api/avatar-photo`. The engine (`engine/integrations/avatar_faces.py`) loads the
   photograph into CarlEgid's private avatar instance (`load_image`) and the matching 3D head (`load_avatar_3d`,
   read-only). The reply says `who` and whether that face has its own 3D head; the window's title becomes
   "CarlEgid".
2. Every expression request (`POST /api/avatar-photo/expression`, every 30 s and at each change) checks the face
   again, so a restarted avatar app or another client is corrected. The face follows the cue of the words he says
   (`companion_mood.js`: happy, sad, surprised, thoughtful), mild and held 8 s.
3. `POST /api/speech/synthesize` reads with CarlEgid's voice (`engine/assistant/speech/answering_voice.py`). A Kokoro
   voice tells its phonemes' timings, so the lips get visemes.

### Why one instance

Measured on 2026-11-16 (a test avatar instance beside the live one, key banks cached): switching the portrait takes
0.5-1.8 s and the 3D head 0.1-0.4 s; one instance holding two portraits idles at ~1 % CPU and ~540 MB RSS, against
~310 MB for one alone. A second instance would add its own start (~8 s), ~310 MB, idle loop and webcam for a face
that is never shown at the same time. The only one-off cost: the avatar app builds the key bank of a new portrait in
the background the first time it is loaded (about 15 minutes of niced CPU here), then keeps it on disk by the photo's
content (a regenerated photo is a new portrait).

## Settings

| Key | Default | Meaning |
|---|---|---|
| `integrations.avatar_photo.carlegid_photo` | `~/facce di CarlEgid/1_frontale.png` | CarlEgid's frontal head-and-shoulders photo. Missing: the configured photograph stays, as before |
| `integrations.avatar_photo.carlegid_head_3d` | `""` | its saved 3D head; `""` = `<storage_dir>/carlegid_head.npz` when built |
| `speech.carlegid_voice` | `nicola` | its voice (Kokoro `im_nicola`, Italian, male); `""` = the reading voice as before |
| `speech.carlegid_voice_fallback` | `riccardo` | used when `carlegid_voice` is not installed (Piper `it_IT-riccardo-x_low`) |

The avatar's other keys stay as they are (`photo`, `head_3d`, `mode`, `gaze`, `visemes`...). CarlEgid's face needs
`photo` to be set: without it the avatar app's own sample portrait could not come back.

## Its 3D head

Put its views in its folder with these file names (`1_frontale`, `2_tre_quarti_sinistra`, `3_tre_quarti_destra`,
`4_profilo_sinistro`, `5_profilo_destro`, `6_dal_basso_mento_alzato`, `7_da_dietro`, `8_dall_alto`, `.png`), then,
while nobody uses CarlEgid:

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/dev/build_carlegid_head.py --views "~/facce di CarlEgid"

It builds in its own process with a temporary 3D folder (the saved head the instance restores is never touched),
needs at least three views (`--min-views`), keeps any previous head beside the new one, and the engine loads it the
next time its face is shown.
