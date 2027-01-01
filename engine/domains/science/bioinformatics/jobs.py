"""
The bioinformatics programs as jobs: one program run, sandboxed with the network OFF, in a NEW folder of the chat's
outputs (never overwriting), with

  - the free-disk check BEFORE starting: the free space of the outputs folder must be at least
    bioinformatics.disk_factor x the size of the inputs, and never under bioinformatics.min_free_gb
    (hardware-agnostic: relative to the data, the floor is only a safety margin);
  - the program's version recorded (its own --version / -version output) and a provenance.json next to the results:
    program, version, arguments, inputs (size, modification time, SHA-256 of the files up to HASH_LIMIT_BYTES),
    outputs, exit code, duration, the sandbox used;
  - nothing of the user's readable except the declared inputs, the local databases folder (bioinformatics.data_dir)
    and the program's own installation; only the job folder writable.

The executables are looked up through engine/core/program_paths.which (PATH, tools.extra_program_dirs, the
carlegid_tools conda environment, ~/.local/opt). Which programs exist and how the user installs them on each OS is
declared in the agent (engine/domains/science/bioinformatics/agent.py); CarlEgid never installs any.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.domains.science.bioinformatics import BioError, bio_settings
from engine.storage import output_names
from engine.core.service_views import SettingsView

HASH_LIMIT_BYTES = 256 * 1024 * 1024        # larger inputs: size + modification time only (hashing would take long)
MAX_OUTPUT_CHARS = 6000


@dataclass(frozen=True)
class Program:
    executable: str                # the command the model names
    dependency: str                # key of the agent's Dependency that installs it
    version_args: tuple[str, ...]  # () = no safe version flag (the version is then "not reported")
    purpose: str


PROGRAMS: dict[str, Program] = {p.executable: p for p in (
    Program("blastn", "blast", ("-version",), "nucleotide similarity search (local databases)"),
    Program("blastp", "blast", ("-version",), "protein similarity search"),
    Program("blastx", "blast", ("-version",), "translated nucleotide vs protein search"),
    Program("tblastn", "blast", ("-version",), "protein vs translated nucleotide search"),
    Program("makeblastdb", "blast", ("-version",), "builds a local BLAST database from FASTA"),
    Program("mafft", "mafft", ("--version",), "multiple sequence alignment"),
    Program("muscle", "muscle", ("-version",), "multiple sequence alignment"),
    Program("clustalo", "clustalo", ("--version",), "multiple sequence alignment"),
    Program("hmmscan", "hmmer", ("-h",), "protein domains against Pfam (local hmmpress-ed Pfam-A.hmm)"),
    Program("hmmsearch", "hmmer", ("-h",), "profile search in a sequence database"),
    Program("hmmbuild", "hmmer", ("-h",), "builds a profile HMM from an alignment"),
    Program("hmmpress", "hmmer", ("-h",), "prepares an HMM database for hmmscan"),
    Program("fastqc", "fastqc", ("--version",), "read quality control report"),
    Program("fastp", "fastp", ("--version",), "read trimming and QC"),
    Program("multiqc", "multiqc", ("--version",), "one report from many QC outputs"),
    Program("seqkit", "seqkit", ("version",), "FASTA / FASTQ statistics and manipulation"),
    Program("bwa", "bwa", (), "short-read mapping (bwa mem)"),
    Program("bowtie2", "bowtie2", ("--version",), "short-read mapping"),
    Program("bowtie2-build", "bowtie2", ("--version",), "bowtie2 index"),
    Program("minimap2", "minimap2", ("--version",), "long / short read and assembly mapping"),
    Program("samtools", "samtools", ("--version",), "SAM / BAM / CRAM: sort, index, stats, depth"),
    Program("bcftools", "bcftools", ("--version",), "variant calling and VCF / BCF handling"),
    Program("bedtools", "bedtools", ("--version",), "genome arithmetic, coverage"),
    Program("salmon", "salmon", ("--version",), "RNA-seq transcript quantification"),
    Program("kallisto", "kallisto", ("version",), "RNA-seq pseudo-alignment quantification"),
    Program("iqtree2", "iqtree", ("--version",), "maximum-likelihood phylogenetic trees"),
    Program("iqtree", "iqtree", ("--version",), "maximum-likelihood phylogenetic trees"),
    Program("FastTree", "fasttree", (), "approximate maximum-likelihood trees"),
    Program("snpEff", "snpeff", ("-version",), "offline variant annotation (local database)"),
    Program("kraken2", "kraken2", ("--version",), "metagenomic read classification (local database)"),
    Program("metaphlan", "metaphlan", ("--version",), "metagenomic profiling (local database)"),
    Program("snakemake", "snakemake", ("--version",), "workflows: run, dry-run (-n), lint"),
    Program("nextflow", "nextflow", ("-version",), "workflows (local pipelines only: the network is off)"),
    Program("primer3_core", "primer3", ("--about",), "primer design"),
    Program("boltz", "boltz", (), "local protein structure prediction (GPU)"),
)}


def program(name: str) -> Program:
    found = PROGRAMS.get(str(name or "").strip())
    if found is None:
        raise BioError(f"program {name!r} is not one the agent runs: {', '.join(sorted(PROGRAMS))}")
    return found


def executable(name: str, settings: Any = None) -> str:
    """The full path of a program ("" when it is not installed)."""
    from engine.core.platform.program_paths import which

    if name == "boltz":
        configured = str(bio_settings(settings).boltz_executable or "").strip()
        if configured:
            path = Path(os.path.expanduser(configured))
            return str(path) if path.is_file() and os.access(path, os.X_OK) else ""
    found = which(name)
    return str(found) if found else ""


def program_prefix(path: str) -> Path:
    """The installation an executable belongs to (…/env/bin/samtools -> …/env): readable by the sandboxed job."""
    real = Path(os.path.realpath(path))
    return real.parent.parent if real.parent.name == "bin" else real.parent


# --- disk -----------------------------------------------------------------------------------------------------

def disk_check(inputs: list[Path], folder: Path, settings: Any = None) -> dict:
    """{"ok", "free_gb", "needed_gb", "inputs_gb", "text"}: enough free space for the job (checked BEFORE it starts)."""
    options = bio_settings(settings)
    folder.mkdir(parents=True, exist_ok=True)
    total = sum(p.stat().st_size for p in inputs if p.is_file())
    total += sum(f.stat().st_size for p in inputs if p.is_dir() for f in p.rglob("*") if f.is_file())
    free = shutil.disk_usage(folder).free
    needed = max(float(options.disk_factor) * total, float(options.min_free_gb) * 1024 ** 3)
    gb = 1024 ** 3
    ok = free >= needed
    text = (f"Disk: {free / gb:.2f} GB free in {folder}, inputs {total / gb:.3f} GB, needed "
            f"{needed / gb:.2f} GB ({options.disk_factor:g} x inputs, at least {options.min_free_gb:g} GB)")
    return {"ok": ok, "free_gb": round(free / gb, 3), "needed_gb": round(needed / gb, 3),
            "inputs_gb": round(total / gb, 4), "text": text}


def free_folder(parent: Path, stem: str) -> Path:
    return output_names.free_folder(parent, output_names.clean_stem(stem, "job", limit=60, dots=False))


# --- provenance -----------------------------------------------------------------------------------------------------

def file_fingerprint(path: Path) -> dict:
    stat = path.stat()
    entry = {"path": str(path), "bytes": stat.st_size,
             "modified": dt.datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")}
    if path.is_file() and stat.st_size <= HASH_LIMIT_BYTES:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        entry["sha256"] = digest.hexdigest()
    elif path.is_file():
        entry["sha256"] = f"not computed (larger than {HASH_LIMIT_BYTES // 1024 ** 2} MB)"
    return entry


def write_provenance(folder: Path, record: dict) -> Path:
    target = output_names.free_file(folder, "provenance", ".json", mkdir=False)
    target.write_text(json.dumps(record, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return target


def version_line(output: str) -> str:
    for line in (output or "").splitlines():
        text = line.strip()
        if text and re.search(r"\d+\.\d+", text):
            return text[:200]
    return (output or "").strip().splitlines()[0][:200] if (output or "").strip() else "not reported"


async def run_program(context: Any, name: str, args: list[str], inputs: list[Path], label: str = "") -> dict:
    """
    Runs one program in a new job folder of the chat's outputs. Returns {"ok", "folder", "output", "version",
    "provenance", "files", "disk", "code"}; BioError when it cannot start (not installed, not enough disk).
    """
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    services: SettingsView = context.services
    settings = services.settings
    options = bio_settings(settings)
    spec = program(name)
    path = executable(name, settings)
    if not path:
        raise BioError(f"{name} is not installed")
    outputs = context.workspace / "outputs"
    disk = await asyncio.to_thread(disk_check, inputs, outputs, settings)     # walks input folders: off the loop
    if not disk["ok"]:
        raise BioError("not started: not enough free disk. " + disk["text"] + ". Free some space or point the job at "
                       "a smaller input; nothing was written.")
    folder = free_folder(outputs, f"bio_{label or name}")
    data_dir = Path(os.path.expanduser(str(options.data_dir)))
    readable = [program_prefix(path)] + list(inputs) + ([data_dir] if data_dir.exists() else [])
    timeout = float(options.program_timeout_s)
    started = dt.datetime.now()
    version = "not reported"
    if spec.version_args:
        probe = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, writable=[folder], cwd=folder,
                         network=False, include_project=False, timeout_s=60)
        run = await run_sandboxed(probe, [path, *spec.version_args], folder, 60, workspace=context.workspace,
                                  label=f"{name} version")
        version = version_line(run.output)
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, writable=[folder], cwd=folder, network=False,
                    include_project=False, timeout_s=timeout, gpu=name == "boltz")
    run = await run_sandboxed(plan, [path, *[str(a) for a in args]], folder, timeout, workspace=context.workspace,
                              label=f"bioinformatics {name}")
    finished = dt.datetime.now()
    created = sorted(p for p in folder.rglob("*") if p.is_file())
    # SHA-256 of inputs up to HASH_LIMIT_BYTES each: seconds of disk reading, kept off the event loop
    fingerprints = await asyncio.to_thread(lambda: [file_fingerprint(p) for p in inputs if p.exists()])
    record = {"program": name, "executable": path, "version": version, "arguments": [str(a) for a in args],
              "inputs": fingerprints, "job_folder": str(folder),
              "started": started.isoformat(timespec="seconds"), "finished": finished.isoformat(timespec="seconds"),
              "seconds": round((finished - started).total_seconds(), 2), "exit_code": run.code,
              "exit_reason": run.exit_reason or "", "network": "off", "sandbox": plan.profile,
              "outputs": [str(p.relative_to(folder)) for p in created], "disk_check": disk["text"]}
    provenance = write_provenance(folder, record)
    text = run.output or ""
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS // 3] + "\n[...]\n" + text[-2 * MAX_OUTPUT_CHARS // 3:]
    if run.exit_reason == EXIT_TIMEOUT:
        text += f"\nStopped after {timeout:g} s (bioinformatics.program_timeout_s)."
    note = run.note()
    return {"ok": run.code == 0 and not run.exit_reason, "code": run.code, "folder": folder, "output": text,
            "note": note, "version": version, "provenance": provenance, "files": created, "disk": disk}


def environment_yaml(args: dict) -> str:
    """
    A conda environment file for the project (bio_export environment): conda-forge + bioconda, the programs' package
    names and other packages, no versions pinned (the jobs' provenance.json files record the versions used).
    """
    packages = {"blast": "blast", "hmmer": "hmmer", "iqtree": "iqtree", "fasttree": "fasttree", "snpeff": "snpeff",
                "primer3": "primer3"}
    lines = [f"name: {re.sub(r'[^A-Za-z0-9_.-]', '_', str(args.get('name') or 'bioinfo-project'))}",
             "channels:", "  - conda-forge", "  - bioconda", "dependencies:"]
    python = str(args.get("python") or "3.11")
    lines.append(f"  - python={python}")
    for name in args.get("programs") or []:
        spec = PROGRAMS.get(str(name))
        package = packages.get(spec.dependency, spec.dependency) if spec else str(name)
        lines.append(f"  - {package}")
    for library in args.get("python_packages") or []:
        lines.append(f"  - {library}")
    lines.append("# Created by CarlEgid. Pin the versions recorded in the jobs' provenance.json files for an exact "
                 "re-run (conda env create -f environment.yml).")
    return "\n".join(lines) + "\n"
