"""
Settings of how the tool calls of one model answer run (engine/agents/loop/parallel_calls.py): how many at a time and
whether file edits may run together; which calls of a resumed turn count as repeats of done ones. A base class of
AgentSettings (agent.py), read as `settings.agent.<name>`.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ToolRunSettings:
    # parallel_tools: the calls of one answer that may run together do so, at most this many at a time; <= 1 = one
    # after the other. Read-only calls without a permission dialog always may; with parallel_writes also the file
    # edits of DIFFERENT files without a dialog (same file, unknown target, commands, dialogs: one at a time, in the
    # model's order). Results, events and transcript always keep the model's order. false = only an answer made
    # entirely of such read-only calls runs together (the behaviour before 2026-11-06)
    parallel_tools: int = 4
    parallel_writes: bool = True
    # The old name of parallel_tools (before 2026-11-06), still read: when set it is the limit
    parallel_read_only_tools: int | None = None
    # resume_equivalent_actions: a turn resumed after a crash or a shutdown also recognises a side effect done before
    # the interruption when the model spells it differently ("./app.py" for "app.py", git_push without the branch it
    # pushed): the call asks with the "already done" warning instead of running again (engine/agents/runs/task_store
    # action_key; tests/integration/robustness/test_resume_side_effects.py). False = exact repeats only, as before
    resume_equivalent_actions: bool = True

    def parallel_limit(self) -> int:
        """The concurrency limit: the old setting's value when one is set, else parallel_tools."""
        value = self.parallel_tools if self.parallel_read_only_tools is None else self.parallel_read_only_tools
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0


@dataclass
class DesktopAppSettings:
    # desktop_app_capture (A63-17): take_screenshot(action="capture", app=...) attaches ONE window the user names, alone
    # (its picture where a program captures that window by itself, never a region or the whole screen) with the text
    # its program exposes through AT-SPI, fenced as another program's untrusted data (engine/tools/desktop/
    # app_capture.py). Linux only; macOS / Windows say "not verified on this system". False = refused, as before
    desktop_app_capture: bool = False
    # desktop_background_input: the refs of a captured window act in the background through the element's own
    # AT-SPI action or text (background_input.py); a click or a typing that would need the pointer or the focus is
    # refused. The existing approvals apply. Needs desktop_app_capture. False = the refs are for reading only
    desktop_background_input: bool = False


@dataclass
class DesktopAgentSettings:
    """The real-time desktop agent (DESK; engine/tools/desktop/session.py, gate.py), the section `desktop_agent`.
    Kept in this module so its switch adds no module to the start-up: off, nothing of the agent is imported, started,
    listening or captured, and the chat's top bar shows no Desktop chip."""

    enabled: bool = False                    # the desktop agent: the chat's Desktop chip, a desktop session per chat (only the local owner); false = none of it exists
    session_minutes: int = 30                # a desktop session ends by itself after this long (the owner may choose less)
    claim_wait_s: float = 0.0                # a second request for the same desktop waits this long for the first to end, then is refused (0 = refused at once)
    confirm_seconds: float = 60.0            # DESK-CONFIRM: a desktop confirmation card expires unanswered after this long (silence cancels)
    watchdog_s: float = 10.0                 # DESK-03: a session whose engine heartbeat stops this long gets the priority stop (0 = no watchdog)
    double_escape: bool = True               # DESK-03: Escape twice within a second stops a session (X11 / XWayland; only Escape is compared)
    # DESK-GATE on TODAY's tools (mouse_click, keyboard_type, keyboard_key): every path through the desktop gate and its
    # trusted confirmation (engine/tools/desktop/gated.py). Off: the tools exactly as before. On: a pixel click on an
    # element that cannot be identified, Enter, a newline typed into a field that may submit, close / grant / send /
    # delete targets ask the owner's explicit confirmation every time; CarlEgid's own windows are refused
    gate_existing_tools: bool = False
    # DESK-04's direct control (the real pointer and keyboard in a desktop session): its own opt-in, and only where the
    # owner's own input can be told from the agent's (X11 with XInput2; never on a native Wayland desktop, DESK-D2).
    # Off: sessions run in guide, simulation or background only
    direct_control: bool = False
    # The first acting step on a program in a chat's desktop session asks the owner "allow CarlEgid on <program> for
    # this session?" (the trusted card; guide and simulation never ask). Measured on DESK-00's 32 tasks: 3 cards in one
    # chat session, 30 when every task is its own session (docs/DESKTOP_MODE.md). False = any program, as before
    ask_per_app: bool = True
    # DESK-09: a message naming ONE desktop command in Italian or English ("scorri in basso", "nuova scheda", "premi
    # ctrl+t", "scrivi la frase ...") runs at once, without a model, in a chat with the Desktop chip on, through the
    # same session, mode, gate and cards as the model's tools (engine/tools/desktop/instant.py). True: it only exists
    # inside desktop_agent.enabled and the chip, in the mode the owner picked (Guide by default sends nothing), and
    # anything not sure goes to the model. False = every message goes to the model, as before
    instant_commands: bool = True
    # DESK-06's continuous capture (engine/tools/desktop/capture_stream.py): while a desktop session runs, frames of
    # the window / region / monitor the owner chose, only when something changed, faster while the agent acts, the
    # secret fields blacked out in every frame. Off: the agent sees only what take_screenshot gives it
    capture_stream: bool = False
    capture_backend: str = "auto"            # auto | deskd (X11, the helper) | x11 (mss / import) | portal (GNOME Wayland, not verified live) | browser
    capture_fps_active: float = 8.0          # frames per second at most while the agent acts or the owner talks
    capture_fps_idle: float = 1.0            # ... and otherwise
    capture_ring: int = 3                    # frames kept in memory at most (older ones dropped)
    capture_max_age_s: float = 2.0           # an older frame is stale: never handed out, its coordinates refused
    # take_screenshot through the desktop helper (carlegid-deskd) while a desktop session on this display uses it:
    # its MIT-SHM grab and a JPEG instead of mss and PNG (docs/DESKD.md). Off: take_screenshot exactly as before
    screenshot_helper: bool = False
    screenshot_format: str = "jpeg"          # jpeg (quality 90, 4:4:4) | png_fast (lossless, zlib level 1)
    # DESK-11's streaming planner (engine/tools/desktop/plan_turn.py): in a chat with the Desktop chip on, the model
    # writes its plan in a ```desk block, one typed step per line, and each complete line is validated, its target found
    # again, the gate applied, then run and its consequence measured while the model writes the next one; a send-like
    # step with an uncertain outcome is checked against the program's state and never sent twice; "done" only when
    # the independent checker agrees. No new model-facing tool. Off: nothing of it is imported, turns as before
    streaming_planner: bool = False
    plan_attempts: int = 3                   # plans (the first and its re-plans) in one turn at most
    plan_seconds: float = 180.0              # no re-plan after this long from the turn's first plan
    # DESK-10's voice for the Desktop mode (engine/tools/desktop/voice_control.py): a microphone control next to the
    # Desktop chip (push-to-talk, an audio file), partial transcripts from the local speech-to-text, endpointing,
    # barge-in (talking silences CarlEgid's voice and pauses the chat's desktop actions), "fermati" as the local stop,
    # a new goal or a correction mid-work drops the old plan; nothing acts before the utterance ends. Off: no
    # control, nothing of it imported
    voice: bool = False
    voice_continuous: bool = False           # the microphone may stay open, each utterance found by its pauses (off: push-to-talk only)
    voice_endpoint_ms: int = 600             # silence after speech that ends an utterance (continuous mode, files)
    voice_partial_ms: int = 400              # a partial transcript every this much new speech (one at a time)
    voice_reply: bool = True                 # the answer to a spoken request is read aloud while it is written (unless muted)
    # DESK-13 (engine/tools/desktop/app_notes.py, app_context.py, note_commands.py, limits.py): the owner's notes per
    # program reach the model only when that program is the target (a note for the editor never reaches the mail
    # app); no note ever changes a confirmation, a permission, the mode or the Stop. The model may propose a note as a
    # "desk-note" line, kept only when the owner saves its card (False: it is never told how, ~50 tokens less)
    note_proposals: bool = True
    # How often each kind of step was done in a program ("key ctrl+s", "type"), shown with its notes; never a typed
    # text, a frame or a card's answer, never in a temporary chat. Off: nothing is counted
    habit_memory: bool = False
    # The chat's desktop work from the chip switched on: past any of them the session ends and none opens until the
    # owner switches Desktop off and on (0 = no limit of that kind)
    limit_minutes: float = 60.0
    limit_steps: int = 200
    limit_tokens: int = 2_000_000            # model tokens (prompt + answer) of the turns that used the desktop
    # DESK-16's visual handoff (engine/coding/verification/visual_handoff.py, engine/tools/desktop/visual_run.py): in
    # a coding turn on a project whose CarlEgid.md declares its window (verification.visual), once the tests pass the
    # desktop agent reads that window in simulation or background mode (read only, never direct) and each visual
    # defect becomes a blocking finding; the item is done only when the tests AND the visual check pass. The coding
    # side never gets desktop input, the desktop side never runs commands or writes files (sides.py). No model-facing
    # tool. Off: nothing of it is imported, the verification as before
    visual_handoff: bool = False
    visual_handoff_mode: str = "simulation"  # simulation | background (anything else: simulation; never direct)
    # DESK-14's local interface for external clients (engine/tools/desktop/surface_clients.py): an MCP client or a
    # script on THIS computer (loopback only) uses the chat's desktop session with a token the owner created in
    # Settings and only the scopes granted to it (observe / status by default); no client ever approves a card,
    # resumes a pause, turns the chip on or changes the mode. Off: /api/desktop-clients/ answers 404, nothing imported
    client_interface: bool = False
    # DESK-12's roles (engine/tools/desktop/roles.py): speech, brain, decide, motor, verify. By default every role is
    # CarlEgid's rules + the chat's own model (the whole task set runs with ONE model, also on the CPU). On: a role
    # may be served by another model on a runtime CarlEgid already speaks to (roles: {decide: "ollama:<model>", ...};
    # role_models.py), admitted ONLY by a DESK-BENCH record of its gain including RAM, VRAM and load time
    # (role_gate.py; eval/results/desk-12), asked with a timeout and falling back to the rules at once, never evicting
    # the main model from the GPU. Off: nothing of it is imported
    role_models: bool = False
    roles: dict[str, str] = field(default_factory=dict)   # role -> "ollama:<model>" | "vllm:<model>" | "strata:<model>" | "llamacpp:<url>[#<model>]"
    role_timeout_s: float = 2.0              # a role model's answer after this long is not waited for: the rules decide
    role_max_ram_mb: int = 2048              # an extra role model is admitted only within this RAM (as measured by DESK-BENCH)
    role_max_vram_mb: int = 0                # ... and this VRAM (0: never on the GPU, the main model keeps it)
    role_max_load_s: float = 30.0            # ... and this load time
    # DESK-05's overlay (engine/tools/desktop/overlay.py): a movable bar with the mode, listening / capturing, the
    # target and the next action; a virtual pointer, arrows, boxes, circles, highlights and notes (in Guide: where to
    # click and what to type), cleared one by one or all, and cleared at once by every stop. The ink never takes a
    # click and is withdrawn from every frame a model sees. On an X11 session an override-redirect click-through
    # window (overlay_x11.py, a system Python with pycairo; GTK 3 for its bar, AppIndicator for its tray icon); the
    # CarlEgid interface draws the same ink over the shared screen everywhere. On GNOME Wayland CarlEgid's own GNOME
    # Shell extension draws it above every window when installed (overlay_gnome.py, DESK-D1). Off: nothing imported
    overlay: bool = False
    overlay_window: str = "auto"             # auto (X11 window; GNOME Wayland: the extension) | gnome (the extension only) | xwayland (also XWayland: to try, its frames' exclusion unproven) | interface
    overlay_speed: str = "balanced"          # deliberate (0.9 s) | balanced (0.3 s) | fast: the next action shown before its input
    overlay_keys: str = "clear=ctrl+alt+k bar=ctrl+alt+b"   # shortcuts: clear the ink, show / hide the bar (also stop=...)
    overlay_tray: bool = True                # the tray icon of the X11 overlay (Stop, Clear the ink, the bar), where the desktop shows one
