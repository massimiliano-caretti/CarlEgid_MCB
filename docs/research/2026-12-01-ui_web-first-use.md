# T19: the first real use of seven features in a scripted browser (2026-12-01)

Plan mode, automations, the media player, camera mode, the avatar's window ("companions"), voice with the wake word
and the browser extension had been built and unit-tested, but nobody had used them in a browser end to end. This run
does that first use with no human: a scripted Chromium against a copy of CarlEgid, one scenario per feature.

## Method

`tests/interface/first_use_browser.py` (Playwright, the installed Chromium for Testing `ms-playwright/chromium-1248`,
headless, its own throwaway profile; the owner's browser is never used):

- **The copy** is `tests/interface/smoke_app.py`'s: the export tree copied into a scratch folder, so its `data/` is
  fresh; HOME is a new empty folder; the engine runs offline (only loopback). Two modes:
  - staging (the real use): the owner-approved staging ports 8783-8785, the shared Ollama with `qwen3.5:4b` (the
    default chat model), a `settings.local.yaml` beside the copied settings (`ollama.keep_alive: 2m`, no warm-up, the
    installed `faster-whisper-small` folder on the CPU), and the shared speech models linked read only into the new
    HOME (`~/vosk-model-small-it-0.22`, `~/piper-voices`, `~/00_MODELLI_LLM`). It holds the staging lock while the
    copy runs and the GPU lock while models answer, and before every scenario waits while someone chats on the live
    CarlEgid (`/api/chat-active/all`, as `scripts/training/lora_backend_bench.py`).
  - `--fake` (the harness check): the fake Ollama of the fresh-install check with scripted answers (a plan, a
    `write_file`, two `play_media` calls) on scratch ports; no lock, no GPU.
- **The browser** fakes the camera (`--use-fake-device-for-media-stream`) and the microphone
  (`--use-file-for-fake-audio-capture` with a WAV made by the installed Piper, Italian voice paola: one second of
  silence, "Ehi CarlEgid.", 1.2 s, "Qual è la capitale della Francia?", 5 s). Every address outside this computer is
  aborted, so the YouTube embed is checked as an element only. A permission card is answered "Allow once"; a model
  download offer is refused and recorded as a failure.
- **The scenarios** (each pass / fail / skip with its checks in `<out>/first_use.json`, screenshots on failure and of
  the extension always):

  | feature | what is done | what must be seen |
  |---|---|---|
  | plan | `/plan` in the box, then "Create a text file named first_use_plan.txt ... containing exactly the word ciao." | the mode chip; a plan card; after "Approve and run" the card says Approved and the file exists with "ciao" |
  | automation | a short chat; the engine's proposal (`/automation-proposal`) saved as "manual only"; Run now | the run record says `completed` with its time; the run's chat holds an answer |
  | media | "Play the local folder <folder>" (an .mp4 VP9/Opus and an .mp3), then Next; "Play this video: <YouTube link>" | the video plays by itself (time > 0.5 s); Next plays the mp3; a youtube-nocookie iframe with the video id |
  | camera | the avatar's window on; camera mode from its (menu) button; a question about the frame | the fake camera live in the panel; `/api/camera/frame` 200; an answer; the avatar's window shown throughout; Send clickable |
  | voice | the wake word switch on, the fake microphone playing | the wake WebSocket `ready` then `wake`; `/api/speech/transcribe` text; the turn sent and answered ("Parigi") |
  | extension | the unpacked extension (`--load-extension`); Options: engine address, a pairing token, Test; "Summarize this page" queued as the popup queues it; the side panel opened | Test the connection ok; the panel streams to the end an answer about the page; "Continue in CarlEgid" offered |

Commands:

    ~/miniforge3/envs/chatbot_llm/bin/python tests/interface/first_use_browser.py --out <folder> --fake    # harness
    CARLEGID_SCRATCH=<scratchpad> ~/miniforge3/envs/chatbot_llm/bin/python tests/interface/first_use_browser.py \
        --out <scratchpad>/staging_t19 --lock-wait 9000                                                 # staging

## What the first use found (and what was fixed)

1. **No WebSocket could connect: the wake word was dead.** The app-wide chat-space dependency
   (`chat_space_scope.py`, removed with the chat spaces in G:001.0626; `enter_request_space(request: Request)`) runs for WebSocket routes too, where
   FastAPI has no `Request` to give: every handshake failed with a 500 (`TypeError: enter_request_space() missing 1
   required positional argument: 'request'`, "connection rejected"). `/api/speech/wake` is the only WebSocket route,
   so the wake word switch could never work. Fixed: the dependency takes an `HTTPConnection` (both kinds);
   `tests/unit/api/test_space_dependency_websocket.py` (fails before, passes after).
2. **The default wake word could never be heard.** "ehi carlegid" / "hey carlegid": "carlegid" is not in the small
   Italian Vosk model's vocabulary, and Vosk drops a word it does not know from the grammar ("Ignoring word missing
   in vocabulary"), so the phrase could never be matched. Measured on Piper speech (6 wake phrases: paola and
   riccardo in Italian, amy in English; 9 other sentences, among them near-misses such as "Ehi Carlo, vieni qui",
   "Hey Charlie", "È il caro regime"), the engine's own `heard()` with the browser's 0.1 s blocks:

   | spelling listened for | wakes (of 6) | false wakes (of 9) |
   |---|---|---|
   | "carlegid" (before) | 0 | 0 |
   | "carle gid" | 4 | 2 |
   | "carl e gid" | 4 | 2 |
   | "carle gid" or "carlo egidio" | 4 | 1 |
   | **"carlo egidio"** (chosen) | **5** | **2** ("È il caro regime", "Ehi Carla, hai visto Egidio?") |

   A higher confidence threshold (0.8, 0.9, 0.95) cut the wakes to 1-2 of 6 without fewer false wakes, so 0.6 stays.
   Fixed: `engine/assistant/speech/wake_word.py` listens for a word outside the vocabulary as vocabulary words that
   sound like it (`SOUNDS_LIKE = {"carlegid": "carlo egidio"}`); the engine's `WakeWordDetector` with the default
   wake words then woke on 5 of the 6 recordings and on the same 2 near-homophones;
   `tests/unit/assistant/speech/test_wake_word_vocabulary.py`. The two false wakes are sentences that sound like the
   name; the owner's real voice is the judge (guided page below).
3. **The avatar's window covered Send.** In an empty chat the message box is centred; at 1280x900 the avatar's
   window (fixed in its corner, `right: 24px; bottom: 120px`) lay over the Send button (Send at y 470, the window
   y 469-780): a click on Send hit the avatar's name. Fixed in `interface/js/components/companion_panel.js`
   (`avoidComposer()`): in its default corner, when it would cover Send, the window moves above the message box, and
   it goes back to its corner once the box is at the bottom again (a place the user dragged it to is kept; the chat
   bar itself is unchanged). Checked with the same scenario: Send clickable, the frame sent, the answer shown.
4. Not a defect, recorded: the extension reads the page text only after the user's click (Chrome's `activeTab`); a
   script cannot click the toolbar, so the run adds the page text the click would read and says so in its notes.
5. Not a defect, recorded: the voice scenario first met the speech model's download offer, because the new HOME has
   no Hugging Face cache; the staging settings point `speech.stt_model` at the installed folder (nothing is ever
   downloaded; the harness refuses the offer and fails the check if it comes back).

## Results

Harness check (`--fake`, scratch ports, no GPU; the answers are the fake Ollama's): plan pass (the plan card,
"Approve and run", the permission allowed once, the file written with "ciao"), automation pass (saved manual only,
run by hand, `last_status: completed`, the run's chat answered), media pass (the mp4 autoplays, Next plays the mp3,
the YouTube iframe `youtube-nocookie.com/embed/aqz-KE-bpKQ`), camera pass after fix 3 (frame 200, the avatar's
window shown, Send clickable), voice: listener `ready` then `wake` after fixes 1 and 2, the request transcribed by
faster-whisper small on the CPU as "Qual è la capitale della fancia?", sent and answered (the fake's answer cannot be
"Parigi": the only check left to the real model), extension: loaded, paired ("Connesso a CarlEgid come Smoke Owner"),
the summary queued, the panel streamed to the end, Continue offered (again the only failing check is the fake's
answer not being about the page). The copy starts in 17-33 s and stops cleanly; the engine log had no error after
fix 1.

Staging run with `qwen3.5:4b`: see "Staging run" below.

## Staging run

Not run yet. The staging lock was held by other agents' long staging runs (about fifteen runs queued on it) for
the whole session; this run waited about 70 minutes and was then stopped, so it is queued for the free GPU:

    CARLEGID_SCRATCH=<scratchpad> ~/miniforge3/envs/chatbot_llm/bin/python \
        tests/interface/first_use_browser.py --out <scratchpad>/staging_t19 --lock-wait 9000

It needs the staging lock (one copy on 8783-8785) and, for the scenarios, the GPU lock; about 15 minutes (the copy
up in about 30 s, eight `qwen3.5:4b` turns, faster-whisper small and Vosk on the CPU), capped at 30. What it adds to
the harness check is the model's part: a real plan from plan mode, a proposal distilled from a real chat, the model
choosing `play_media` for a folder and a link, a description of the fake camera's frame, "Parigi" for the spoken
question, a summary that speaks of the seal and the shed. Its results go here and in `<out>/first_use.json`.

## For the item-55 guided page: the owner's real camera and voice

What a script cannot judge is the quality with his own camera, microphone and voice. Steps for the guided page
(each a checkbox), on the live CarlEgid after this update:

- [ ] **Wake word, quiet room.** The top bar's menu of switches > Voice > "Ehi CarlEgid" on (the browser asks for the microphone once).
      Say "Ehi CarlEgid" at a normal distance from the laptop. Expected: "Go ahead, I am listening..." within about
      a second. Try five times; note how many worked.
- [ ] **Wake word, then a request.** After it wakes, ask "Che ore sono?". Expected: the question appears written as
      you said it and CarlEgid answers. Note any word it misheard.
- [ ] **No false wakes.** Leave the switch on for ten minutes of normal talk or a video in the room. Expected: it
      never wakes by itself. Note what woke it if it did (names such as "Carlo", "Carla", "Egidio" are the known
      near-misses).
- [ ] **Interrupting a reading.** Turn reading aloud on, ask something long, say "Ehi CarlEgid" while it reads.
      Expected: the reading stops at once and it listens.
- [ ] **Camera mode, real camera.** "+" > Camera: the preview shows you; ask "Cosa vedi?". Expected: a correct short
      description of the scene; the red indicator is on while the camera is on and off after you close it.
- [ ] **Camera with the avatar's window open.** Open the avatar's window in an empty chat: it must not cover Send;
      drag it somewhere, reload: it stays where you put it.
- [ ] **Voice conversation with the avatar.** Avatar window > microphone green: speak, wait for the answer read
      aloud, speak again. Expected: the lips move with the voice; the turn-taking feels natural; note any echo
      (the answer heard as your words) with the speakers on.
