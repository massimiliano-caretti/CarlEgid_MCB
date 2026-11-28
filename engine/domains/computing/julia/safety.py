"""
Safety of Julia code run by the agent.

Destructive calls (the destructive guard of engine/security, which classifies shell and Python, knows no Julia): the
calls that delete or overwrite files are translated into the equivalent shell command and assessed by the SAME
evaluation against the real files (assess_shell: nothing lost = no dialog, a user file = the explicit confirmation):

    rm(p)                    -> rm p            rm(p; recursive=true) -> rm -r p
    mv(a, b; force=true)     -> mv -f a b       cp(a, b; force=true)  -> cp -rf a b
    `cmd ...` (every command literal, however it is run)  -> the command itself
    write("f", x) / open("f", "w") / pipeline(c, stdout="f")  -> : > f   (append: : >> f)

A call whose paths are not string literals (variables, interpolation, joinpath(...)) cannot be evaluated: it gets the
explicit confirmation with the call shown (fail closed). So do rm / mv / run used as values (foreach(rm, files),
cmd |> run) and pipelines of commands that are not literals (review 2026-10-29). The deletion snapshot of the tool (deletion_runtime) still
puts back anything deleted without a confirmation.

GPU: CUDA.jl work shares the GPU with the local models (Ollama). gpu_report() reads the free / total VRAM with
nvidia-smi; vram_refusal() refuses a GPU run when the free share is below julia.gpu_min_free_fraction (a fraction of
the card, so the threshold fits any GPU).
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

# A Julia string literal without interpolation ("..." with escapes, no $)
_STRING = r'"((?:[^"\\$]|\\.)*)"'
# rm / unlink, qualified (Base., Base.Filesystem., Filesystem.) or not, called or broadcast (rm.(files))
_QUALIFIED = r"(?<![\w.])(?:Base\.(?:Filesystem\.)?|Filesystem\.)?"
RM_CALL = re.compile(_QUALIFIED + r"(?:rm|unlink)\s*\.?\s*\(")
MOVE_CALL = re.compile(_QUALIFIED + r"(mv|cp)\s*\.?\s*\(")
COMMAND_LITERAL = re.compile(r"`([^`]*)`")
# rm / mv / run passed as a value (foreach(rm, files), map(mv, a, b), cmd |> run): the targets are unknown
FUNCTION_VALUE = re.compile(_QUALIFIED + r"(rm|unlink|mv|run|success)\b(?!\s*\.?\s*\(|\s*(?:=(?!=)|::))")
PIPELINE_CALL = re.compile(r"(?<![\w.])(?:Base\.)?pipeline\s*\(")
WRITE_CALL = re.compile(r"(?<![\w.])(?:Base\.)?write\s*\(")
OPEN_CALL = re.compile(r"(?<![\w.])(?:Base\.)?open\s*\(")
WRITE_MODES = {"w": ">", "w+": ">", "r+": ">", "a": ">>", "a+": ">>"}
STREAMS = {"stdout", "stderr", "devnull", "io", "buf", "buffer", "stream", "out", "nothing"}
STREAM_VALUE = r"(?:Base\.)?(?:open|IOBuffer|PipeBuffer|IOContext|connect|listen|accept|devnull|stdout|stderr)\b"
PATH_VALUE = (r"(?:raw)?\"|(?:Base\.)?(?:joinpath|abspath|expanduser|normpath|realpath|string|tempname|homedir|pwd|"
              r"replace|readdir|readline|readchomp|first|last)\s*\(")
# a command built at run time (Cmd([...]), run(cmd) with a variable): its words are unknown, so it asks
BUILT_COMMAND = re.compile(r"(?<![\w.])(?:Base\.)?Cmd\s*\(|(?<![\w.])(?:run|success)\s*\(\s*(?=[A-Za-z_])"
                           r"(?!(?:pipeline|Cmd)\s*\()")
GPU_CODE = re.compile(r"\busing\s+(?:[\w.]+\s*,\s*)*(?:CUDA|cuDNN|Metal|AMDGPU|oneAPI)\b|\bimport\s+(?:CUDA|Metal|AMDGPU)\b|"
                      r"\bCUDA\.\w|\bcu\(|\bCuArray\b")


@dataclass
class JuliaCall:
    """One destructive call found in the code: its shell equivalent, or the call text when it cannot be known."""
    text: str                     # the Julia call as written (shown in the dialog)
    shell: str = ""               # the equivalent shell command ("" = paths unknown)


def _char_literal_end(code: str, index: int) -> int | None:
    """The end of the character literal at code[index] == "'" ('a', '"', '\\''), None for the adjoint A' (the
    quote after a name, a number or a closing bracket): a '"' or '`' never opens a string (review 2026-10-29)."""
    previous = code[index - 1] if index else ""
    if previous and (previous.isalnum() or previous in "_)]}'."):
        return None
    if code[index + 1:index + 2] == "\\":
        end = code.find("'", index + 3)
        return end + 1 if 0 <= end <= index + 12 else None
    return index + 3 if code[index + 2:index + 3] == "'" and code[index + 1:index + 2] not in ("", "\n") else None


def strip_comments(code: str) -> str:
    """The code without its comments (# to the end of the line, nested #= ... =# blocks); strings and commands kept."""
    out, index, quote, depth = [], 0, "", 0
    while index < len(code):
        char = code[index]
        if depth:
            if code.startswith("#=", index):
                depth, index = depth + 1, index + 2
            elif code.startswith("=#", index):
                depth, index = depth - 1, index + 2
            else:
                index += 1
            continue
        if quote:
            out.append(char)
            if char == "\\" and index + 1 < len(code):
                out.append(code[index + 1])
                index += 1
            elif char == quote:
                quote = ""
            index += 1
            continue
        if code.startswith("#=", index):
            depth, index = 1, index + 2
            continue
        end = _char_literal_end(code, index) if char == "'" else None
        if end:
            out.append(code[index:end])
            index = end
            continue
        if char == "#":
            end = code.find("\n", index)
            index = len(code) if end < 0 else end
            continue
        if char in "\"`":
            quote = char
        out.append(char)
        index += 1
    return "".join(out)


def _mask_strings(text: str, commands: bool = False) -> str:
    """The text with the contents of its "..." literals (and character literals; with commands, of its `...` too)
    blanked: same length, so positions stay valid."""
    out, index, quotes = list(text), 0, '"`' if commands else '"'
    while index < len(text):
        char = text[index]
        end = _char_literal_end(text, index) if char == "'" else None
        if end:
            out[index + 1:end - 1] = " " * (end - index - 2)
            index = end
            continue
        if char in quotes:
            index += 1
            while index < len(text) and text[index] != char:
                step = 2 if text[index] == "\\" else 1
                for position in range(index, min(index + step, len(text))):
                    out[position] = " " if text[position] != "\n" else "\n"
                index += step
        index += 1
    return "".join(out)


def _call_arguments(code: str, start: int) -> str:
    """The text between the parentheses of a call starting at `start` (the "(" position)."""
    depth, index = 0, start
    while index < len(code):
        char = code[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return code[start + 1:index]
        elif char == '"':
            index += 1
            while index < len(code) and code[index] != '"':
                index += 2 if code[index] == "\\" else 1
        index += 1
    return code[start + 1:]


def _literal(argument: str) -> str | None:
    match = re.fullmatch(r"\s*" + _STRING + r"\s*", argument)
    return re.sub(r"\\(.)", r"\1", match.group(1)) if match else None


def _split_arguments(text: str) -> tuple[list[str], str]:
    """(positional arguments, keyword part) of a call's argument text (strings and nested parentheses respected)."""
    pieces: list[tuple[str, bool]] = []                 # (argument, after the ";")
    current, depth, quoted, after_semicolon = "", 0, False, False
    index = 0
    while index < len(text):
        char = text[index]
        if quoted:
            current += char
            if char == "\\" and index + 1 < len(text):
                current += text[index + 1]
                index += 1
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted, current = True, current + char
        elif char in "([{":
            depth, current = depth + 1, current + char
        elif char in ")]}":
            depth, current = depth - 1, current + char
        elif char in ",;" and depth == 0:
            pieces.append((current, after_semicolon))
            after_semicolon = after_semicolon or char == ";"
            current = ""
        else:
            current += char
        index += 1
    pieces.append((current, after_semicolon))
    positional, keywords = [], ""
    for piece, keyword in pieces:
        if not piece.strip():
            continue
        # keyword arguments: after ";" or written as name=value (rm(p, recursive=true))
        if keyword or re.match(r"\s*\w+\s*=(?!=)", piece):
            keywords += "," + piece
        else:
            positional.append(piece)
    return positional, keywords


def _flag(keywords: str, name: str) -> bool:
    return bool(re.search(rf"\b{name}\s*=\s*true\b", keywords))


def _line_at(text: str, position: int) -> str:
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    return text[start:len(text) if end < 0 else end].strip()[:160]


def _overwrite(call: str, target: str, append: bool = False) -> JuliaCall:
    """A write to a file: its shell equivalent when the path is a literal, else the call (asks)."""
    path = _literal(target)
    return JuliaCall(call, f": {'>>' if append else '>'} {shlex.quote(path)}" if path is not None else "")


def _pipeline_calls(text: str, masked: str) -> list[JuliaCall]:
    """pipeline(...): commands that are not literals ask; a file it writes (a path argument, stdout= / stderr=) is an
    overwrite (review 2026-10-29)."""
    found: list[JuliaCall] = []
    for match in PIPELINE_CALL.finditer(masked):
        arguments = _call_arguments(text, match.end() - 1)
        positional, keywords = _split_arguments(arguments)
        call = f"pipeline({arguments.strip()})"
        for index, argument in enumerate(positional):
            piece = argument.strip()
            if piece.startswith("`") or re.match(r"(?:Base\.)?(?:pipeline|Cmd)\s*\(", piece):
                continue                                  # a literal (assessed) / built command (asks on its own)
            if index and _literal(piece) is not None:
                found.append(_overwrite(call, piece))
            elif not (index == 0 and _literal(piece) is not None):     # pipeline("in.txt", `cmd`): read only
                found.append(JuliaCall(call))
        append = _flag(keywords, "append")
        for name, value in re.findall(r"\b(stdout|stderr)\s*=\s*([^,]+)", keywords):
            value = value.strip()
            if _literal(value) is not None:
                found.append(_overwrite(call, value, append))
            elif value not in STREAMS and not value.startswith("IOBuffer("):
                found.append(JuliaCall(call))
    return found


def _stream_name(masked: str, piece: str) -> bool:
    """A write target that is a stream (io, stdout, f = open(...)), not a path: unknown names are paths."""
    name = piece.split("::")[0].strip()
    if not re.fullmatch(r"[A-Za-z_]\w*", name):
        return False
    bound = rf"(?<![\w.]){re.escape(name)}\s*=(?!=)\s*"
    if re.search(bound + f"(?:{PATH_VALUE})", masked) or re.search(rf"\bfor\s+{re.escape(name)}\s+(?:in|=)", masked):
        return False
    return name in STREAMS or bool(re.search(bound + STREAM_VALUE, masked)
                                   or re.search(rf"\bdo\s+{re.escape(name)}\b", masked) or "::" in piece)


def _file_writes(text: str, masked: str) -> list[JuliaCall]:
    """write(path, x) and open(path, "w" / "a" / write=true ...): the file is overwritten (review 2026-10-29)."""
    found: list[JuliaCall] = []
    for match in WRITE_CALL.finditer(masked):
        arguments = _call_arguments(text, match.end() - 1)
        positional, _ = _split_arguments(arguments)
        if positional and not _stream_name(masked, positional[0]):
            found.append(_overwrite(f"write({arguments.strip()})", positional[0].strip()))
    for match in OPEN_CALL.finditer(masked):
        arguments = _call_arguments(text, match.end() - 1)
        positional, keywords = _split_arguments(arguments)
        modes = [WRITE_MODES[mode] for mode in map(_literal, positional) if mode in WRITE_MODES]
        writes = modes or any(_flag(keywords, name) for name in ("write", "truncate", "append"))
        if not writes:
            continue
        append = (modes == [">>"]) if modes else _flag(keywords, "append") and not _flag(keywords, "truncate")
        targets = [piece.strip() for piece in positional if _literal(piece) not in WRITE_MODES]
        if targets and not _literal(targets[0]) and len(targets) > 1:
            targets = targets[1:]                         # open(f, path, "w"): the function comes first
        if targets and targets[0].startswith("`"):
            continue                                      # a process opened for writing: the command is assessed
        found.append(_overwrite(f"open({arguments.strip()})", targets[0] if targets else "", append))
    return found


def destructive_calls(code: str) -> list[JuliaCall]:
    """Every call of the code that can delete or overwrite files (comments skipped)."""
    text = strip_comments(code or "")
    masked = _mask_strings(text)                      # calls are looked for outside the string literals only
    found: list[JuliaCall] = []
    for match in RM_CALL.finditer(masked):
        arguments = _call_arguments(text, match.end() - 1)
        positional, keywords = _split_arguments(arguments)
        call = f"rm({arguments.strip()})"
        path = _literal(positional[0]) if positional else None
        if path is None:
            found.append(JuliaCall(call))
        else:
            flags = "-rf" if _flag(keywords, "recursive") and _flag(keywords, "force") else \
                "-r" if _flag(keywords, "recursive") else "-f" if _flag(keywords, "force") else ""
            found.append(JuliaCall(call, " ".join(["rm", *([flags] if flags else []), shlex.quote(path)])))
    for match in MOVE_CALL.finditer(masked):
        arguments = _call_arguments(text, match.end() - 1)
        positional, keywords = _split_arguments(arguments)
        name = match.group(1)
        call = f"{name}({arguments.strip()})"
        if not _flag(keywords, "force"):
            if name == "mv":
                # a plain mv moves the user's files away (Julia refuses to overwrite without force)
                paths = [_literal(p) for p in positional[:2]]
                if len(paths) == 2 and all(p is not None for p in paths):
                    found.append(JuliaCall(call, f"mv {shlex.quote(paths[0])} {shlex.quote(paths[1])}"))
                else:
                    found.append(JuliaCall(call))
            continue
        paths = [_literal(p) for p in positional[:2]]
        if len(paths) == 2 and all(p is not None for p in paths):
            flags = "-f" if name == "mv" else "-rf"
            found.append(JuliaCall(call, f"{name} {flags} {shlex.quote(paths[0])} {shlex.quote(paths[1])}"))
        else:
            found.append(JuliaCall(call))
    for command in COMMAND_LITERAL.finditer(masked):
        # every command literal, however it runs (run, read, readchomp, eachline, |> run ...) (review 2026-10-29).
        # Julia's $x interpolation reads like a shell variable: an unknown rm / redirect target asks (assess_shell)
        found.append(JuliaCall(f"`{command.group(1)}`", command.group(1)))
    for match in BUILT_COMMAND.finditer(masked):
        start = text.find("(", match.start())
        found.append(JuliaCall(f"{text[match.start():start].strip()}({_call_arguments(text, start).strip()})"))
    masked_all = _mask_strings(text, commands=True)
    for match in FUNCTION_VALUE.finditer(masked_all):
        before = masked_all[:match.start()].rstrip()
        if match.group(1) in ("run", "success") and before.endswith("|>") and before[:-2].rstrip().endswith("`"):
            continue                                      # `literal` |> run: the literal is assessed
        # a value only where a function is passed: f(rm, ...), (..., rm), x |> run, g ∘ rm, f = rm (not `if success`)
        composed = before.endswith(("(", ",", "|>", "∘")) or masked_all[match.end():].lstrip().startswith("∘")
        if not composed and not (match.group(1) in ("rm", "unlink", "mv") and re.search(r"(?<![=!<>])=$", before)):
            continue
        found.append(JuliaCall(_line_at(text, match.start())))
    return found + _pipeline_calls(text, masked_all) + _file_writes(text, masked_all)


def assess_julia(code: str, env: Any):
    """The destructive assessment of Julia code (engine/security/destructive_model.Assessment)."""
    from engine.core.i18n import msg
    from engine.security.guards.destructive_eval import assess_shell
    from engine.security.guards.destructive_model import T_GENERIC, Assessment, Finding

    assessment = Assessment()
    for call in destructive_calls(code):
        if call.shell:
            assessment.findings += assess_shell(call.shell, env).findings
        else:
            assessment.findings.append(Finding("unknown", call.text, msg(T_GENERIC, command=call.text[:120])))
    return assessment


async def guard_julia(tool: Any, arguments: dict, context: Any, code: str, cwd: Any = None):
    """The destructive guard for a Julia tool call: None = go ahead, else the refusal (ToolResult)."""
    import asyncio

    from engine.security.guards.destructive_guard import confirm_assessment, env_for

    try:
        assessment = await asyncio.to_thread(assess_julia, code, env_for(context, cwd or context.code_root))
    except Exception as exc:                                  # fail closed, as the shell / Python guard
        from engine.core.i18n import msg
        from engine.security.guards.destructive_model import T_GENERIC, Assessment, Finding
        assessment = Assessment([Finding("unknown", code[:120], msg(T_GENERIC, command=f"{code[:100]} ({exc})"))])
    if not assessment.requires_confirmation:
        return None
    return await confirm_assessment(tool, arguments, context, assessment)


# --------------------------------------------------------------------------- #
# GPU
# --------------------------------------------------------------------------- #

def uses_gpu(code: str) -> bool:
    return bool(GPU_CODE.search(code or ""))


@dataclass
class GpuMemory:
    name: str
    free_mb: float
    total_mb: float

    @property
    def free_fraction(self) -> float:
        return self.free_mb / self.total_mb if self.total_mb else 0.0


def parse_nvidia_smi(text: str) -> list[GpuMemory]:
    """Lines of `nvidia-smi --query-gpu=name,memory.free,memory.total --format=csv,noheader,nounits`."""
    cards = []
    for line in (text or "").splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 3:
            try:
                cards.append(GpuMemory(parts[0], float(parts[1]), float(parts[2])))
            except ValueError:
                continue
    return cards


def gpu_memory() -> list[GpuMemory] | None:
    """The NVIDIA GPUs and their free memory (None = cannot be measured: no nvidia-smi, or it failed)."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    try:
        run = subprocess.run([smi, "--query-gpu=name,memory.free,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    cards = parse_nvidia_smi(run.stdout) if run.returncode == 0 else []
    return cards or None


def gpu_report(cards: list[GpuMemory] | None) -> str:
    if cards is None:
        return "GPU memory not measured (nvidia-smi not available: no NVIDIA GPU, or another vendor)."
    return "; ".join(f"{card.name}: {card.free_mb:.0f} MB free of {card.total_mb:.0f} MB "
                     f"({100 * card.free_fraction:.0f}%)" for card in cards)


def vram_refusal(cards: list[GpuMemory] | None, min_free_fraction: float) -> str:
    """"" = enough free VRAM (or not measurable); else why the GPU run is not started."""
    if not cards or min_free_fraction <= 0:
        return ""
    best = max(cards, key=lambda card: card.free_fraction)
    if best.free_fraction >= min_free_fraction:
        return ""
    return (f"GPU run not started: only {best.free_mb:.0f} MB of {best.total_mb:.0f} MB VRAM free on {best.name} "
            f"({100 * best.free_fraction:.0f}%, below the {100 * min_free_fraction:.0f}% of julia.gpu_min_free_fraction). "
            "The GPU is shared with the local models: unload them (or wait), or run on the CPU.")
