"""
Whose each file is, with the evidence that says it (evidence.py). An owner is ("person", id) (a legacy profile),
("account", user id), ("system", "") or UNATTRIBUTED; a file whose evidence names two different owners is unattributed
too (never a guess). What a legacy profile made is that profile's, what is a user's own is the user's account's
(engine/storage/media_accounts.py), the rest CarlEgid's.

    a chat's folder of before    the chat's database: its person's, or CarlEgid's
    an artifact                  its chat's owner; made outside a chat: CarlEgid's (as a new one is now)
    a saved voice                named after a profile (its name or its record's words): the profile's; else its
                                 account's
                                 (named after the account holder, or saved by them: its record's user); other folders
                                 of voices/: CarlEgid's. Every file of a voice (its sample, record, engine clips,
                                 the copies in its .trash) goes where its record goes
    the avatar's material        a file named for a profile: that profile's; CarlEgid's head: CarlEgid's; the rest: the
                                 reference profile's
    a route's cache              CarlEgid's; the slice viewer's voxels: their chat's owner (the chat named in its record)
    a meeting recording          the account that recorded it (its meta.json, else its chat's account)
    a photo memory, a wallpaper, a bench copy, the voice-tone readings   their user's account (the bench's and the
                                 readings' "owner": the framework owner's); the guest's, an unknown user's: CarlEgid's
    a camera clip, a FIT copy    the account of the chats that name it; else the framework owner's (the cameras, the
                                 watch: the automatic import)
    CarlEgid's proposals and test runs   the same content as a profile's file or picture: the profile's; else CarlEgid's
    ComfyUI's and stray files    in order: one of a profile's identity pictures; the same content as a file already in a
                                 home's media folder, or as a chat's file; the profile's name
                                 in the picture's prompt (its PNG metadata, ComfyUI's history) or in its path; a picture
                                 it was made from that is one of the profile's; the chats that name it; CarlEgid's
                                 own test runs and folders (SYSTEM_PREFIXES, SYSTEM_FOLDERS); else unattributed
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from engine.core import persons
from engine.maintenance.media_migration.evidence import SYSTEM, Evidence, prompt_of, sha256
from engine.maintenance.media_migration.sources import Source

UNATTRIBUTED = ("unattributed", "")
# CarlEgid's own checks and benchmarks (Claude sessions, the photo preset bench): the system's, unless a picture
# shows a legacy profile (its name in the prompt or path, or made from one of its pictures)
SYSTEM_PREFIXES = ("confronto_flux", "carlegid_check", "carlegid_i76", "photo_preset_bench", "photo_bench_",
                   "music_i76")
SYSTEM_FOLDERS = ("proposals", "test_runs")     # CarlEgid's own proposals (their screenshots) and measurement runs
AVATAR_SYSTEM = ("carlegid_head.npz",)


@dataclass(frozen=True)
class Attribution:
    owner: tuple[str, str]
    source: str                   # the evidence, in words


def _one(owners: set[tuple[str, str]], why: str) -> Attribution | None:
    if len(owners) == 1:
        return Attribution(next(iter(owners)), why)
    if len(owners) > 1:
        return Attribution(UNATTRIBUTED, f"{why}: several owners ({len(owners)})")
    return None


def _person(evidence: Evidence, person_id: str | None, why: str) -> Attribution | None:
    return Attribution(("person", person_id), why) if person_id else None


def _main(evidence: Evidence) -> tuple[str, str]:
    """The companion pictures' profile: the Entity's profile folder an earlier layout left, else CarlEgid's."""
    return ("person", persons.MAIN) if persons.MAIN in persons.folders(evidence.data_dir) else SYSTEM


def _of_chat(evidence: Evidence, chat: str) -> Attribution:
    owner = evidence.owner_of_chat(chat)
    return Attribution(owner, f"conversation {chat}") if owner else Attribution(UNATTRIBUTED, f"chat {chat} not found")


def _by_content(source: Source, evidence: Evidence, digest: str, comfy_input: Path | None) -> Attribution | None:
    path = source.path
    found = _person(evidence, evidence.identity.get(digest), "same content as the profile's identity picture")
    if found:
        return found
    found = _one(set(evidence.home_hashes.get(digest) or set()), "the same content is already in its home's media")
    if found:
        return found
    chats = evidence.hashes.get(digest) or set()
    found = _one({evidence.owner_of_chat(chat) for chat in chats if evidence.owner_of_chat(chat)},
                 "same content as a file of " + ", ".join(sorted(chats)[:3]))
    if found:
        return found
    words, loads = prompt_of(path) if path.suffix.lower() == ".png" else ("", [])
    words = " ".join(part for part in (words, evidence.history.get(path.name, "")) if part)
    found = _person(evidence, evidence.person_named(words), "the profile's name in the picture's prompt")
    if found:
        return found
    for name in loads:
        made_from = comfy_input / name if comfy_input is not None else None
        try:
            named = evidence.identity.get(sha256(made_from)) if made_from is not None and made_from.is_file() else None
        except OSError:
            named = None
        if named:
            return Attribution(("person", named), f"made from the profile's picture {name}")
    return None


def _by_words(source: Source, evidence: Evidence) -> Attribution | None:
    found = _person(evidence, evidence.person_named(str(source.relative).replace("_", " ")), "the profile's name in its path")
    if found:
        return found
    chats = set(evidence.mentions.get(str(source.path), set())) | set(evidence.mentions.get(source.path.name, set()))
    found = _one({evidence.owner_of_chat(chat) for chat in chats if evidence.owner_of_chat(chat)},
                 "named in the chats " + ", ".join(sorted(chats)[:3]))
    if found:
        return found
    text = str(source.relative).lower()
    if any(prefix in text for prefix in SYSTEM_PREFIXES):
        return Attribution(SYSTEM, "CarlEgid's own test run (its name)")
    if source.kind == "stray" and source.key in SYSTEM_FOLDERS:
        return Attribution(SYSTEM, f"CarlEgid's own {source.key} folder")
    return None


def _of_user(evidence: Evidence, user: str, what: str) -> Attribution:
    account = evidence.account(user)
    if account:
        return Attribution(account, f"{what} of user {account[1]}: his account")
    return Attribution(SYSTEM, f"{what} of {user or 'the guest'} (no account of his here)")


def _record(path: Path) -> dict:
    import json

    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _of_voice(source: Source, evidence: Evidence) -> Attribution:
    """A saved voice's file (its sample, record, engine clips; in .trash too): by the voice's name and record."""
    user = source.key
    if not evidence.account(user):
        return Attribution(SYSTEM, f"voices folder {user}")
    name = source.path.name.split(".", 1)[0]
    record = _record(source.path.with_name(f"{name}.json"))
    words = " ".join(str(record.get(key) or "") for key in ("name", "consent_note", "source", "note"))
    named = evidence.person_named(name.replace("_", " ")) or evidence.person_named(words)
    if named:
        return Attribution(("person", named), f"a voice named after the profile ({name})")
    if evidence.holder_named(f"{name.replace('_', ' ')} {words}", user):
        return Attribution(("account", user), f"a voice named after the account holder ({name})")
    saver = str(record.get("user_id") or user)
    return Attribution(evidence.account(saver) or ("account", user), f"a voice saved by the account ({name})")


def _of_recording(source: Source, evidence: Evidence) -> Attribution:
    chat_folder = Path(*source.path.parts[:len(source.path.parts) - len(source.relative.parts)])
    record = _record(chat_folder / source.relative.parts[0] / "meta.json")      # <chat>/<recording>/meta.json
    user = str(record.get("user_id") or evidence.chat_users.get(source.key) or "owner")
    return _of_user(evidence, user, "a meeting recording")


def _viewer_chat(source: Source) -> str:
    """The chat a cached slice view was made in (its <token>.json record), "" when unknown."""
    import json

    try:
        record = json.loads(source.path.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(record.get("conversation_id") or "") if isinstance(record, dict) else ""


def _of_place(source: Source, evidence: Evidence, digest: str, comfy_root: Path | None) -> Attribution | None:
    """The features' own folders of before (sources.PLACES), CarlEgid's proposals and test runs."""
    kind = source.kind
    if kind == "recordings":
        return _of_recording(source, evidence)
    if kind == "presence":
        return _of_user(evidence, source.path.stem, "the voice-tone readings")
    if kind == "memory_photos":
        return _of_user(evidence, source.key if source.key != "guest" else "", "a photo memory")
    if kind == "appearance":
        return _of_user(evidence, source.path.stem if source.path.stem != "guest" else "", "the wallpaper")
    if kind == "electronics":
        return _of_user(evidence, source.key, "a bench copy")
    if kind in ("cameras", "garmin"):
        chats = set(evidence.mentions.get(str(source.path), set())) | set(evidence.mentions.get(source.path.name, set()))
        accounts = {evidence.account(evidence.chat_users.get(chat)) for chat in chats} - {None}
        found = _one(accounts, "named in the chats " + ", ".join(sorted(chats)[:3]))
        return found or _of_user(evidence, "owner", "his cameras' archive" if kind == "cameras"
                                 else "his watch's copy (the automatic import)")
    if kind in ("proposals", "test_runs"):
        comfy_input = Path(comfy_root) / "input" if comfy_root else None
        return _by_content(source, evidence, digest, comfy_input) or \
            Attribution(SYSTEM, f"CarlEgid's own {kind.replace('_', ' ')}")
    return None


def attribute(source: Source, evidence: Evidence, digest: str, comfy_root: Path | None = None) -> Attribution:
    kind = source.kind
    if kind in ("workspace", "files"):
        return _of_chat(evidence, source.key)
    found = _of_place(source, evidence, digest, comfy_root)
    if found is not None:
        return found
    if kind == "artifacts":
        chat, _user = evidence.artifacts.get(source.key, ("", ""))
        if chat:
            return _of_chat(evidence, chat)
        return Attribution(SYSTEM, "artifact made outside a chat" if source.key in evidence.artifacts
                           else "artifact without a record")
    if kind == "voices":
        return _of_voice(source, evidence)
    if kind == "avatar":
        if source.path.name in AVATAR_SYSTEM:
            return Attribution(SYSTEM, "CarlEgid's own 3D head")
        named = evidence.person_named(source.path.stem.replace("_", " "))
        if named:
            return Attribution(("person", named), "the profile's name in the head's file name")
        return Attribution(_main(evidence), "the companion pictures' profile (the reference one)")
    if kind == "cache":
        chat = _viewer_chat(source) if source.key == "medimaging" else ""
        owner = evidence.owner_of_chat(chat) if chat else None
        return Attribution(owner, f"the slice view of conversation {chat}") if owner else \
            Attribution(SYSTEM, "an earlier version's patched voices (regenerable)" if source.key == "piper_aligned"
                        else "a route's regenerable cache")
    comfy_input = Path(comfy_root) / "input" if comfy_root else None
    return _by_content(source, evidence, digest, comfy_input) or _by_words(source, evidence) or \
        Attribution(UNATTRIBUTED, "no evidence")


__all__ = ["AVATAR_SYSTEM", "Attribution", "SYSTEM_PREFIXES", "UNATTRIBUTED", "attribute"]
