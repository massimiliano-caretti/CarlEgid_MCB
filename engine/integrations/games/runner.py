"""
One run of a game: the scratch copy, Godot started in its sandbox, the bridge greeted with the run's token, every
command under the run's caps, and the game killed at the end, whatever happens.

    async with GameSession(project, folder, options) as game:
        game.info                          the bridge's hello: whitelist, limits, Godot version, physics fps
        await game.call("hold", action="jump", frames=10)
    game.end                               GameEnd: exit code, killed or not, crashed, error lines, output tail

Caps (RunOptions, from the games settings): wall-clock seconds of the whole episode (a watchdog kills the process
group at the deadline), commands per episode, the bridge's limits (frames per step and per episode, commands per
second). A project without a declaration of what it allows is refused; so is a run without bubblewrap unless
games.allow_unsandboxed (then the loopback TCP bridge with the token, limits only).
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import shutil
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from engine.integrations.games import game_sandbox, project_copy, whitelist
from engine.integrations.games.client import LINE_LIMIT, BridgeClient, BridgeError, open_tcp
from engine.integrations.games.protocol import Limits, bridge_line

START_TIMEOUT_S = 30.0
IMPORT_TIMEOUT_S = 180.0
STOP_GRACE_S = 3.0
ERROR_MARKS = ("SCRIPT ERROR", "ERROR:", "USER ERROR", "Parse Error")
STDERR_LINES = 200
QUIT_ERRORS = (BridgeError, asyncio.TimeoutError, ConnectionError, OSError)


class GameRefused(RuntimeError):
    """The run cannot start under the rules (no declaration, no sandbox, too big, no Godot): nothing was started."""


@dataclass
class RunOptions:
    godot: str
    seed: int = 0
    limits: Limits = field(default_factory=Limits)
    max_seconds: float = 120.0
    max_commands: int = 2000
    frames: bool = False
    allow_unsandboxed: bool = False
    declaration: dict | None = None           # the owner's declaration, for a game that has none
    keep_copy: bool = False
    max_project_bytes: int = 1024 * 1024 * 1024

    @classmethod
    def from_settings(cls, games, godot: str, **overrides) -> "RunOptions":
        values = dict(godot=godot, limits=Limits.from_settings(games), max_seconds=float(games.max_seconds),
                      max_commands=int(games.max_commands), frames=bool(games.frames),
                      allow_unsandboxed=bool(games.allow_unsandboxed), keep_copy=bool(games.keep_copy),
                      max_project_bytes=int(float(games.max_project_mb) * 1024 * 1024))
        values.update(overrides)
        return cls(**values)


@dataclass
class GameEnd:
    exit_code: int | None = None
    killed: bool = False                      # ended by CarlEgid (time limit, or it did not quit when asked)
    stopped_by_itself: bool = False           # it ended before CarlEgid ended it (a game over, or a crash)
    timed_out: bool = False
    errors: list[str] = field(default_factory=list)
    output_tail: list[str] = field(default_factory=list)

    @property
    def crashed(self) -> bool:
        """It ended by itself with a failure: a non-zero exit, or killed by a signal (a negative code)."""
        return self.stopped_by_itself and self.exit_code not in (0, None)


# --------------------------------------------------------------------------------------------------------------- #
# The session
# --------------------------------------------------------------------------------------------------------------- #

class GameSession:
    def __init__(self, project: Path, folder: Path, options: RunOptions):
        self.project = Path(project)
        self.folder = Path(folder)
        self.options = options
        self.copy = self.folder / "project"
        self.whitelist: whitelist.Whitelist | None = None
        self.refusals: list[str] = []
        self.sandboxed = False
        self.info: dict = {}
        self.end = GameEnd()
        self.client: BridgeClient | None = None
        self._process = None
        self._tasks: list[asyncio.Task] = []
        self._stderr: deque[str] = deque(maxlen=STDERR_LINES)
        self._deadline = 0.0
        self._stopping = False

    async def __aenter__(self) -> "GameSession":
        try:
            await self.start()
        except BaseException:
            await self.stop()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        await self.stop()

    # ---- start ------------------------------------------------------------------------------------------------ #

    def check(self) -> None:
        """Every rule a run must pass before anything is copied or started (GameRefused with the reason)."""
        if not self.options.godot:
            raise GameRefused("Godot 4 is not installed (or games.godot_path does not name it)")
        if not (self.project / "project.godot").is_file():
            raise GameRefused(f"{self.project} is not a Godot project (no project.godot)")
        if project_copy.project_size(self.project) > self.options.max_project_bytes:
            raise GameRefused("the project is larger than games.max_project_mb")
        self.sandboxed = game_sandbox.bubblewrap_usable()
        if not self.sandboxed and not self.options.allow_unsandboxed:
            raise GameRefused("bubblewrap is not usable here: a game runs only in the sandbox "
                              "(games.allow_unsandboxed would run it with resource limits only)")

    async def start(self) -> None:
        self.check()
        self._deadline = time.monotonic() + self.options.max_seconds
        self.folder.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(project_copy.prepare, self.project, self.copy, self.options.declaration)
        self.whitelist, self.refusals = whitelist.load(self.copy)
        if self.whitelist is None or not self.whitelist.actions:
            raise GameRefused("; ".join(self.refusals) or "the game allows no action")
        self.options.limits = self.options.limits.tightened(self.whitelist.limits)
        fps = project_copy.physics_fps((self.copy / "project.godot").read_text(encoding="utf-8"))
        if project_copy.needs_import(self.copy):
            await self._import_pass(fps)
        transport = "stdio" if self.sandboxed else "tcp"
        token = secrets.token_hex(16)
        env = game_sandbox.game_environment(self.copy, token=token, seed=self.options.seed, limits=self.options.limits,
                                            frames=self.options.frames, transport=transport)
        command = game_sandbox.game_command(self.options.godot, self.copy, fps=fps, frames=self.options.frames,
                                            sandboxed=self.sandboxed, cpu_seconds=int(self.options.max_seconds * 4))
        from engine.core.platform import spawn

        self._process = await spawn.start(*command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                          stderr=asyncio.subprocess.PIPE, env=env, start_new_session=True,
                                          cwd=str(self.copy), limit=LINE_LIMIT)
        self._tasks.append(asyncio.create_task(self._read_stderr()))
        self._tasks.append(asyncio.create_task(self._watchdog()))
        if transport == "tcp":
            reader, writer = await open_tcp(await self._listening_port())
            self._tasks.append(asyncio.create_task(self._drain_stdout()))
            self.client = BridgeClient(reader, writer, prefixed=False, limits=self.options.limits)
        else:
            self.client = BridgeClient(self._process.stdout, self._process.stdin, prefixed=True,
                                       limits=self.options.limits)
        self.info = await self.client.hello(token)

    async def _import_pass(self, fps: int) -> None:
        """A project whose assets were never imported: Godot's --import, in the same sandbox, before the run."""
        command = game_sandbox.game_command(self.options.godot, self.copy, fps=fps, frames=False,
                                            sandboxed=self.sandboxed, cpu_seconds=int(IMPORT_TIMEOUT_S * 4),
                                            extra=["--import"])
        env = game_sandbox.game_environment(self.copy, token="", seed=0, limits=self.options.limits, frames=False,
                                            transport="stdio")
        from engine.core.platform import spawn
        from engine.core.platform.os_support import kill_tree

        process = await spawn.start(*command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                    stderr=asyncio.subprocess.DEVNULL, env=env, start_new_session=True,
                                    cwd=str(self.copy))
        try:
            await asyncio.wait_for(process.wait(), min(IMPORT_TIMEOUT_S, self.time_left()))
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                kill_tree(process.pid)
            await process.wait()
            raise GameRefused("the first import of the project's assets did not finish in time") from None

    async def _listening_port(self) -> int:
        """TCP transport: the port the bridge printed (it listens on 127.0.0.1 only)."""
        async def wait() -> int:
            while True:
                raw = await self._process.stdout.readline()
                if not raw:
                    raise BridgeError("the game stopped before the bridge listened")
                message = bridge_line(raw.decode("utf-8", "replace"), prefixed=True)
                if message and isinstance(message.get("listening"), int):
                    return message["listening"]

        try:
            return await asyncio.wait_for(wait(), START_TIMEOUT_S)
        except asyncio.TimeoutError:
            raise BridgeError("the bridge did not start listening in time") from None

    # ---- commands --------------------------------------------------------------------------------------------- #

    def time_left(self) -> float:
        return max(0.0, self._deadline - time.monotonic())

    def alive(self) -> bool:
        return self._process is not None and self._process.returncode is None

    async def call(self, cmd: str, **fields) -> dict:
        """One command under the episode's caps (BridgeError when the game is gone or a cap is reached)."""
        if self.client is None or not self.alive():
            raise BridgeError("the game is not running")
        if self.client.commands >= self.options.max_commands:
            raise BridgeError("the episode's command limit is reached")
        left = self.time_left()
        if left <= 0:
            raise BridgeError("the episode's time limit is reached")
        return await self.client.call(cmd, timeout_s=min(left, self.client.answer_timeout_s), **fields)

    # ---- the game's output and the watchdog ---------------------------------------------------------------- #

    async def _read_stderr(self) -> None:
        while True:
            raw = await self._process.stderr.readline()
            if not raw:
                return
            line = raw.decode("utf-8", "replace").rstrip()[:500]
            self._stderr.append(line)
            if line.lstrip().startswith(ERROR_MARKS) and len(self.end.errors) < STDERR_LINES:
                self.end.errors.append(line)

    async def _drain_stdout(self) -> None:
        while await self._process.stdout.readline():
            pass

    async def _watchdog(self) -> None:
        await asyncio.sleep(self.time_left())
        if self.alive():
            self.end.timed_out = True
            self._kill()

    def _kill(self) -> None:
        from engine.core.platform.os_support import kill_tree

        self.end.killed = True
        with contextlib.suppress(ProcessLookupError, PermissionError):
            kill_tree(self._process.pid)

    # ---- stop ------------------------------------------------------------------------------------------------- #

    async def stop(self) -> GameEnd:
        """Quit asked, stdin closed, a short grace, then the process group killed; the copy removed unless kept."""
        if self._stopping:
            return self.end
        self._stopping = True
        process = self._process
        if process is not None:
            if process.returncode is not None and not self.end.killed:
                self.end.stopped_by_itself = True
            elif process.returncode is None:
                with contextlib.suppress(*QUIT_ERRORS):
                    if self.client is not None:
                        await asyncio.wait_for(self.client.call("quit"), STOP_GRACE_S)
                with contextlib.suppress(Exception):
                    if self.client is not None:
                        self.client.writer.close()
                    if process.stdin is not None:
                        process.stdin.close()
                try:
                    await asyncio.wait_for(process.wait(), STOP_GRACE_S)
                except asyncio.TimeoutError:
                    self._kill()
            if process.returncode is None:
                self._kill()
            await process.wait()
            self.end.exit_code = process.returncode
            await asyncio.sleep(0)                          # the readers see the end of their pipes
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self.end.output_tail = list(self._stderr)[-40:] + (list(self.client.output)[-20:] if self.client else [])
        if not self.options.keep_copy:
            await asyncio.to_thread(shutil.rmtree, self.copy, True)
        return self.end

