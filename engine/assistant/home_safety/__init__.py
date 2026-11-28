"""
Home safety (TODO_LIST HOME SAFETY, HS0-HS10, first part): what the synthetic person senses at home read as SAFETY
SIGNALS, one event model that turns them into suspicions or alarms, and a local log of labels for the evaluation.
Built: HS0, HS1, HS4, HS6-HS10 (HS2, HS3, HS5 on their own branch).

    signals.py   the Signal and the SOURCES table (sound, pose, long lie, voice check; phrase, intrusion... later)
    sounds.py    the incident sounds of the self's hearing (YAMNet, hearing.py) as signals, weighed down by media
    media.py     her own media player (the interface's panel) playing: a TV-like source in the room
    model.py     the event model (pure): suspicion = one signal, alarm = two corroborating sources or one that alarms
                 alone, a cooldown per kind; every decision a row of labels
    store.py     the small store: armed state, the decisions (JSONL) with a retention limit
    alerts.py    the alert paths: a STUB until the owner chooses the contacts (HS12 / HS15)
    monitor.py   the one entry point: status, arm / disarm, events, observe, test alert
    hearing.py   the hook of the self's senses (personality/sensing.py): incident scores asked, measures observed
    phrase.py    HS6 the distress phrase the person chose, in a turn's text: a SILENT alarm, no model
    skeleton.py  the skeleton contract the streaming pose helper (HS2) hands in: named points, never a frame
    gestures.py  HS6 the distress gesture held in front of a camera (fixed rules on the skeleton)
    interaction.py  HS8 two skeletons' aggression cues: a confirmation of an aggression sound only
    skeletons.py the frames hook (gesture + interaction per camera), fed by HS2's pose helper
    intrusion.py HS7 a person in a camera_watch snapshot (local vision model) while armed with the home empty
    second_look.py  HS9 one frame of an alarm to the local vision model, its latency logged (off by default)

  the skeleton (HS2, HS3), the check with the person (HS5):
    skeleton.py      one frame's geometry (hip centre, trunk angle, box, feet line, movement)
    fall.py          the fixed fall rules, streaming, with the floor line learned per camera
    long_lie.py      the time on the floor after a fall or a thud, its alarm level rising
    pose_session.py  one camera's frames -> the signals "pose" and "long_lie"
    pose_profile.py  frame rate, size and model chosen from the CPU
    pose_watch.py    one live stream: ffmpeg -> OS pipe -> the shared pose helper (sandbox/helpers/pose_stream.py)
    pose_streams.py  the streams of a camera_watch and of the webcam (armed), started and stopped
    voice_check.py   "Tutto bene?" aloud, the answer heard and transcribed locally; voice_words.py its words;
                     speaker.py the speakers of this computer
    drill.py         a dry drill of the rules and the words for the checkup

THE RULES (HS0)
  - Offline at run time: no model is downloaded or called remotely; YAMNet is the hearing's own local model.
  - Only LABELS are kept (a class name, a score, a time): never a frame, never a sound, never a transcription.
  - No face recognition, no identity: a signal never says who.
  - OFF by default (home_safety.enabled), each sense and each alert path switched separately; off, nothing here
    runs, is registered or written: prompts, the tool list and the start-up are byte-identical.
  - NOT a medical device and NOT a certified safety or alarm system. It never calls an emergency number (112 or
    any other) by itself, and today no alert leaves this computer at all.
"""

DISCLAIMER = ("Home safety is an aid, not a medical device nor a certified safety or alarm system: it never calls an "
              "emergency number by itself, and no alert leaves this computer until the owner chooses the contacts.")

__all__ = ["DISCLAIMER"]
