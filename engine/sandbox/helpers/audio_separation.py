"""
Helper run in the "carlegid_media" environment (audio.separation_python): audio source separation with
python-audio-separator (MIT), from model files already on this computer. Never downloads anything.

    python audio_separation.py <source> <output folder> <mode> <model file> <device> <quality> <stem>

  mode      vocals  BS-RoFormer (the UVR checkpoint model_bs_roformer_ep_317_sdr_12.9755.ckpt + its .yaml beside it):
                    <stem>_vocals.wav and <stem>_instrumental.wav
            stems   htdemucs (Demucs v4: htdemucs.yaml + 955717e8-8726e21a.th in the same folder): <stem>_vocals,
                    <stem>_drums, <stem>_bass, <stem>_other (.wav)
  device    cpu | cuda (cpu hides the GPU before torch is imported)
  quality   fast | best (BS-RoFormer: 2 or 8 overlapping windows; htdemucs: 0 or 2 random shifts)

audio-separator looks a model up by file name in a list it fetches from GitHub and downloads what is missing
(Separator.download_model_files). LocalSeparator replaces that step: the model's type and paths come from the files
named here, and any download attempt is an error. The task sandbox runs this with the network off as well.
It prints "@@STAGE <text>" lines while it works (read by nobody but a person looking at the log) and, at the end,
"@@RESULT {json}": {"ok": true, "files": [...], "seconds": s, "device": d} or {"ok": false, "error": "..."}.
"""

import json
import os
import sys
import time

RESULT_PREFIX = "@@RESULT "
STEMS = {"vocals": ("vocals", "instrumental"), "stems": ("vocals", "drums", "bass", "other")}


def say(prefix: str, data) -> None:
    sys.stdout.write(prefix + (json.dumps(data) if not isinstance(data, str) else data) + "\n")
    sys.stdout.flush()


def local_separator_class():
    from audio_separator.separator import Separator

    class LocalSeparator(Separator):
        """A Separator that only loads the model files it is given (no model list, no download)."""

        local_model: tuple = ()

        def download_model_files(self, model_filename):
            model_type, friendly, path, config = self.local_model
            return model_filename, model_type, friendly, path, config

        def download_file_if_not_exists(self, url, output_path, verify_checksum=False):
            if os.path.isfile(output_path):
                return
            raise RuntimeError(f"CarlEgid never downloads separation files ({os.path.basename(output_path)} is "
                               "missing)")

    return LocalSeparator


def local_model(mode: str, model_file: str) -> tuple:
    """(type, friendly name, model path, yaml config path or None) as audio-separator's load_model expects them."""
    if mode == "vocals":
        config = os.path.splitext(model_file)[0] + ".yaml"
        if not os.path.isfile(config):
            raise FileNotFoundError(f"the model's configuration {config} is missing")
        return "MDXC", "BS-RoFormer vocals (UVR)", model_file, config
    return "Demucs", "Demucs v4: htdemucs", model_file, None       # the bag .yaml: its folder is the local repo


def separate(source: str, folder: str, mode: str, model_file: str, device: str, quality: str, stem: str) -> dict:
    if device != "cuda":
        os.environ["CUDA_VISIBLE_DEVICES"] = ""              # before torch: audio-separator picks CUDA when it sees it
    started = time.monotonic()
    say("@@STAGE ", "loading the model")
    best = quality == "best"
    separator = local_separator_class()(
        model_file_dir=os.path.dirname(model_file), output_dir=folder, output_format="WAV",
        mdxc_params={"segment_size": 256, "override_model_segment_size": False, "batch_size": 1,
                     "overlap": 8 if best else 2, "pitch_shift": 0},
        demucs_params={"segment_size": "Default", "shifts": 2 if best else 0, "overlap": 0.25,
                       "segments_enabled": True})
    separator.local_model = local_model(mode, model_file)
    separator.load_model(os.path.basename(model_file))
    say("@@STAGE ", "separating")
    names = {name.capitalize(): f"{stem}_{name}" for name in STEMS[mode]}
    produced = separator.separate(source, custom_output_names=names)
    files = [path if os.path.isabs(path) else os.path.join(folder, path) for path in produced]
    return {"ok": True, "files": files, "seconds": round(time.monotonic() - started, 1),
            "device": str(getattr(separator, "torch_device", device))}


def main(argv: list[str]) -> int:
    if len(argv) != 8 or argv[3] not in STEMS or argv[5] not in ("cpu", "cuda") or argv[6] not in ("fast", "best"):
        say(RESULT_PREFIX, {"ok": False, "error": "usage: audio_separation.py <source> <folder> vocals|stems <model> "
                                                  "cpu|cuda fast|best <stem>"})
        return 2
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.pop("AUDIO_SEPARATOR_MODEL_DIR", None)        # it would replace the model folder given here
    try:
        result = separate(*argv[1:8])
    except Exception as exc:                                  # the engine reads the reason from the result line
        say(RESULT_PREFIX, {"ok": False, "error": f"{type(exc).__name__}: {exc}"[-800:]})
        return 1
    say(RESULT_PREFIX, result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
