"""
The Media studio (UNS-11, interface/js/components/media_studio_page.js): Audio, Translate and Video in one lazy page,
every action a call of the SAME chat tool the model would make (text_to_audio, speak_with_voice, save_voice,
generate_music, transcribe_audio, subtitles, music_audio, audio_file, translation_mt, generate_video, extend_video,
add_audio_to_video), through the one path of the calls from outside a model's turn (engine/agents/loop/invoke.py,
origin "api"): the strict arguments, the network user's restrictions, the path rules, the audit row. Nothing here
synthesises, transcribes, separates or translates by itself.

    operations.py   the catalogue: which tool and which of its actions each page action calls, the page fields it
                    copies (nothing else reaches the tool), the file fields turned into the chat's own paths, how it
                    uses the GPU
    readiness.py    what each action needs and whether it is here now (cheap checks: no model loaded, no download)
    studio_chat.py  where the results land: the account's studio chat (no message, never in Recents), or a
                    temporary studio chat that keeps nothing and ends with the page
    jobs.py         the running actions in memory: state, the tool's own status lines, results; one asyncio task
                    each, stopped on request; listeners woken for the page's event stream
    runner.py       one action: the GPU admission (generations wait for the chat turns in progress, then the tool
                    takes the coordinator; Demucs and the cloned voice share it; recognition on CUDA shares it), the
                    temporary chat's scope, invoke_tool, the produced files registered in the chat
"""
