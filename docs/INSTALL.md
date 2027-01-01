# Installing CarlEgid

## In one step (Linux, macOS, Windows)

| System | Do this |
|---|---|
| Windows | open the folder **`WINDOWS`** and double-click **`Install CarlEgid.cmd`** |
| macOS | open the folder **`MAC_OS`** and double-click **`Install CarlEgid.command`** (or `LINUX/install.sh` in Terminal) |
| Linux | `LINUX/install.sh` in a terminal |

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
installer is `scripts/install/setup_carlegid.py`, the same on every system; `LINUX/install.sh` and
`WINDOWS/support/bootstrap.ps1` only find or install conda and start it.

## Other ways

Four ways, one result: the engine and the web interface on this computer, models from Ollama (or CarlEgid's own
llama.cpp backend), data in a folder of your own that upgrades never touch. Nothing installs or downloads a model
or a voice for you: you pick them. A llama.cpp build is fetched only after you confirm it (Settings > Models, or the
one-step installer's plan).

| Way | Command | Python packages | Data and settings |
|---|---|---|---|
| Script (Linux, macOS) | `scripts/install/install_engine.sh` | conda environments, exact pins (`--hashes`: hash-locked) | `data/` of the folder |
| Script (Windows) | `WINDOWS\support\install_engine.ps1` | as above | `data\` of the folder |
| Homebrew (macOS, Linux) | `brew install <tap>/carlegid` | a virtual environment, hash-locked | `~/Library/Application Support/CarlEgid` (Linux: `~/.local/share/carlegid`) |
| winget (Windows) | `winget install CarlEgid.CarlEgid` | asked at the first `carlegid` run, hash-locked | `%LOCALAPPDATA%\CarlEgid` |
| Docker (Linux, server) | `scripts/install/server_install.sh` (or `docker compose -f scripts/install/docker/compose.yaml up -d --build`) | in the image, hash-locked | the `carlegid-state` volume |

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
`MAC_OS/homebrew/carlegid.rb.in`, with the release archive's URL and SHA-256. It installs Python 3.12,
ripgrep and the release tree; `brew install ollama` (or the Ollama app) gives the models, `brew install llama.cpp`
a Metal build for CarlEgid's own backend.

## Windows (winget)

`winget install CarlEgid.CarlEgid` also installs Python 3.12 and Ollama (its dependencies). The first `carlegid`
run asks before it installs the Python packages into `%LOCALAPPDATA%\CarlEgid\venv`. The manifests come from
`WINDOWS/winget/*.yaml.in`, filled by the same release script (check them with
`winget validate --manifest <folder>`).

## Server install in one command

On a Linux server with Docker and its compose plugin (2.24 or newer):

```bash
scripts/install/server_install.sh --dry-run     # the plan: nothing is changed
scripts/install/server_install.sh               # install, or update after `git pull` (running it twice is fine)
scripts/install/server_install.sh --status      # the containers and their health
scripts/install/server_install.sh --stop        # stop them; the data stay
```

What it does:
- **GPU or not.** With an NVIDIA GPU (`nvidia-smi` answers) and the NVIDIA Container Toolkit it adds
  `compose.nvidia.yaml`; a GPU without the toolkit runs on the CPU and says so (install the toolkit, then run it again
  with `--gpu auto`). `--gpu nvidia` or `--gpu none` decides by hand. AMD and Intel: the compose files of the next
  section.
- **Ollama.** When an Ollama already answers on `127.0.0.1:11434` it is used (`compose.host-ollama.yaml`: only
  `engine` and `interface` start); otherwise the `ollama` service starts beside them. `--ollama-url URL` points at
  another one. No model is downloaded: pull one yourself (the command is printed at the end).
- **Ports.** 8780 (engine), 8781 (interface), 8782 (AppliCE); `--engine-port`, `--interface-port`,
  `--artifacts-port` change them. A port taken by another program stops the install before anything starts.
- **Safe by default.** CarlEgid listens only on the server's own loopback. Open it from your computer through SSH:
  `ssh -L 8781:127.0.0.1:8781 <user>@<server>`, then http://127.0.0.1:8781. The first account created from the
  server (or through that tunnel) becomes the owner (administrator). `--lan` lets the other devices of the local
  network in, over HTTPS, each with an account made with your invite code (Settings > Users and network); the Internet
  is always refused. `--no-lan` closes it again.
- **Its choices** are kept in `scripts/install/docker/.env` (never versioned): a flag changes one, the others stay.
  The container's `settings.local.yaml` (in the state volume) gets them at the first start; later a start writes into
  it only a choice that changed (a new port, `--lan`, `--no-lan`), line by line, so everything else in that file,
  Settings' own changes included, stays yours.
- **Data** live in the Docker volume `carlegid_carlegid-state` (chats, settings, logs). `--stop` and updates never
  remove it; only `docker volume rm` would.
- **Update:** `git pull`, then `scripts/install/server_install.sh`: the image is rebuilt, the containers are
  recreated, the data stay. (Settings > Updates cannot change a container's program files: they belong to root.)

Before the first real install on a new machine, `scripts/ci/docker_smoke.sh` checks the whole path on other ports
(18780-18782) as its own Compose project, then removes it: 12-20 minutes the first time (the image build), 3-5 with
the build cached. It is run by hand, never on GitHub.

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
  computer: add `-f scripts/install/docker/compose.host-ollama.yaml` and start only `engine interface`.
- Host networking: CarlEgid sees this computer's loopback as in a normal install, so the owner at this computer
  keeps every power and other devices still need an account. Docker Desktop (macOS, Windows) has no GPU for Linux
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

Its second user is the **NLI stage of the document check** (`knowledge.claim_nli`, off by default): each sentence of
a document answer is read with its closest excerpt sentences by `mDeBERTa-v3-base-xnli-multilingual` (MIT; Hugging
Face `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7`, about 560 MB), so a name swapped for another one of
the documents is flagged too. Put the folder `mDeBERTa-v3-base-xnli-multilingual` in your models folder (or point
`knowledge.claim_nli_model` at it; CarlEgid never downloads it) and set `knowledge.claim_nli: true`. It runs on the
CPU only (about half a second per answer on a busy 20-thread CPU, 1.2 s at the 95th percentile, about 5 s for its
first start), and the check stays as before, with the reason in the log, when the environment or the model is missing.

## Optional: a shared vector store (PostgreSQL + pgvector)

The document collections live in the local index (SQLite) by default. A collection may instead be kept in a
PostgreSQL server with the pgvector extension, so that several computers or accounts search the same collection
(`knowledge.pgvector`, off by default; nothing is imported or started while it is off). The engine never imports a
Postgres client: a small helper runs in CarlEgid's own venv (the shared conda environments are not changed):

```bash
~/miniforge3/envs/chatbot_llm/bin/python -m venv --system-site-packages ~/.local/opt/carlegid-pg
~/.local/opt/carlegid-pg/bin/python -m pip install "psycopg[binary]" pgvector     # about 4 MB
```

A server on this computer, with the `pgvector/pgvector:pg17` Docker image (never pulled by the script), on
127.0.0.1:8805 only, its data in `<data>/pgvector`, its password generated into `<data>/pgvector/password` (mode 600):

```bash
python scripts/launch/pgvector_local.py --check
python scripts/launch/pgvector_local.py --start          # --status, --stop [--remove]; --settings prints the block
```

Then set `knowledge.pgvector: true` and choose the store: `knowledge.vector_store: pgvector` for every collection, or
one collection at a time with `python scripts/dev/vector_store_copy.py use <collection> pgvector`. A collection kept
there is copied after every indexing run of its folders (`push` / `pull` copy it by hand, both ways, idempotent,
never deleting the side they read); another computer reads it with `vector_store_copy.py link <its collection>
<namespace>`. Another server: `knowledge.pgvector_dsn` WITHOUT a password (a DSN with one is refused) and its password
in `knowledge.pgvector_password_file` (a file only you may read). Whenever the server cannot answer, the local index
answers the search, and the log says why, once.
