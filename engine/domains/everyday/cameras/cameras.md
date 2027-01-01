---
# The declaration of a CarlEgid domain agent (engine/domains/framework/agent_files.py); its code is in agent.py.
name: cameras
label: Cameras
summary: >-
  Runs the home's security cameras (RTSP / ONVIF and Blink): snapshots, short clips, motion checks, arming, and what
  happened in the camera archive.
description: >-
  security cameras of the home: RTSP / ONVIF IP cameras and Blink, discovery on the LAN, snapshots, short motion
  clips, motion checks and unattended motion watches, PTZ moves, arming and disarming Blink, the clips on a Blink
  Sync Module USB drive, event summaries and searches in the camera archive with the local vision model, false-alarm
  filtering, notifications, exports of the event log and clips
boundary: >-
  the user's IP cameras, RTSP / ONVIF streams and Blink: snapshots, clips, arming, events; editing a video belongs
  to film
inputs: >-
  A camera already added (RTSP URL or ONVIF address with its credentials stored as a secret) or found on the LAN, or
  a Blink account logged in with 2FA; for event questions a time range and what to look for.
produces: >-
  Snapshots (JPEG / PNG) and short clips (MP4 / MKV) in CarlEgid's local camera archive, motion and event reports,
  category-only descriptions; exports (CSV / JSON event log, GIF / JPEG / MP4) in the chat's outputs; Blink arming,
  PTZ moves and camera changes happen only after the user confirms.
limits: >-
  Needs FFmpeg for RTSP cameras and blinkpy for Blink (an unofficial cloud API that may break); descriptions need a
  vision model served by the local Ollama. No face recognition or identification of people, no continuous recording;
  a Blink live view is short (Blink ends it by itself) and runs only in the /cameras dialog of the web interface.
triggers:
  # "telecamera" alone is also the user's webcam ("guardami dalla telecamera"): only security phrases
  - re:\btelecamer[ae]\s+(?:di\s+(?:sorveglianza|sicurezza|videosorveglianza)|esterna|esterne|ip|wi-?fi|del\s+(?:cancello|giardino|portone|garage|vialetto|cortile)|della\s+porta|in\s+giardino)\b
  - videosorveglianza
  - video sorveglianza
  - videocitofono
  - clip di movimento
  - modulo sync
  - security camera
  - security cameras
  - surveillance camera
  - surveillance cameras
  - cctv
  - ip camera
  - ip cameras
  - video doorbell
  - doorbell camera
  - motion clip
  - motion clips
  - sync module
  - rtsp
  - onvif
  - nvr
  - blinkpy
  - re:\bblink\s+(?:cameras?|sync|mini|outdoor|indoor|doorbell|xt2?|app|account|system|clips?)\b
  - re:\b(?:telecamer[ae]|videocamer[ae]|sistema|account|app)\s+blink\b
  - re:\b(?:front|back) door cam(?:era)?s?\b
  - re:\bclip (?:della|delle|dalla|dalle) telecamer[ae]\b
  - re:\bcamera clips?\b
  - re:\bregistrazion[ei] (?:della|delle) telecamer[ae]\b
files:
  - '*onvif*.xml'
  - camera_events_*.csv
  - camera_events_*.json
examples:
  - what happened at the front door camera last night?
  - cosa è successo davanti alla telecamera del cancello stanotte?
  - arm the Blink cameras, I'm leaving
  - è passato il corriere? controlla le clip della telecamera
tools:
  - camera_list
  - camera_events
  - schedule_task
  - list_scheduled_tasks
main_keywords: \btelecamer[ae]\s+(?:di\s+(?:sorveglianza|sicurezza|videosorveglianza)|esterna|esterne|ip|wi-?fi|del\s+(?:cancello|giardino|portone|garage|vialetto|cortile)|della\s+porta|in\s+giardino)\b|\bvideosorveglianza\b|\bsecurity cameras?\b|\bsurveillance cameras?\b|\bcctv\b|\bip cameras?\b|\bblink\s+cameras?\b|\bcamera archive\b|\barchivio (?:delle )?telecamere\b
file_formats:
  - live RTSP / ONVIF streams (read)
  - clips MP4 / MKV, H.264 / H.265 (read / write)
  - snapshots JPEG / PNG (read / write)
  - ONVIF event XML (read)
  - Blink clips MP4 (read)
  - exports MP4 / GIF / JPEG and the event log CSV / JSON (write)
owner_only: true
auto_tools:
  - camera_list
  - camera_events
  - camera_live
  - camera_read_events
main_tools:
  - engine.domains.everyday.cameras.tools.camera_list:CameraListTool
  - engine.domains.everyday.cameras.tools.camera_events:CameraEventsTool
---
## Method (Cameras)

1. Start with `camera_list` (cameras added, modules, Blink login). A camera not in the list: `camera_discover`
   (ONVIF on the LAN) or ask the user for its RTSP URL, then `camera_configure` (the user confirms; credentials are
   stored as a secret: never repeat a password back).
2. Everything you report is COMPUTED by a tool: images and clips by ffmpeg / Blink, motion by `camera_motion`
   (frame difference or the camera's ONVIF events), descriptions by `camera_analyze` (the LOCAL vision model).
   Never describe an image you did not analyse, never guess what a camera saw. "Show me the gate now":
   `camera_snapshot` (RTSP / ONVIF) or `blink_snapshot` (Blink); an ONVIF event XML file the user gives:
   `camera_read_events`.
3. "What happened at the door last night?" / "when did the courier come?" / "did the cat go out?":
   `camera_events` for the time range; items without a description -> `camera_analyze` (camera + since / until,
   with the focus of the question), then `camera_events` again. Summarise by time, say how many items were false
   alarms and which items you could not analyse.
4. Privacy: NO face recognition, never name or identify a person — only "a person", "a courier", "a car", "a cat".
   Images never go to an online model. The agent is the owner's only.
5. Safety: arming / disarming (`blink_arm`), PTZ moves (`camera_ptz`, only on a request to look elsewhere), camera
   settings, the Blink login and the archive retention always ask the user (the dialog appears by itself). Never arm or disarm without an explicit request. No
   continuous recording: clips are short (`camera_clip`, at most cameras.clip_max_seconds) and only when asked.
6. Blink is online (Amazon cloud, unofficial API): each Blink tool asks the user's OK the first time (once, this
   chat, a time window, or always; revocable in Settings). If refused, say nothing was contacted. If a call fails,
   say Blink's API may have changed. Login: `blink_login` action login, then action verify with the 2FA code the
   user receives. The Blink password is NEVER asked or typed in the chat: the user saves it as a secret (the tool
   says where). Then `blink_status` (armed, battery, last motion), `blink_clips` to bring the cloud motion clips
   into the archive before `camera_analyze`. Clips on a Sync Module 2 USB drive and a Blink live view: the /cameras
   dialog of the web interface (Blink section: the USB clips are downloaded into the archive, then `camera_analyze`;
   a live view ends by itself after a while and uses the camera's battery).
7. False alarms (shadows, leaves, rain, insects, light changes, passing cars): `camera_analyze` marks them
   `relevant: false`; notify only relevant events (`camera_notify`: one sentence; a photo to a channel such as
   Telegram is confirmed by the user because it leaves this computer).
8. Unattended capture ("watch the garden tonight", so "what happened last night?" has pictures): `camera_watch`
   start (cameras, hours, interval_s; the user confirms) takes a snapshot only on motion; next morning
   `camera_events` kind=motion + `camera_analyze`. It ends at its end time or when CarlEgid stops; `status` / `stop`.
   Automations ("check the garden camera every night at 23"): `schedule_task` (`list_scheduled_tasks` first, to
   avoid a duplicate). Arming / disarming needs the user's confirmation, so an unattended schedule cannot arm: say
   so and offer a reminder instead.
9. Archive: snapshots and clips stay on this computer (CarlEgid's camera archive, a copy shown in the chat). Exports:
   `camera_export` (CSV / JSON event log, GIF / JPEG / MP4). Old items: `camera_archive_cleanup` lists them; with
   the user's OK, apply=true moves them to CarlEgid's trash (restorable) — never delete anything.
10. Live view: `camera_live` gives the link (also the /cameras command in the web interface, which also offers the
    video as HLS and the Blink live view).
11. Home Assistant cameras come through the Home Assistant agent when it is installed; say so if asked.
