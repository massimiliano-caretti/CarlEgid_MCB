"""
The "AI / ML Research" domain agent: design, train, evaluate and compare neural networks on the user's GPU — the
method around the Python pack, Mathematics and run_python: an experiment registry per project, statistics over
several seeds, GPU budgets computed before a run, training as background jobs with early stop, LoRA / QLoRA
fine-tuning, dataset leakage checks, architecture arithmetic, profiling, reproducibility reports and licences.

Golden rule: every number in an answer comes from a run, a log or a tool's computation (engine/domains/science/mlresearch, the
helpers in the training Python, nvidia-smi), never estimated by the model. Files are read WITHOUT running code from
them (safetensors / GGUF / ONNX headers, PyTorch zip checkpoints through a restricted unpickler); pickle checkpoints
from unknown sources are never loaded nor downloaded; training never evicts the chat model without the user's OK
(ml_free_vram always asks). Writing the paper from the registry belongs to the Academic agent; proofs to Mathematics.
Offered only in the turns that need it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PROGRAM, PYTHON, Dependency
from engine.domains.science.mlresearch.tools import AGENT_TOOLS, ARXIV, HF_DOWNLOAD, HF_INFO

TRAIN_ENV = "in the training Python (mlresearch.python, else agent.python_executable): "


def _pip(package: str) -> dict:
    return {"any": TRAIN_ENV + f"pip install {package}"}


def _python(key: str, label: str, module: str, purpose: str, licence: str, package: str, url: str,
            install: dict | None = None, oses: tuple[str, ...] = ()) -> Dependency:
    # probed in the training Python, where the helpers run (the agent's Python only when mlresearch.python is empty)
    return Dependency(key, label, PYTHON, module, purpose, licence, install or _pip(package), url=url, oses=oses,
                      python_setting="mlresearch.python")


AGENT = load_agent(
    Path(__file__).with_name("mlresearch.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        _python("torch", "PyTorch", "torch", "training, profiling (torch.profiler), the measured toy model", "BSD-3-Clause",
                "torch", "https://pytorch.org",
                install={"linux": TRAIN_ENV + "pip install torch --index-url https://download.pytorch.org/whl/cu124 "
                                              "(NVIDIA; CPU only: .../whl/cpu)",
                         "windows": TRAIN_ENV + "pip install torch --index-url "
                                                "https://download.pytorch.org/whl/cu124 (NVIDIA; CPU only: .../whl/cpu)",
                         "macos": TRAIN_ENV + "pip install torch (Apple Silicon GPU through MPS)"}),
        _python("safetensors", "safetensors", "safetensors", "safe checkpoints in the training scripts (CarlEgid reads "
                "their headers itself)", "Apache-2.0", "safetensors", "https://github.com/huggingface/safetensors"),
        _python("transformers", "Transformers", "transformers", "pretrained models and LoRA bases", "Apache-2.0",
                "transformers", "https://huggingface.co/docs/transformers"),
        _python("peft", "PEFT", "peft", "LoRA / QLoRA adapters (scripts/training/train_lora.py)", "Apache-2.0", "peft",
                "https://huggingface.co/docs/peft"),
        _python("accelerate", "Accelerate", "accelerate", "device placement of the LoRA training", "Apache-2.0",
                "accelerate", "https://huggingface.co/docs/accelerate"),
        _python("datasets", "Datasets", "datasets", "Hugging Face datasets in the training scripts", "Apache-2.0",
                "datasets", "https://huggingface.co/docs/datasets"),
        # 4-bit QLoRA: bitsandbytes has CUDA builds for Linux and Windows; macOS (MPS) trains LoRA in bf16 / fp16
        _python("bitsandbytes", "bitsandbytes", "bitsandbytes", "4-bit QLoRA and 8-bit Adam (NVIDIA)", "MIT",
                "bitsandbytes", "https://github.com/bitsandbytes-foundation/bitsandbytes",
                oses=("linux", "windows")),
        # optional fine-tuning backends (scripts/training/lora_backends.py, --backend liger | unsloth): never installed
        # by CarlEgid; a plan that asks for a missing one says so with these commands
        _python("liger_kernel", "Liger Kernel (optional)", "liger_kernel", "fused Triton kernels for the liger "
                "fine-tuning backend (NVIDIA / AMD)", "BSD-2-Clause", "liger-kernel",
                "https://github.com/linkedin/Liger-Kernel", oses=("linux", "windows")),
        _python("unsloth", "Unsloth (optional)", "unsloth", "the unsloth fine-tuning backend, in an environment of "
                "its own (it pins torch / transformers); unsloth_zoo is LGPL-3.0", "Apache-2.0", "unsloth unsloth_zoo",
                "https://github.com/unslothai/unsloth",
                install={"any": "conda create -n carlegid_unsloth python=3.11 -y && conda run -n carlegid_unsloth "
                                "python -m pip install unsloth unsloth_zoo (then --python that environment)"},
                oses=("linux", "windows")),
        _python("pyarrow", "PyArrow", "pyarrow", "reads .parquet / .arrow / .feather datasets and Hugging Face "
                "dataset folders", "Apache-2.0", "pyarrow", "https://arrow.apache.org"),
        _python("mlflow", "MLflow (optional)", "mlflow", "the MLflow UI over the registry CarlEgid writes "
                "(mlflow ui --backend-store-uri <project>/mlruns); CarlEgid itself does not need it", "Apache-2.0",
                "mlflow", "https://mlflow.org"),
        _python("tensorboard", "TensorBoard (optional)", "tensorboard", "SummaryWriter logs in the user's scripts "
                "(CarlEgid reads the event files itself)", "Apache-2.0", "tensorboard",
                "https://www.tensorflow.org/tensorboard"),
        _python("fvcore", "fvcore", "fvcore", "FLOP counts of real PyTorch modules (a second check of ml_arch)",
                "Apache-2.0", "fvcore", "https://github.com/facebookresearch/fvcore"),
        _python("torchinfo", "torchinfo", "torchinfo", "layer summaries of real PyTorch modules", "MIT", "torchinfo",
                "https://github.com/TylerYep/torchinfo"),
        _python("scipy", "SciPy", "scipy", "an independent check of the statistics in scripts", "BSD-3-Clause",
                "scipy", "https://scipy.org"),
        _python("statsmodels", "statsmodels", "statsmodels", "mixed models / multiple-comparison procedures in "
                "scripts", "BSD-3-Clause", "statsmodels", "https://www.statsmodels.org"),
        _python("onnxruntime", "ONNX Runtime", "onnxruntime", "running exported .onnx models (CarlEgid reads the "
                "graph itself)", "MIT", "onnxruntime", "https://onnxruntime.ai"),
        Dependency("nvidia_smi", "nvidia-smi (NVIDIA driver)", PROGRAM, "nvidia-smi", "measures the free VRAM before "
                   "every budget and run", "NVIDIA driver licence (free)",
                   {"linux": "install the NVIDIA driver (Ubuntu: sudo ubuntu-drivers install)",
                    "windows": "install the NVIDIA driver (https://www.nvidia.com/Download/index.aspx)"},
                   url="https://developer.nvidia.com/nvidia-system-management-interface", oses=("linux", "windows")),
    ),
    online=(HF_INFO, HF_DOWNLOAD, ARXIV),
)
