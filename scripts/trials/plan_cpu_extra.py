"""
The CPU lane's extra trials (owner 2026-12-11: every pending trial in the one runner, nothing left after it), as
trial_plan.Trial specs for scripts/trials/run_all.py, which imports this module; nothing here runs a trial.

  cpu_trials()      the CPU-lane trials: the outside-service stand-ins (Matrix, LDAP, OIDC, SSH as real local Podman
                    containers on 127.0.0.1:8790-8796), the reduced container-vs-bubblewrap A/B (PC-3.1), the live
                    checks of the opt-in switches and the measurements of three no-model switches. No GPU, no model.
  gpu_trials()      the GPU-lane trials this lane cannot run, offered to the runner: interface.artifact_list_guess
                    (needs the model; its staging engine needs STAGING_SETS) and the image / video LoRA on this
                    computer's single-file models (trial_media_lora.py: mlresearch.training_image_transformer on
                    Z-Image-Turbo, mlresearch.training_video on Wan2.2-TI2V-5B; no staging engine, no download)
  preconditions()   {name: {"ok", "detail"}} of their `needs` (read only: nothing pulled here), to merge into
                    trial_plan.preconditions(); SKIP_TEXT says why a trial is skipped, with the command that fixes it
  prepare()         pulls / builds the stand-in images BEFORE the timed part (the owner approved about 1.5 GB of
                    downloads, 2026-12-11); the trials themselves never pull
  cleanup()         removes any container a trial left (they are labelled carlegid.trial=1; each trial removes its own)

Every trial writes <out>/<trial>.facts.json (collect="facts") and <out>/<trial>/switch_verdicts.jsonl, which
scripts/trials/adopt.py reads after the run.

    python scripts/trials/plan_cpu_extra.py --prepare      # pull / build the images (minutes, once)
    python scripts/trials/plan_cpu_extra.py --list         # the specs, the estimate, the preconditions
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for folder in (HERE.parents[1], HERE):                         # the repository root: media_preconditions reads engine.*
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import standins  # noqa: E402
from trial_plan import CPU, GPU, Ctx, Trial  # noqa: E402

STAGING_SETS = ("interface.artifact_list_guess=true",)        # gpu_trials()' staging engine


def _script(name: str) -> str:
    return str(HERE / name)


def _command(name: str, trial: str):
    def build(c: Ctx) -> list[str]:
        return [c.python, _script(name), "--facts", str(c.facts(trial)), "--out", str(c.out / trial),
                "--python", c.python]
    return build


CPU_EXTRA: tuple[Trial, ...] = (
    Trial("cpu-switch-checks", "switches", "three default-off switches without a model, off and on", CPU, 5, 1,
          "interface.notify_interrupted_turns, python.drop_elsewhere, agent.verified_results_retry_exec measured in "
          "the engine's code (no engine started); adopt / keep_off by fixed rules",
          _command("trial_switch_checks.py", "cpu-switch-checks")),
    Trial("cpu-opt-in-checks", "switches", "the opt-in switches exercised, not assumed", CPU, 8, 2,
          "39 opt-in switches: their focused tests and live checks (the app in-process, signed webhooks to a real "
          "loopback receiver); each stays opt-in, its check is written as its result",
          _command("trial_opt_in_checks.py", "cpu-opt-in-checks")),
    Trial("cpu-matrix", "channels", "the Matrix channel against a real Conduit homeserver", CPU, 5, 2,
          "registration, pairing, a group room ignored, text / picture / encrypted events, a reply with a card",
          _command("trial_matrix.py", "cpu-matrix"), needs=("podman", "standin_matrix")),
    Trial("cpu-ldap", "FEAT-20", "LDAP sign-in against a real OpenLDAP", CPU, 5, 2,
          "integrations.ldap.enabled / start_tls (certificate verified) / create_accounts / group_map_all",
          _command("trial_ldap.py", "cpu-ldap"), needs=("podman", "standin_ldap")),
    Trial("cpu-oidc", "FEAT-20", "OIDC sign-in against a real Keycloak", CPU, 8, 3,
          "integrations.oidc.enabled / create_accounts / group_map_all through Keycloak's own login form",
          _command("trial_oidc.py", "cpu-oidc"), needs=("podman", "standin_oidc")),
    Trial("cpu-ssh-remote", "PC-3.3", "a remote folder over SSH against a real OpenSSH server", CPU, 5, 2,
          "allow-list, the host-key step, remote sandbox detection, a command and file work over SSH, unbinding",
          _command("trial_ssh_remote.py", "cpu-ssh-remote"),
          reduced="a local OpenSSH container instead of a second PC (the same protocol, not the same network)",
          needs=("podman", "standin_ssh")),
    Trial("cpu-container-ab", "PC-3.1", "the session container against bubblewrap, no model", CPU, 20, 10,
          "six v2 tasks' agent commands replayed in both arms, 2 repetitions: tasks lost, share in the container, "
          "median slowdown, start time; adopt / keep_off by the plan's thresholds",
          _command("trial_container_ab.py", "cpu-container-ab"),
          reduced="the commands an agent runs, replayed without the model (about 10 min instead of 1 h); the "
                  "thresholds apply to command times, which is stricter than turn times",
          needs=("podman", "bench_image")),
)

GPU_EXTRA: tuple[Trial, ...] = (
    Trial("gpu-artifact-list", "interface.artifact_list_guess", "a list asked as an artifact is made as a tracker",
          GPU, 15, 12, "the words part (10 list requests, 12 naming another kind) and 10 live list requests on the "
          "staging engine: at least 8 trackers and no other kind changed",
          lambda c: [c.python, _script("trial_artifact_list.py"), "--facts", str(c.facts("gpu-artifact-list")),
                     "--out", str(c.out / "gpu-artifact-list"), "--engine", c.engine, "--model", c.model],
          pause="yield", staging=True, needs=("model", "staging")),
    Trial("gpu-media-lora", "FEAT-15", "image / video LoRA on this computer's single-file models", GPU, 15, 9,
          "a capped tiny run of the real image worker per family (Z-Image-Turbo in fp8 storage, 256 px, 12 steps; "
          "Wan2.2-TI2V-5B Q8_0 GGUF, 256 px x 17 frames, 10 steps; rank 4): adopt when it exits 0, writes the "
          "adapter, the examples' loss falls and the card keeps 256 MB free",
          lambda c: [c.python, _script("trial_media_lora.py"), "--facts", str(c.facts("gpu-media-lora")),
                     "--out", str(c.out / "gpu-media-lora"), "--python", c.python,
                     "--training-python", c.training_python],
          reduced="a dozen steps on 4 generated images / 2 clips: it shows the base loads, trains within 8 GB and "
                  "saves an adapter, not the adapter's quality",
          quiet=True, needs=("media_python", "media_models"),
          switches=("mlresearch.training_image_transformer", "mlresearch.training_video"),
          cannot_show="the quality of an adapter (hundreds of steps); Flux / SD3 / Wan 2.1 (no model of theirs here)"),
)

STANDIN_NEEDS = {"standin_matrix": "matrix", "standin_ldap": "ldap", "standin_oidc": "oidc", "standin_ssh": "ssh"}
_PREPARE = "python scripts/trials/plan_cpu_extra.py --prepare"
SKIP_TEXT = {
    **{need: f"the {name} stand-in image is not here: run `{_PREPARE}` (approved downloads, never by a trial)"
       for need, name in STANDIN_NEEDS.items()},
    "bench_image": f"the image {standins.BENCH_IMAGE} is not here: run `{_PREPARE}` (it builds it from "
                   f"{standins.BENCH_BASE})",
    "podman": "podman is not installed",
    "media_python": "no training Python with torch, diffusers, transformers, peft, safetensors, gguf and "
                    "sentencepiece (mcb-dev has them; nothing is installed by the runner)",
    "media_models": "Z-Image-Turbo or Wan2.2-TI2V-5B is not in ~/00_MODELLI_LLM with its text encoder and VAE (the "
                    "runner never downloads a model)",
}


def cpu_trials() -> tuple[Trial, ...]:
    return CPU_EXTRA


def gpu_trials() -> tuple[Trial, ...]:
    return GPU_EXTRA


def estimate() -> dict:
    return {"cpu_expected_min": round(sum(t.estimate_min for t in CPU_EXTRA)),
            "cpu_max_min": round(sum(t.cap_min for t in CPU_EXTRA)),
            "gpu_expected_min": round(sum(t.estimate_min for t in GPU_EXTRA)),
            "gpu_max_min": round(sum(t.cap_min for t in GPU_EXTRA))}


def media_preconditions(ctx=None, probe=None) -> dict[str, dict]:
    """The media LoRA trial's needs: a training Python with its modules, the two single-file models (read only:
    their headers)."""
    import trial_media_lora as media

    from engine.domains.science.mlresearch.training.kinds import media_local

    pythons = [getattr(ctx, "training_python", "") or "", *map(str, media.MEDIA_PYTHONS)]
    python = media.media_python(pythons, probe)
    found = {"media_python": {"ok": bool(python), "detail": f"training Python with {', '.join(media.MODULES)}: "
                                                            f"{python or 'none of ' + ', '.join(filter(None, pythons))}"}}
    problems = []
    for family, folder in media.MODELS.items():
        try:
            if media_local.read_local(folder)["family"] != family:
                problems.append(f"{folder.name}: not {family}")
        except (OSError, ValueError) as exc:
            problems.append(f"{folder.name}: {exc}")
    found["media_models"] = {"ok": not problems, "detail": "; ".join(problems) or
                             ", ".join(str(folder) for folder in media.MODELS.values())}
    return found


def preconditions(present=None, which=shutil.which, ctx=None, probe=None,
                  media: bool | None = None) -> dict[str, dict]:
    """{need: {"ok", "detail"}}: podman and the images the trials run, and (with the runner's ctx, a probe or
    media=True) the media trial's Python and models (read only)."""
    have_podman = bool(which("podman"))
    present = present or (lambda image: have_podman and standins.image_present(image))
    found = {"podman": {"ok": have_podman, "detail": "podman (the stand-ins and the session container)"}}
    for need, name in STANDIN_NEEDS.items():
        image = standins.STANDINS[name].run_image
        found[need] = {"ok": bool(present(image)), "detail": f"the {name} stand-in image {image}"}
    found["bench_image"] = {"ok": bool(present(standins.BENCH_IMAGE)),
                            "detail": f"the session container's image {standins.BENCH_IMAGE}"}
    if not (media if media is not None else (ctx is not None or probe is not None)):
        return found
    try:
        found.update(media_preconditions(ctx, probe))
    except Exception as exc:                                    # noqa: BLE001 - a broken check is a missing need
        found.update({need: {"ok": False, "detail": f"check failed: {exc}"} for need in ("media_python",
                                                                                         "media_models")})
    return found


def prepare(run=subprocess.run, log=print) -> dict:
    """Before the timed part: every stand-in image and the bench image pulled or built; {image: what happened}."""
    return standins.prepare_images(None, run=run, log=log, bench=True)


def cleanup(run=subprocess.run) -> list[str]:
    """Removes the trial containers still here (labelled); the names removed."""
    left = standins.left_behind(run)
    for name in left:
        try:
            standins.podman("rm", "-f", "-t", "5", name, run=run, timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass
    return left


def describe() -> dict:
    rows = [{"id": t.id, "item": t.item, "lane": t.lane, "estimate_min": t.estimate_min, "cap_min": t.cap_min,
             "needs": list(t.needs), "reduced": t.reduced, "checks": t.checks} for t in (*CPU_EXTRA, *GPU_EXTRA)]
    return {"trials": rows, "estimate": estimate(), "preconditions": preconditions(media=True),
            "staging_sets": list(STAGING_SETS)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--prepare", action="store_true", help="pull / build the stand-in images (before the run)")
    parser.add_argument("--list", action="store_true", help="the specs, the estimate and the preconditions (JSON)")
    parser.add_argument("--cleanup", action="store_true", help="remove trial containers left behind")
    args = parser.parse_args(argv)
    if args.prepare:
        done = prepare()
        print(json.dumps(done, indent=1))
        return 0 if not any(row["error"] for row in done.values()) else 1
    if args.cleanup:
        print(json.dumps({"removed": cleanup()}))
        return 0
    print(json.dumps(describe(), indent=1))
    return 0



if __name__ == "__main__":
    sys.exit(main())
