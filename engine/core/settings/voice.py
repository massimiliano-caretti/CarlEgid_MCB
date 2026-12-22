"""Speech and audio."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SpeechSettings:
    stt_model: str = "small"
    stt_device: str = "cpu"               # cpu | auto (the GPU only with room beside the chat model) | cuda
    stt_compute_type: str = "int8"
    stt_gpu_idle_s: float = 120           # a faster-whisper model on the GPU is dropped after this long unused
    stt_language: str = ""                # "" = the interface language, else automatic detection
    # File transcriptions (transcribe_audio, subtitles, videos): a fast and an accurate model, asked every time
    stt_model_fast: str = ""              # "" = stt_model (small); voice input always uses this one
    stt_model_accurate: str = "large-v3"  # loaded from the local files only (never downloaded)
    stt_ask_quality: bool = True          # ask fast / accurate (with time estimates) when the request does not say
    stt_accurate_idle_s: float = 300      # the accurate model is freed after this long without a transcription
    stt_fast_idle_s: float = 900          # the fast model too (0 = kept loaded); preloaded when the mic is pressed
    # NVIDIA Parakeet-TDT-0.6B-v3 (CC-BY-4.0) instead of faster-whisper for these qualities (engine/assistant/speech/
    # parakeet_worker.py): off | fast | accurate | both. It runs in parakeet_python's environment from the local
    # parakeet_model folder; any failure falls back to faster-whisper (logged once)
    stt_parakeet: str = "off"
    parakeet_python: str = ""             # "" = ~/miniforge3/envs/carlegid_vllm/bin/python
    parakeet_model: str = ""              # "" = <paths.models_dir>/parakeet-tdt-0.6b-v3
    parakeet_device: str = "auto"         # auto (the GPU only with room beside the chat model, else the CPU) | cpu | cuda
    parakeet_gpu_budget_mb: int = 1536    # on the GPU its CUDA memory is capped at this (the chat model comes first)
    parakeet_gpu_idle_s: float = 120      # on the GPU it stops after this long unused (0 = speech.stt_fast_idle_s only)
    tts_idle_s: float = 900               # a Piper voice is freed after this long unused (0 = kept loaded)
    tts_default_voice: str = "paola"
    tts_voices: dict[str, Path] = field(default_factory=dict)
    # Kokoro-82M voices (engine/assistant/speech/kokoro_voice.py): name -> Kokoro voice code, spoken in the voice
    # environment; offered next to the Piper ones when Kokoro is installed there (nothing is installed by CarlEgid)
    kokoro_voices: dict[str, str] = field(default_factory=lambda: {"sara": "if_sara", "nicola": "im_nicola"})
    # CarlEgid's own voice (owner 2026-11-16): read when the persona has no voice of its own; the fallback when it is
    # not installed here; "" = the reading voice as before
    carlegid_voice: str = "nicola"
    carlegid_voice_fallback: str = "riccardo"
    wake_word_model: Path = Path.home() / "vosk-model-small-it-0.22"
    # the Entity's name said as a call
    wake_words: list[str] = field(default_factory=lambda: ["ehi carlegid", "hey carlegid"])
    # Interpreter of the custom-voice environment (speak_with_voice); "" = ~/miniforge3/envs/carlegid_voice/bin/python.
    # A bare name is looked up on the PATH (resolve_executable)
    voice_python: str = ""
    # Interpreter of the WhisperSpeech environment, the second engine of the saved voices (clone_engines.py);
    # "" = ~/miniforge3/envs/carlegid_whisperspeech/bin/python. Missing: WhisperSpeech is simply not offered
    whisperspeech_python: str = ""
    # Interpreter of the Qwen3-TTS environment, the default engine of new saved voices (clone_engines.py);
    # "" = ~/miniforge3/envs/carlegid_qwen3tts/bin/python. Missing: Qwen3-TTS is not offered, Chatterbox is the default
    qwen3tts_python: str = ""
    # A saved-voice worker on the GPU stops after this long unused (cloned_voice.py; 0 = only its usual idle time)
    voice_gpu_idle_s: float = 120
    # Record mode (meetings and lectures, engine/assistant/speech/recording.py): the browser uploads a chunk every record_chunk_s
    # seconds (transcribed at once with the fast model); a recording stops after record_max_minutes. When it ends, the
    # accurate model re-reads it only if it is already on disk (record_accurate_pass), then the notes are written
    record_chunk_s: float = 30
    record_max_minutes: float = 180
    record_accurate_pass: bool = True
    # Speaker diarization (engine/assistant/speech/diarization: who speaks when, OFFLINE at run time; never installed or
    # downloaded by CarlEgid). auto = pyannote.audio when installed AND its pipeline is on disk, else sherpa-onnx
    diarization_backend: str = "auto"         # auto | sherpa-onnx | pyannote | off
    diarization_models_dir: str = ""          # sherpa-onnx model folder; "" = <data>/models/diarization
    diarization_segmentation_model: str = ""  # "" = <models dir>/sherpa-onnx-pyannote-segmentation-3-0/model.onnx
    diarization_embedding_model: str = ""     # "" = <models dir>/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx
    diarization_pyannote_pipeline: str = "pyannote/speaker-diarization-3.1"   # HF cache name or a local folder
    diarization_device: str = "auto"          # pyannote: auto (GPU when present) | cpu | cuda; sherpa-onnx is CPU only
    diarization_threads: int = 0              # sherpa-onnx CPU threads; 0 = half of this machine's cores
    diarization_cluster_threshold: float = 0.5   # sherpa-onnx clustering when the number of speakers is not given
    diarization_match_threshold: float = 0.5  # cosine similarity for a voice-enrollment match (tune on real recordings)
    record_speakers: bool = False             # record mode: speaker labels in the transcript and the notes
    # Dictation for coding (engine/assistant/speech/code_dictation.py): the user's own words a transcription is fixed
    # to (names, products, identifiers), besides the open project's symbols; [] = only the project's
    custom_words: list[str] = field(default_factory=list)
    code_dictation: bool = True               # code chats: spoken punctuation + the symbol dictionary (off = as before)


@dataclass
class AudioSettings:
    """
    Audio files, playlists, cue sheets and tracker modules (engine/formats/audio, the audio_file tool, inspect_file /
    summarize_document). mutagen and ffmpeg are optional (never installed by CarlEgid): without mutagen CarlEgid's own
    tag readers / writers are used (ID3, FLAC, Ogg Vorbis / Opus; M4A read only); without ffmpeg no conversion and
    pictures only of WAV / AIFF files.
    """
    ffmpeg: str = ""                         # path of ffmpeg; "" = PATH, tools.extra_program_dirs, the carlegid_tools env
    tag_backend: str = "auto"                # auto = mutagen when installed, else CarlEgid's own; pure = always CarlEgid's
    describe_attachments: bool = True        # uploaded playlists / cue sheets / modules / instruments: a one-line description
    describe_audio_uploads: bool = False     # uploaded audio files too (off: the prompt of transcription turns is unchanged)
    images_on_inspect: bool = True           # inspect_file on an audio file also draws a waveform and a spectrogram
    image_width: int = 1200                  # width of the waveform / spectrogram PNG
    waveform_height: int = 300
    spectrogram_height: int = 420
    spectrogram_range_db: float = 90         # dynamic range shown by the spectrogram
    max_analysis_samples: int = 8000000      # samples analysed for the pictures (a long file is analysed at a lower rate)
    max_analysis_s: float = 3600             # longest part of a file decoded for the pictures
    convert_timeout_s: float = 900           # time limit of each ffmpeg run
    max_file_mb: int = 4096                  # larger files are not read
    max_listed: int = 100                    # playlist entries, module samples, SoundFont presets listed
    # Instruments (SoundFont / SFZ auditions, the instrument tool)
    audition_engine: str = "auto"            # auto = FluidSynth for SoundFonts when found, else CarlEgid's sample player; builtin = always the player
    audition_seconds: float = 6.0            # default length of an audition WAV
    audition_max_seconds: float = 20.0       # longest audition
    audition_sample_rate: int = 44100
    audition_timeout_s: float = 60           # time limit of a FluidSynth / ffmpeg run of an audition
    # Source separation (the separate_audio tool, engine/tools/media/separation.py): python-audio-separator in its
    # own environment, models already on disk (never downloaded). Model weights' licence unclear: personal use
    separation_python: str = "~/miniforge3/envs/carlegid_media/bin/python"
    separation_models_dir: str = ""          # holds BS-RoFormer-vocals/ and htdemucs/; "" = paths.models_dir
    separation_device: str = "auto"          # auto = the GPU when it is free and has room, else the CPU | cpu | cuda
    separation_timeout_s: float = 3600       # time limit of one separation (slow on a CPU)
    # A63-11 direct audio input (engine/llm/context/audio_input.py): an audio attachment sent to the chat model as an
    # input_audio part, only for the models listed here by the owner (never guessed), on llama.cpp or an
    # OpenAI-compatible server; every other turn keeps the transcription path. Off = the messages as before
    native_input: bool = False               # audio attachments heard directly by the listed models (off: transcription path)
    native_input_models: list[str] = field(default_factory=list)
    native_input_max_s: float = 300          # longest decoded recording sent as audio (longer: transcript)
    native_input_max_mb: float = 25          # largest file sent as audio
    native_input_cloud: bool = False         # the owner's word that a model off this computer may receive recordings
