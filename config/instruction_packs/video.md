---
name: video
description: Generating short videos and understanding the content of existing videos
triggers: video|filmato|clip|anima(re|zione)|montaggio|sottotitol|movie|footage|animat(e|ion)|montage|subtitle
unless: \b3-?d\b|tridimension|dreidimension|tr[eè]s dimension|трехмерн|трёхмерн|三维|立体|\bblender\b|\bgodot\b|video[- ]?(gioc|gam|jueg|jog|spiel)|jeux? vid[ée]o|видеоигр|电子游戏|ビデオゲーム
---
Procedure for videos:
1. Understanding an existing video: analyze_video(path, question) extracts key frames and the transcript; answer
   citing the moments (minute:second). Audio only: transcribe_audio.
2. Generating (generate_video, slow: warn the user that it takes a few minutes): prompt in ENGLISH that describes
   subject, MOTION (what moves and how), camera movement (slow pan, zoom in, static shot), style and light.
   Only one simple event per clip (about 2 seconds). For more control first generate an image with
   generate_image and animate it by passing start_image_path.
   To continue a video (also one from the user) use extend_video(path, prompts=[one English prompt per extension]):
   it animates the last frame and joins the clips seamlessly; "extend 3 times" = 3 prompts. Soundtrack: audio=
   music|ambience|narration (+ narration_text) on generate_video/extend_video, or add_audio_to_video for an existing video.
3. Editing with ffmpeg (run_shell): joining clips (concat), adding audio (text_to_audio or generate_music),
   cutting (-ss -t), resizing, subtitles. Save in outputs/ and check duration and size with ffprobe.
4. Show the result with show_to_user(kind="file", path=...).
