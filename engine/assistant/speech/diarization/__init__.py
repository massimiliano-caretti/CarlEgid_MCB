"""
Speaker diarization (who speaks when) added to CarlEgid's faster-whisper transcription, running OFFLINE.

  transcript.py   the speaker transcript (JSON on disk): speech segments + diarization turns -> utterances with a
                  speaker, names given by the user, voice-enrollment matches, name suggestions from the context (only
                  listed: the user confirms them), pseudonyms for anonymisation
  backends.py     the diarization engines, picked at run time: pyannote.audio when it is installed AND its pipeline is
                  already on disk, else sherpa-onnx (default: small ONNX models on the CPU); the Hugging Face hub is
                  forced offline while they run; nothing is ever installed or downloaded (install hints instead)
  voiceprints.py  voice enrollment: an embedding of a short sample of a known voice, stored locally per user
  exports.py      TXT / Markdown / JSON / DOCX / SRT / VTT with names / ELAN .eaf / Praat .TextGrid / RTTM /
                  REFI-QDA .qdpx / IRaMuTeQ corpus

The `speakers` tool (engine/tools/media/speakers.py, keyword-only) and record mode (engine/assistant/speech/recording.py, behind
speech.record_speakers) use it. With diarization off or not installed, every existing transcription is unchanged.
"""
