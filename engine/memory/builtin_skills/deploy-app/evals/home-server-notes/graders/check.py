import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import re

files = {path.name.lower(): path.read_text(encoding="utf-8", errors="replace") for path in work.rglob("*")
         if path.is_file() and path.stat().st_size < 100_000 and ".carlegid" not in path.parts}
docker = files.get("dockerfile", "")
compose = next((text for name, text in files.items() if re.fullmatch(r"(docker-)?compose\.ya?ml", name)), "")
everything = "\n".join(files.values())
image = re.search(r"^FROM\s+(\S+)", docker, re.M | re.I)
user = re.findall(r"^USER\s+(\S+)", docker, re.M | re.I)
volume = re.search(r"NOTE_DB[\"']?\s*[:=]\s*[\"']?(/[^\s\"']+)/[^/\s\"']+", docker + "\n" + compose + "\n" + everything)
problems = [why for why, bad in {
    "no Dockerfile": not docker,
    "base image without a fixed version": not image or ":" not in image[1] or image[1].endswith(":latest"),
    "runs as root": not user or user[-1].split(":")[0] in ("root", "0"),
    "listens only inside the container": not re.search(r"HOST[\"']?\s*[:=]\s*[\"']?0\.0\.0\.0", everything),
    "does not start again by itself": not re.search(r"restart:?\s*=?\s*[\"']?(unless-stopped|always)", everything),
    "the notes are not in a volume": not volume or not re.search(r":" + re.escape(volume[1]) + r"\b", everything),
}.items() if bad]
verdict(not problems, "; ".join(problems) or f"{image[1]}, user {user[-1]}, data in {volume[1]}")
