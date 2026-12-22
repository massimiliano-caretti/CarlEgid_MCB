"""
Diarization engines, chosen at run time, always OFFLINE while they run.

  sherpa-onnx (default)  Apache-2.0, no account: a pyannote segmentation model exported to ONNX + a speaker
                         embedding model (ONNX), on the CPU with a few threads, so the GPU stays with the chat model.
                         Models are two files under speech.diarization_models_dir (default <data>/models/diarization).
  pyannote.audio         optional, higher quality (MIT code; the free models are downloaded ONCE by the user through a
                         Hugging Face account): used only when the library is installed AND the pipeline is already on
                         disk (Hugging Face cache or a local folder). speech.diarization_device auto: the GPU only
                         when its free VRAM covers the chat model's planned footprint plus PYANNOTE_GPU_MB
                         (helper_gpu.room; without a running engine when CUDA is there, as before), else the CPU. On
                         the GPU (helper_gpu.GpuResident) each run is a shared GPU use and the pipeline is dropped when
                         a generation, a chat model's load or a chat turn needs the VRAM (never during a run) and after
                         PYANNOTE_GPU_IDLE_S unused; the next run loads it again.

speech.diarization_backend: auto (pyannote when ready, else sherpa-onnx) | sherpa-onnx | pyannote | off.

Nothing is installed or downloaded here: what is missing is reported with the exact command for this OS (the
Dependency declarations of engine/domains/framework/spec.py, checked by engine/domains/framework/dependencies.py). While a
pyannote pipeline loads or runs, the Hugging Face hub is forced offline (HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE and the
already-imported huggingface_hub constant), so no network call can happen at run time.

Speaker embeddings (voice enrollment and matching) come from the sherpa-onnx embedding model when it is there, else
from pyannote's embedding model when that is on disk; each vector carries the id of the model that made it.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from engine.domains.framework.spec import ENGINE, PATH, Dependency

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
AUTO, SHERPA, PYANNOTE, OFF = "auto", "sherpa-onnx", "pyannote", "off"
BACKENDS = (AUTO, SHERPA, PYANNOTE, OFF)

SEGMENTATION_ARCHIVE = "sherpa-onnx-pyannote-segmentation-3-0"
SEGMENTATION_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/"
                    f"{SEGMENTATION_ARCHIVE}.tar.bz2")
EMBEDDING_FILE = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
# (sic: "recongition" is the real name of the release on GitHub)
EMBEDDING_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/{EMBEDDING_FILE}"
DEFAULT_PYANNOTE_PIPELINE = "pyannote/speaker-diarization-3.1"
DEFAULT_PYANNOTE_EMBEDDING = "pyannote/wespeaker-voxceleb-resnet34-LM"
OFFLINE_VARIABLES = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE")

PYANNOTE_GPU_MB = 1500            # the pyannote pipeline on the GPU with its working memory
PYANNOTE_GPU_IDLE_S = 120.0       # on the GPU it is dropped after this long unused
MIN_EMBED_TURN_S = 1.0            # turns shorter than this give noisy embeddings
MAX_EMBED_TURNS = 8               # per speaker: the longest turns are embedded and averaged
MAX_EMBED_TURN_S = 20.0


class DiarizationUnavailable(RuntimeError):
    """No engine can run: the text says why and how the user installs one (never installed by CarlEgid)."""


# --------------------------------------------------------------------------- #
# Settings and dependencies
# --------------------------------------------------------------------------- #

def _speech(settings: Any) -> Any:
    return getattr(settings, "speech", settings)


def backend_setting(settings: Any) -> str:
    value = str(getattr(_speech(settings), "diarization_backend", AUTO) or AUTO).strip().lower()
    return value if value in BACKENDS else AUTO


def models_dir(settings: Any) -> Path:
    configured = str(getattr(_speech(settings), "diarization_models_dir", "") or "").strip()
    if configured:
        return Path(configured).expanduser()
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    return Path(data_dir or Path.home() / ".carlegid") / "models" / "diarization"


def segmentation_model(settings: Any) -> Path:
    configured = str(getattr(_speech(settings), "diarization_segmentation_model", "") or "").strip()
    return Path(configured).expanduser() if configured else models_dir(settings) / SEGMENTATION_ARCHIVE / "model.onnx"


def embedding_model(settings: Any) -> Path:
    configured = str(getattr(_speech(settings), "diarization_embedding_model", "") or "").strip()
    return Path(configured).expanduser() if configured else models_dir(settings) / EMBEDDING_FILE


def pyannote_pipeline_name(settings: Any) -> str:
    return str(getattr(_speech(settings), "diarization_pyannote_pipeline", "") or DEFAULT_PYANNOTE_PIPELINE).strip()


def threads(settings: Any) -> int:
    configured = int(getattr(_speech(settings), "diarization_threads", 0) or 0)
    return configured if configured > 0 else max(1, (os.cpu_count() or 2) // 2)      # half the cores: the rest stay free


def _pip(package: str) -> str:
    return f'"{sys.executable}" -m pip install {package}'


def _download(folder: Path, url: str, archive: bool) -> dict[str, str]:
    name = url.rsplit("/", 1)[-1]
    unpack_posix = f" && tar xjf {name} && rm {name}" if archive else ""
    unpack_windows = f" && tar -xjf {name} && del {name}" if archive else ""
    posix = f'mkdir -p "{folder}" && cd "{folder}" && curl -LO {url}{unpack_posix}'
    return {"linux": posix, "macos": posix,
            "windows": f'mkdir "{folder}" & cd /d "{folder}" && curl.exe -LO {url}{unpack_windows}'}


def dependencies_for(settings: Any) -> tuple[Dependency, ...]:
    """Everything diarization can use on this computer, with the exact install command (paths of THIS install)."""
    folder = models_dir(settings)
    return (
        Dependency("sherpa_onnx", "sherpa-onnx", ENGINE, "sherpa_onnx",
                   "offline speaker diarization on the CPU (the default engine)", "Apache-2.0",
                   {"any": _pip("sherpa-onnx")}, url="https://github.com/k2-fsa/sherpa-onnx"),
        Dependency("segmentation_model", "pyannote segmentation 3.0 for sherpa-onnx (~6 MB)", PATH,
                   str(segmentation_model(settings)), "finds where speech of one speaker starts and stops", "MIT",
                   _download(folder, SEGMENTATION_URL, archive=True), url=SEGMENTATION_URL),
        Dependency("embedding_model", "3D-Speaker ERes2Net speaker embedding model (~38 MB)", PATH,
                   str(embedding_model(settings)), "tells the voices apart and matches enrolled voices", "Apache-2.0",
                   _download(folder, EMBEDDING_URL, archive=False), url=EMBEDDING_URL),
        Dependency("pyannote", "pyannote.audio (optional, higher quality)", ENGINE, "pyannote.audio",
                   "optional more accurate diarization (GPU preferred); its free models are downloaded once with a "
                   "Hugging Face account (accept the conditions of pyannote/speaker-diarization-3.1 and "
                   "pyannote/segmentation-3.0, `huggingface-cli login`, then load the pipeline once online); "
                   "afterwards it runs fully offline", "MIT",
                   {"any": _pip("pyannote.audio")}, url="https://github.com/pyannote/pyannote-audio"),
    )


def missing_text(settings: Any, keys: tuple[str, ...]) -> str:
    from engine.domains.framework import dependencies

    wanted = [dep for dep in dependencies_for(settings) if dep.key in keys]
    return "\n".join(dependencies.missing_message(dep) for dep in dependencies.missing(dependencies.check(wanted, settings)))


# --------------------------------------------------------------------------- #
# Offline guard
# --------------------------------------------------------------------------- #

_offline_lock = threading.RLock()


@contextlib.contextmanager
def forced_offline():
    """No Hugging Face download / check while a pipeline loads or runs (restored afterwards)."""
    with _offline_lock:
        saved = {name: os.environ.get(name) for name in OFFLINE_VARIABLES}
        constants = sys.modules.get("huggingface_hub.constants")
        saved_constant = getattr(constants, "HF_HUB_OFFLINE", None) if constants else None
        for name in OFFLINE_VARIABLES:
            os.environ[name] = "1"
        if constants is not None:
            constants.HF_HUB_OFFLINE = True             # read at import time by huggingface_hub
        try:
            yield
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            if constants is not None:
                constants.HF_HUB_OFFLINE = saved_constant


def pyannote_on_disk(name: str) -> bool:
    """The pipeline is a local folder / config.yaml, or already in the Hugging Face cache (never fetched)."""
    path = Path(name).expanduser()
    if path.is_file() or (path.is_dir() and (path / "config.yaml").is_file()):
        return True
    if "/" not in name or path.exists():
        return False
    try:
        from huggingface_hub import try_to_load_from_cache
        return isinstance(try_to_load_from_cache(name, "config.yaml"), str)
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Choice
# --------------------------------------------------------------------------- #

@dataclass
class Choice:
    backend: str                          # SHERPA | PYANNOTE
    embedder: str                         # SHERPA | PYANNOTE | "" (no voice matching possible)
    note: str = ""


def _installed(settings: Any, keys: tuple[str, ...]) -> bool:
    return not missing_text(settings, keys)


def sherpa_ready(settings: Any) -> bool:
    return _installed(settings, ("sherpa_onnx", "segmentation_model", "embedding_model"))


def sherpa_embedder_ready(settings: Any) -> bool:
    return _installed(settings, ("sherpa_onnx", "embedding_model"))


def pyannote_ready(settings: Any) -> bool:
    return _installed(settings, ("pyannote",)) and pyannote_on_disk(pyannote_pipeline_name(settings))


def choose(settings: Any) -> Choice:
    """The engine for this run (raises DiarizationUnavailable with the install hints)."""
    wanted = backend_setting(settings)
    if wanted == OFF:
        raise DiarizationUnavailable("speaker diarization is turned off (speech.diarization_backend: off)")
    embedder = SHERPA if sherpa_embedder_ready(settings) else ""
    if wanted in (AUTO, PYANNOTE) and pyannote_ready(settings):
        if not embedder and pyannote_on_disk(DEFAULT_PYANNOTE_EMBEDDING):
            embedder = PYANNOTE
        return Choice(PYANNOTE, embedder, "pyannote.audio, offline")
    if wanted == PYANNOTE:
        problem = missing_text(settings, ("pyannote",)) or (
            f"the pyannote pipeline {pyannote_pipeline_name(settings)} is not on this computer: the user downloads it "
            "once with a Hugging Face account (accept its conditions, `huggingface-cli login`, load it once online); "
            "CarlEgid never downloads it")
        raise DiarizationUnavailable(problem)
    if sherpa_ready(settings):
        return Choice(SHERPA, SHERPA, "sherpa-onnx, offline, CPU")
    raise DiarizationUnavailable(
        "Speaker diarization is not installed on this computer. Default engine (free, offline, CPU):\n"
        + missing_text(settings, ("sherpa_onnx", "segmentation_model", "embedding_model"))
        + "\nOptional, higher quality: pyannote.audio with its models downloaded once through a free Hugging Face "
          "account (then offline).")


# --------------------------------------------------------------------------- #
# Engines (cached per configuration; loaded lazily)
# --------------------------------------------------------------------------- #

_engines: dict[tuple, Any] = {}
_engines_lock = threading.Lock()


def _cached(key: tuple, build):
    with _engines_lock:
        if key not in _engines:
            _engines[key] = build()
        return _engines[key]


def clear_engines() -> None:
    with _engines_lock:
        _engines.clear()


def _sherpa_diarizer(settings: Any, num_speakers: int | None):
    import sherpa_onnx

    threshold = float(getattr(_speech(settings), "diarization_cluster_threshold", 0.5) or 0.5)
    key = (SHERPA, str(segmentation_model(settings)), str(embedding_model(settings)), num_speakers or -1, threshold,
           threads(settings))

    def build():
        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(segmentation_model(settings))),
                num_threads=threads(settings)),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding_model(settings)),
                                                                  num_threads=threads(settings)),
            clustering=sherpa_onnx.FastClusteringConfig(num_clusters=num_speakers or -1, threshold=threshold),
            min_duration_on=0.3, min_duration_off=0.5)
        if not config.validate():
            raise DiarizationUnavailable("the sherpa-onnx diarization models are not valid (check the two model files)")
        return sherpa_onnx.OfflineSpeakerDiarization(config)
    return _cached(key, build)


_resident_of: list = []                 # the helper_gpu.GpuResident of the pyannote pipeline, made at its first run


def _resident():
    if not _resident_of:
        from engine.llm.residency.helper_gpu import GpuResident
        _resident_of.append(GpuResident("pyannote diarization", _drop_pyannote, PYANNOTE_GPU_IDLE_S))
    return _resident_of[0]


def _drop_pyannote() -> None:
    """The GPU is wanted: the pyannote pipelines are forgotten (the next run loads one again)."""
    with _engines_lock:
        for key in [key for key in _engines if key[0] == PYANNOTE and key[1] != "embedder"]:
            del _engines[key]


def pyannote_device(device: str, torch, room=None) -> str:
    """cuda | cpu for a pipeline about to load (the module docstring). room(MB): helper_gpu.room."""
    if device == "cpu" or not torch.cuda.is_available():
        return "cpu"
    if device == "cuda":
        return "cuda"
    from engine.llm.residency import helper_gpu

    why = helper_gpu.refused("auto") or (room or helper_gpu.room)(PYANNOTE_GPU_MB)
    if why:
        logger.info("pyannote runs on the CPU (the GPU is the chat model's): %s", why)
        return "cpu"
    return "cuda"                                                    # room, or no running engine: as before


def _pyannote_pipeline(settings: Any):
    name = pyannote_pipeline_name(settings)
    device = str(getattr(_speech(settings), "diarization_device", "auto") or "auto").lower()

    def build():
        from pyannote.audio import Pipeline

        with forced_offline():
            pipeline = Pipeline.from_pretrained(name)
        if pipeline is None:
            raise DiarizationUnavailable(f"the pyannote pipeline {name} could not be loaded from the local files")
        used = "cpu"
        try:
            import torch
            used = pyannote_device(device, torch)
            pipeline.to(torch.device(used))
        except Exception as exc:                                     # CPU is always fine
            logger.info("pyannote stays on the CPU: %s", exc)
            used = "cpu"
        _resident().placed(used)
        return pipeline
    return _cached((PYANNOTE, name, device), build)


def _turns_sherpa(samples: np.ndarray, settings: Any, num_speakers: int | None) -> list[tuple[float, float, int]]:
    diarizer = _sherpa_diarizer(settings, num_speakers)
    result = diarizer.process(np.ascontiguousarray(samples, dtype=np.float32)).sort_by_start_time()
    return [(float(r.start), float(r.end), int(r.speaker)) for r in result]


def _turns_pyannote(samples: np.ndarray, settings: Any, num_speakers: int | None) -> list[tuple[float, float, int]]:
    import torch

    resident = _resident()
    options = {"num_speakers": num_speakers} if num_speakers else {}
    with resident.counted():                                         # never dropped for the GPU during a run
        pipeline = _pyannote_pipeline(settings)
        with resident.lease.use("cuda" if resident.on_gpu else "cpu"), forced_offline():
            output = pipeline({"waveform": torch.from_numpy(np.asarray(samples, dtype=np.float32))[None],
                               "sample_rate": SAMPLE_RATE}, **options)
    annotation = getattr(output, "speaker_diarization", output)     # pyannote 4 wraps it, 3.x returns it
    labels: dict[str, int] = {}
    turns = []
    for segment, _track, label in annotation.itertracks(yield_label=True):
        turns.append((float(segment.start), float(segment.end), labels.setdefault(str(label), len(labels))))
    return sorted(turns)


class Embedder:
    """Speaker embedding of an audio piece; `model_id` names the model (prints of other models are not compared)."""

    def __init__(self, kind: str, settings: Any):
        self.kind = kind
        self._settings = settings
        if kind == SHERPA:
            self.model_id = f"sherpa-onnx:{embedding_model(settings).name}"
        else:
            self.model_id = f"pyannote:{DEFAULT_PYANNOTE_EMBEDDING}"

    def embed(self, samples: np.ndarray) -> np.ndarray:
        samples = np.ascontiguousarray(samples, dtype=np.float32)
        if self.kind == SHERPA:
            import sherpa_onnx

            key = (SHERPA, "embedder", str(embedding_model(self._settings)), threads(self._settings))
            extractor = _cached(key, lambda: sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding_model(self._settings)),
                                                            num_threads=threads(self._settings))))
            stream = extractor.create_stream()
            stream.accept_waveform(sample_rate=SAMPLE_RATE, waveform=samples)
            stream.input_finished()
            return np.asarray(extractor.compute(stream), dtype=np.float32)
        import torch
        from pyannote.audio import Inference, Model

        def build():
            with forced_offline():
                return Inference(Model.from_pretrained(DEFAULT_PYANNOTE_EMBEDDING), window="whole")
        inference = _cached((PYANNOTE, "embedder"), build)
        with forced_offline():
            vector = inference({"waveform": torch.from_numpy(samples)[None], "sample_rate": SAMPLE_RATE})
        return np.asarray(vector, dtype=np.float32).ravel()


def embedder_for(settings: Any) -> Embedder:
    """The embedding model for voice enrollment (raises DiarizationUnavailable with the install hints)."""
    if backend_setting(settings) == OFF:
        raise DiarizationUnavailable("speaker diarization is turned off (speech.diarization_backend: off)")
    if sherpa_embedder_ready(settings):
        return Embedder(SHERPA, settings)
    if pyannote_ready(settings) and pyannote_on_disk(DEFAULT_PYANNOTE_EMBEDDING):
        return Embedder(PYANNOTE, settings)
    raise DiarizationUnavailable("Voice enrollment needs a speaker embedding model, not installed here:\n"
                                 + missing_text(settings, ("sherpa_onnx", "embedding_model")))


# --------------------------------------------------------------------------- #
# Run
# --------------------------------------------------------------------------- #

@dataclass
class Diarization:
    backend: str
    turns: list[tuple[float, float, int]]
    centroids: dict[int, np.ndarray] = field(default_factory=dict)     # raw speaker -> mean normalised embedding
    embedding_model: str = ""


def centroids(samples: np.ndarray, turns: list[tuple[float, float, int]], embedder: Embedder) -> dict[int, np.ndarray]:
    """Mean of the normalised embeddings of each speaker's longest turns (MAX_EMBED_TURNS, each at most 20 s)."""
    by_speaker: dict[int, list[tuple[float, float]]] = {}
    for start, end, speaker in turns:
        if end - start >= MIN_EMBED_TURN_S:
            by_speaker.setdefault(speaker, []).append((start, end))
    result: dict[int, np.ndarray] = {}
    for speaker, spans in by_speaker.items():
        vectors = []
        for start, end in sorted(spans, key=lambda s: s[0] - s[1])[:MAX_EMBED_TURNS]:
            piece = samples[int(start * SAMPLE_RATE):int(min(end, start + MAX_EMBED_TURN_S) * SAMPLE_RATE)]
            if piece.size < MIN_EMBED_TURN_S * SAMPLE_RATE:
                continue
            vector = np.asarray(embedder.embed(piece), dtype=np.float64).ravel()
            norm = np.linalg.norm(vector)
            if norm:
                vectors.append(vector / norm)
        if vectors:
            result[speaker] = np.mean(vectors, axis=0).astype(np.float32)
    return result


def diarize(samples: np.ndarray, settings: Any, num_speakers: int | None = None, with_embeddings: bool = False,
            choice: Choice | None = None) -> Diarization:
    """Who speaks when in 16 kHz mono samples (blocking: call it in a thread). Never touches the network."""
    choice = choice or choose(settings)
    if num_speakers is not None and num_speakers < 1:
        num_speakers = None
    runner = _turns_pyannote if choice.backend == PYANNOTE else _turns_sherpa
    turns = runner(samples, settings, num_speakers) if samples.size else []
    result = Diarization(choice.backend, turns)
    if with_embeddings and choice.embedder and turns:
        embedder = Embedder(choice.embedder, settings)
        try:
            result.centroids = centroids(samples, turns, embedder)
            result.embedding_model = embedder.model_id
        except Exception as exc:                                    # voice matching is a bonus: never fails the run
            logger.warning("Speaker embeddings not computed: %s", exc)
    return result
