# Installing CarlEgid

## In one step (Linux, macOS, Windows)

| System | Do this |
|---|---|
| Windows | double-click **`Install CarlEgid.cmd`** |
| macOS | double-click **`Install CarlEgid.command`** (or `./install.sh` in Terminal) |
| Linux | `./install.sh` in a terminal |

It looks at the computer (system, memory, free disk, GPU), shows one plan with every download and its size, asks
**one** question, then does everything:
- Miniforge, when no conda is found: into your user folder, no administrator rights;
- CarlEgid's two Python environments, with the exact, hash-checked package versions;
- git (and bubblewrap on Linux) and Ollama, when missing;
- the official llama.cpp build for your graphics card, when none on the computer suits it: the plan names it with
  its size and MIT licence, and it goes into its own folder, never over a build in use (`--no-llamacpp` leaves it
  out; Settings > Models offers it later too);
- a chat model that fits your GPU (`qwen3.5:9b` with 8 GB or more, else `qwen3.5:4b`) and the `bge-m3` embedding model;
- the browser runtime of the web tools;
- the `carlegid` command and the icon;
- then it starts CarlEgid, checks that it answers, and opens it.

Run it again to repair or update: what is there is kept, your data and your `config/settings.local.yaml` values are
never changed (only missing keys are added). Options: `--yes` (no question), `--dry-run` (only the plan),
`--model NAME`, `--no-models`, `--no-llamacpp`, `--no-start`, `--profile minimal|coding`. Log: `data/logs/install.log`. The
installer is `scripts/install/setup_carlegid.py`, the same on every system; `install.sh` and
`scripts/install/bootstrap.ps1` only find or install conda and start it.

## Other ways

Four ways, one result: the engine and the web interface on this computer, models from Ollama (or CarlEgid's own
llama.cpp backend), data in a folder of your own that upgrades never touch. Nothing installs or downloads a model
or a voice for you: you pick them. A llama.cpp build is fetched only after you confirm it (Settings > Models, or the
one-step installer's plan).

| Way | Command | Python packages | Data and settings |
|---|---|---|---|
| Script (Linux, macOS) | `scripts/install/install_engine.sh` | conda environments, exact pins (`--hashes`: hash-locked) | `data/` of the folder |
| Script (Windows) | `scripts\install\install_engine.ps1` | as above | `data\` of the folder |
| Homebrew (macOS, Linux) | `brew install <tap>/carlegid` | a virtual environment, hash-locked | `~/Library/Application Support/CarlEgid` (Linux: `~/.local/share/carlegid`) |
| winget (Windows) | `winget install CarlEgid.CarlEgid` | asked at the first `carlegid` run, hash-locked | `%LOCALAPPDATA%\CarlEgid` |
| Docker (Linux) | `docker compose -f scripts/install/docker/compose.yaml up -d --build` | in the image, hash-locked | the `carlegid-state` volume |

"Hash-locked": `requirements/engine.hashes.txt` with `pip --require-hashes`, so a downloaded package whose SHA-256
differs from the one locked at release time is refused. Then open `carlegid open`, or http://127.0.0.1:8781.

## Linux and macOS (script)

```bash
scripts/install/install_engine.sh --dry-run     # the plan, nothing run
scripts/install/install_engine.sh --hashes      # Miniforge needed: https://github.com/conda-forge/miniforge
scripts/install/install_cli.sh                  # the `carlegid` command
carlegid open
```

## Homebrew

The formula comes from a tap; `scripts/release/package_manifests.py` writes it at each release from
`scripts/install/homebrew/carlegid.rb.in`, with the release archive's URL and SHA-256. It installs Python 3.12,
ripgrep and the release tree; `brew install ollama` (or the Ollama app) gives the models, `brew install llama.cpp`
a Metal build for CarlEgid's own backend.

## Windows (winget)

`winget install CarlEgid.CarlEgid` also installs Python 3.12 and Ollama (its dependencies). The first `carlegid`
run asks before it installs the Python packages into `%LOCALAPPDATA%\CarlEgid\venv`. The manifests come from
`scripts/install/winget/*.yaml.in`, filled by the same release script (check them with
`winget validate --manifest <folder>`).

## Docker

```bash
docker compose -f scripts/install/docker/compose.yaml up -d --build                     # CPU
docker compose -f scripts/install/docker/compose.yaml -f scripts/install/docker/compose.nvidia.yaml up -d --build
RENDER_GID=$(getent group render | cut -d: -f3) \
  docker compose -f scripts/install/docker/compose.yaml -f scripts/install/docker/compose.rocm.yaml up -d --build
RENDER_GID=$(getent group render | cut -d: -f3) \
  docker compose -f scripts/install/docker/compose.yaml -f scripts/install/docker/compose.intel.yaml up -d --build
docker compose -f scripts/install/docker/compose.yaml exec ollama ollama pull qwen3.5:4b
```

- Three services from one image: `engine`, `interface`, and `ollama` beside them. Ollama already runs on this
  computer: start only `engine interface`.
- Host networking: CarlEgid sees this computer's loopback as in a normal install, so the owner at this computer
  keeps his powers and other devices still need an account. Docker Desktop (macOS, Windows) has no GPU for Linux
  containers on a Mac: use Homebrew there.
- The image runs as the unprivileged user `carlegid`, its program files owned by root. Its health check is
  `GET /api/version`.
- Your folders: copy `scripts/install/docker/compose.override.example.yaml` to `compose.override.yaml`, set
  `CARLEGID_MODELS_DIR` and `CARLEGID_LLAMACPP_DIR`, and add `-f scripts/install/docker/compose.override.yaml`.
- NVIDIA needs the NVIDIA Container Toolkit. AMD needs ROCm's kernel driver (`/dev/kfd`). Intel uses Vulkan through
  Mesa (`VULKAN=1` image).

## GPUs beyond Ollama: CarlEgid's own llama-server

With `llamacpp.binary: ""`, CarlEgid looks for the llama.cpp builds already on this computer and uses the one that
suits its GPU (`engine/llm/backends/llamacpp/builds.py`):

| GPU | Backend, best first | Release asset (b&lt;N&gt; = build number) |
|---|---|---|
| NVIDIA | CUDA, Vulkan | `llama-b<N>-bin-ubuntu-cuda-*-x64.tar.gz`, `llama-b<N>-bin-win-cuda-*-x64.zip` |
| AMD | ROCm (HIP), Vulkan | `llama-b<N>-bin-ubuntu-rocm-*-x64.tar.gz`, `llama-b<N>-bin-win-rocm-*-x64.zip`, `...-vulkan-x64` |
| Intel | SYCL (oneAPI), Vulkan | `llama-b<N>-bin-ubuntu-sycl-fp16-x64.tar.gz`, `llama-b<N>-bin-win-sycl-x64.zip`, `...-vulkan-x64` |
| Apple | Metal | `llama-b<N>-bin-macos-arm64.tar.gz`, or `brew install llama.cpp` |
| none | CPU | `llama-b<N>-bin-ubuntu-x64.tar.gz`, `llama-b<N>-bin-win-cpu-x64.zip` |
| ARM64 (DGX Spark, Windows on ARM) | CUDA, Vulkan, CPU | `llama-b<N>-bin-ubuntu-cuda-*-arm64.tar.gz`, `...-vulkan-arm64`, `llama-b<N>-bin-ubuntu-arm64.tar.gz`, `llama-b<N>-bin-win-*-arm64.zip` |

The builds come from https://github.com/ggml-org/llama.cpp/releases. Unpack one and add its folder to
`llamacpp.build_dirs`. CarlEgid also looks on the PATH, in `~/llama.cpp`, in Homebrew's and winget's folders, in
`/opt/llama.cpp*` and in `~/.local/opt/llama.cpp*`. Among builds of the same backend, the newest (`b<N>`) is used. Settings > Models shows the GPU found, the build in use and its backend. When the right build is
missing, it offers it: the official build, its size and licence, and a button. Nothing is downloaded until you
confirm; the files' SHA-256 is checked, they go into CarlEgid's own folder (`~/.local/share/carlegid/llama.cpp/<tag>`
on Linux), and a folder that already holds a build is never written into. A CUDA build follows the driver's CUDA
version (from `nvidia-smi`); on Linux the CUDA runtime archive is added only when the computer has no CUDA libraries.
`llamacpp.accelerator` forces a backend (`vulkan`, `cpu`, ...). A set `llamacpp.binary` is always used as it is.

Memory, card by card (Settings > Models > llama.cpp, and More > System > Live metrics): NVIDIA from `nvidia-smi`; AMD
from sysfs (`mem_info_vram_*`; an APU such as Strix Halo adds its GTT share, the RAM it may map); Intel Arc from the
xe or i915 driver's sysfs, else `xpu-smi`, else "unknown"; Apple and DGX Spark (unified memory, where `nvidia-smi`
says `[N/A]`) a share of the RAM. With two or more NVIDIA cards llama-server spreads the layers over them by their
free memory (`--split-mode layer --tensor-split ... --main-gpu ...`, when the build lists the flags), and the VRAM
reserve grows by 768 MB per extra card. One card: the command line is the same as before.

## Optional: the media environment (carlegid_media)

Some media helpers run in their own Python environment, `carlegid_media`: a virtual environment over the agent's
environment (`chatbot_agent`), so torch, torchvision and pillow come from there and nothing is installed twice.

```bash
~/miniforge3/envs/chatbot_agent/bin/python -m venv --system-site-packages ~/miniforge3/envs/carlegid_media
~/miniforge3/envs/carlegid_media/bin/python -m pip install -r requirements/media.txt
```

Its first user is **Granite-Docling v2** (IBM, Apache-2.0), the reader for hard documents: tables kept as tables,
formulas, scans, layout. It is off by default. To use it:

1. put the model folder `granite-docling-v2-500m` (Hugging Face `ibm-granite/granite-docling-v2-500m`) in your models
   folder (`paths.models_dir`), or point `knowledge.granite_docling_model` at it; CarlEgid never downloads it;
2. set `knowledge.granite_docling: true`. The document index then reads with it the PDF pages whose text layer is
   poor or missing, and the scanned pages and images before Tesseract. `knowledge.pdf_extractor: granite_docling`
   reads every page of every PDF with it; `knowledge.ocr: granite_docling` uses it alone for OCR.

It uses the GPU when 3 GB of VRAM are free when it starts (`knowledge.granite_docling_device`), else the CPU, which
is much slower (minutes per page on a busy CPU). When the environment or the model is missing, or the helper fails,
the usual readers (pypdf, pdftotext, Tesseract, the vision model) take over and the log says why, once.
