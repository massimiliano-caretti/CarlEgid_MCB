"""
CarlEgid's own avatar instance (engine/integrations/avatar_instance.py): every operation goes to the private instance, never
to the owner's studio (8765) unless an url is set on purpose; started muted with the configured photo, its own port and its 3D
state under CarlEgid's data folder; a dead instance started again; stopped with the engine; a missing program leaves
the drawn companion (no exception).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.integrations import avatar_instance, avatar_photo


# --------------------------------------------------------------------------- #
# Fakes: a process and an avatar app that answers once started
# --------------------------------------------------------------------------- #

class FakeProcess:
    def __init__(self, line, **options):
        self.line, self.options, self.pid, self.code = line, options, 424242, None

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        return self.code


@pytest.fixture
def world(monkeypatch, tmp_path):
    spawned, alive, posts, killed = [], {"up": False}, [], []

    def spawn(line, **options):
        process = FakeProcess(line, **options)
        spawned.append(process)
        alive["up"] = True
        return process

    async def answers(url):
        return alive["up"] and url == "http://127.0.0.1:8786"

    async def operation(url, name, arguments, timeout):
        posts.append((url, name, arguments))
        return {"ok": True}

    def kill(pid, force=True):
        killed.append((pid, force))
        for process in spawned:
            process.code = -15
        alive["up"] = False
    monkeypatch.setattr(avatar_instance, "answers", answers)
    monkeypatch.setattr(avatar_instance, "operation", operation)
    monkeypatch.setattr(avatar_instance, "kill_tree", kill)
    monkeypatch.setattr(avatar_instance.program_paths, "which", lambda name: f"/opt/bin/{name}")
    monkeypatch.setattr(avatar_instance, "POLL_S", 0.0)
    instance = avatar_instance.AvatarInstance(spawn=spawn)
    monkeypatch.setattr(avatar_instance, "INSTANCE", instance)
    photo = tmp_path / "configured.png"
    photo.write_bytes(b"png")
    head = tmp_path / "configured_head.npz"
    head.write_bytes(b"npz")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data"), integrations={"avatar_photo": {
        "enabled": True, "photo": str(photo), "head_3d": str(head)}})
    return SimpleNamespace(instance=instance, spawned=spawned, alive=alive, posts=posts, killed=killed,
                           settings=settings, photo=photo, head=head, data=tmp_path / "data")


# --------------------------------------------------------------------------- #
# The URL: CarlEgid's own instance, never the studio's
# --------------------------------------------------------------------------- #

def test_every_operation_and_the_embed_page_go_to_the_private_instance():
    settings = SimpleNamespace(integrations={"avatar_photo": {"enabled": True}})
    assert avatar_photo.base_url(settings) == "http://127.0.0.1:8786"
    assert avatar_photo.view(settings, True)["embed_url"] == "http://127.0.0.1:8786/embed"
    assert "8765" not in avatar_photo.view(SimpleNamespace(integrations={}), False)["embed_url"]
    other = SimpleNamespace(integrations={"avatar_photo": {"port": 8899}})
    assert avatar_photo.base_url(other) == "http://127.0.0.1:8899"
    chosen = SimpleNamespace(integrations={"avatar_photo": {"url": "http://127.0.0.1:8765/"}})   # only on purpose
    assert avatar_photo.base_url(chosen) == "http://127.0.0.1:8765"


def test_the_versioned_defaults_never_point_at_the_studio():
    from engine.core.settings.integration_sections import AvatarPhotoSection

    assert AvatarPhotoSection().url == "" and AvatarPhotoSection().port == 8786
    assert avatar_photo.DEFAULTS["url"] == "" and avatar_photo.DEFAULTS["port"] == 8786


# --------------------------------------------------------------------------- #
# The lifecycle: start, restart, stop
# --------------------------------------------------------------------------- #

def test_started_muted_with_the_photo_its_port_and_carlegids_own_storage(world):
    assert asyncio.run(avatar_photo.ready(world.settings))
    (process,) = world.spawned
    assert process.line == [f"/opt/bin/{avatar_instance.COMMAND}", "serve", "--host", "127.0.0.1", "--port", "8786", "--mute",
                            "--image", str(world.photo.resolve())]
    storage = process.options["env"][avatar_instance.STORAGE_ENV]
    assert storage == str((world.data / "avatar_photo" / "heads").resolve())
    assert f".local/share/{avatar_instance.COMMAND}" not in storage                   # never the studio's own folder
    assert avatar_instance.CONFIG_ENV not in process.options["env"]
    assert process.options["cwd"] == str((world.data / "avatar_photo").resolve())
    assert (world.data / "run" / "avatar_photo.pid").read_text().strip() == "424242"
    # the saved 3D head loaded read-only, then the photograph shown again
    assert [name for _, name, _ in world.posts] == ["load_avatar_3d", "set_mode"]
    assert world.posts[0][2] == {"path": str(world.head.resolve())} and world.posts[1][2] == {"mode": "2d"}
    assert asyncio.run(avatar_photo.ready(world.settings)) and len(world.spawned) == 1   # running: not again


def test_a_dead_instance_is_started_again_and_stopped_with_the_engine(world):
    assert asyncio.run(avatar_photo.ready(world.settings))
    world.spawned[0].code, world.alive["up"] = 1, False                  # it died
    assert asyncio.run(avatar_photo.ready(world.settings)) and len(world.spawned) == 2
    asyncio.run(world.instance.stop())
    assert world.killed == [(424242, False)] and not world.instance.running()
    assert not (world.data / "run" / "avatar_photo.pid").exists()
    assert asyncio.run(avatar_photo.ready(world.settings)) is False and len(world.spawned) == 2   # shutting down


def test_a_missing_program_leaves_the_drawn_companion(world, monkeypatch):
    monkeypatch.setattr(avatar_instance.program_paths, "which", lambda name: None)
    assert asyncio.run(avatar_photo.ready(world.settings)) is False
    assert asyncio.run(avatar_photo.send(world.settings, "get_state", {})) is None
    assert asyncio.run(avatar_photo.reachable(world.settings)) is False
    assert asyncio.run(avatar_photo.start(world.settings)) != "" and world.spawned == []


def test_off_or_without_a_carlegid_folder_nothing_starts(world):
    off = SimpleNamespace(paths=world.settings.paths, integrations={"avatar_photo": {"enabled": False}})
    assert asyncio.run(avatar_photo.ready(off)) is False and asyncio.run(avatar_photo.start(off)) == ""
    homeless = SimpleNamespace(integrations={"avatar_photo": {"enabled": True}})
    assert asyncio.run(avatar_photo.ready(homeless)) is False and world.spawned == []


def test_a_busy_port_is_not_taken_over(world, monkeypatch):
    async def answers(url):
        return True                                                     # another program answers there already
    monkeypatch.setattr(avatar_instance, "answers", answers)
    assert asyncio.run(avatar_photo.ready(world.settings)) is False and world.spawned == []


def test_an_url_set_on_purpose_is_used_and_never_started(world):
    chosen = SimpleNamespace(paths=world.settings.paths, integrations={"avatar_photo": {
        "enabled": True, "url": "http://127.0.0.1:9100"}})
    assert asyncio.run(avatar_photo.ready(chosen)) and world.spawned == []


def test_an_orphan_of_a_crashed_engine_is_stopped_only_when_it_is_ours(world, monkeypatch, tmp_path):
    pid_file = tmp_path / "avatar_photo.pid"
    pid_file.write_text("31337\n")
    monkeypatch.setattr(avatar_instance, "process_cmdline", lambda pid: ["/usr/bin/vim", "notes.txt"])
    assert world.instance.reap_orphan(pid_file, 8786) is False and world.killed == []
    pid_file.write_text("31337\n")
    monkeypatch.setattr(avatar_instance, "process_cmdline", lambda pid: [
        "/usr/bin/python3", f"/opt/bin/{avatar_instance.COMMAND}", "serve", "--port", "8786", "--mute"])
    assert world.instance.reap_orphan(pid_file, 8786) and world.killed == [(31337, False)]
    assert not pid_file.exists()
