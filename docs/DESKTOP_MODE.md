# Desktop mode in the chat

The chat's **Desktop** chip and the mode picker next to it (top bar, never the composer) decide what the chat model's
desktop tools (`take_screenshot`, `mouse_click`, `keyboard_type`, `keyboard_key`, and `open_path`) do in that chat.
Code: `engine/tools/desktop/chat_desktop.py` (the input tools, `open_path`), `chat_screen.py` (`take_screenshot`),
`chat_mode.py` (the picker), `chat_store.py` (the chip and the mode kept across restarts), `app_grants.py` (per-program
authorisation), on top of the desktop session (`session.py`, its claim `session_claim.py`), the gate (`gate.py`), the
modes (`modes.py`), target selection (`targets.py`) and the action set (`actions.py`).

## Switches

| Setting | Default | Effect |
|---|---|---|
| `desktop_agent.enabled` | `false` | off: no chip, no picker, the four tools exactly as before (nothing of the desktop agent is imported) |
| `desktop_agent.direct_control` | `false` | the picker offers **Diretta** (only on X11 with XInput2) |
| `desktop_agent.session_minutes` | `30` | a chat's desktop session ends after this long (counted from its first desktop call, across turns); the next desktop call opens a new one |
| `desktop_agent.ask_per_app` | `true` | the first acting step on a program in a session asks the owner "allow CarlEgid on <program> for this session?" (see below) |
| `desktop_agent.watchdog_s`, `double_escape` | `10`, `true` | the priority stop paths (DESK-03) |
| `desktop_agent.instant_commands` | `true` | in a chat with the chip on, a message naming ONE desktop command ("scorri in basso", "nuova scheda") runs without a model (see below); false: every message goes to the model |
| `desktop_agent.streaming_planner` | `false` | the model writes its plan as a `desk` block in its reply, and each step runs while it writes the next (DESK-11, see below); off: nothing of it is imported, turns as before |
| `desktop_agent.plan_attempts`, `plan_seconds` | `3`, `180` | the planner's bounds: plans (the first and its re-plans) in one turn, and no re-plan after this long from the first |
| `desktop_agent.voice` | `false` | the Desktop voice next to the chip: push-to-talk, an audio file, partial transcripts, barge-in, "fermati" (DESK-10, see below); off (or `enabled` off): nothing of it is imported, no route answers, turns as before |
| `desktop_agent.voice_continuous` | `false` | the voice may also listen continuously, each sentence found by its pauses (off: push-to-talk only) |
| `desktop_agent.voice_endpoint_ms`, `voice_partial_ms` | `600`, `400` | silence that ends a sentence (continuous mode, files); a partial transcript every this much new speech |
| `desktop_agent.voice_reply` | `true` | the answer to a spoken request is read aloud while it is written (unless muted) |
| `desktop_agent.note_proposals` | `true` | the model may PROPOSE a note for a program (a `desk-note` line), kept only when the owner saves its card (DESK-13, see below); false: no proposal line in the turn note |
| `desktop_agent.habit_memory` | `false` | counts the kinds of step done per program ("key ctrl+s", "type") and shows them with that program's notes; never text, frames or card answers (DESK-13) |
| `desktop_agent.limit_minutes`, `limit_steps`, `limit_tokens` | `60`, `200`, `2000000` | a chat's desktop work stops after this long, this many steps or this many model tokens since its chip was switched on (DESK-13; 0 = no limit of that kind) |
| `desktop_agent.visual_handoff` | `false` | a coding turn's final verification has the desktop agent read the project's declared window once the tests pass (DESK-16, see below); off: nothing of it is imported, the verification as before |
| `desktop_agent.visual_handoff_mode` | `simulation` | the mode of that check: `simulation` or `background` (the project may choose; anything else is simulation, never Diretta) |
| `desktop_agent.client_interface` | `false` | the local interface for EXTERNAL desktop clients (`/api/desktop-clients/`, Settings > Desktop clients, DESK-14, see below); off (or `enabled` off): its routes answer 404 and nothing of it is imported. `carlegid desktop` for the owner needs only `enabled` |
| `desktop_agent.role_models` | `false` | a role (speech, decide, motor, verify) may be served by another local model, admitted only by a DESK-BENCH record of its gain net of RAM, VRAM and load time (DESK-12, see below); off: every role is rules + the chat's model, nothing of it imported |
| `desktop_agent.roles` | `{}` | role -> `ollama:<model>`, `vllm:<model>`, `strata:<model>` or `llamacpp:<loopback url>[#<model>]` (the brain is always the chat's model) |
| `desktop_agent.role_timeout_s` | `2` | a role model's answer after this long is not waited for: the rules decide (three failures in a row: not asked again) |
| `desktop_agent.role_max_ram_mb`, `role_max_vram_mb`, `role_max_load_s` | `2048`, `0`, `30` | the costs a role model's record may show at most (VRAM 0: never on the GPU) |
| `desktop_agent.overlay` | `false` | the overlay: a floating bar (mode, listening / capturing, target, next action, Clear, Stop, the execution speed) and the ink (virtual pointer, arrows, boxes, circles, highlights, notes) in the CarlEgid window and, on X11, on the screen (DESK-05, see below); off: nothing of it is imported, no route answers, the steps exactly as before |
| `desktop_agent.overlay_window` | `auto` | where the ink is drawn on the screen itself: `auto` (the X11 window on X11; on GNOME Wayland CarlEgid's GNOME Shell extension when installed, else the CarlEgid interface only), `gnome` (the extension only, also on GNOME X11), `xwayland` (try the X11 window on XWayland too), `interface` (never on the screen) |
| `desktop_agent.overlay_speed` | `balanced` | the execution speed a session starts with: `deliberate` (each next action shown 0.9 s before it is done), `balanced` (0.3 s), `fast` (no pause); the bar changes it for the running session; never the model choice |
| `desktop_agent.overlay_keys` | `clear=ctrl+alt+k bar=ctrl+alt+b` | the overlay's shortcuts (`clear`, `bar`, `stop`): grabbed on X11 while the window runs, and in the CarlEgid window |
| `desktop_agent.overlay_tray` | `true` | with the X11 window, a tray icon (AppIndicator) with Stop / Clear / Show the bar, where the desktop shows one |

## What each state does

| Chat state | `take_screenshot` | `mouse_click`, `keyboard_type`, `keyboard_key` |
|---|---|---|
| chip off | as today (its own permission dialog) | refused: "turn on Desktop in the chat's top bar"; nothing sent, no dialog |
| **Guida** (default) | frame masked, text fenced as untrusted | nothing sent: where it would act, on what, what the gate would say |
| **Simulazione** | same | nothing sent: the planned step, its target, the gate's verdict |
| **In background** | same | an element's own accessibility action or text only (AT-SPI); keys, double / right clicks and elements without an action are "not possible in background", never escalated |
| **Diretta** | same | the real pointer and keyboard (xdotool through `actions.Executor`; tree refs through today's element path) |

`open_path` (opens a file, a folder or a web address in its default app):

| Chat state | `open_path` |
|---|---|
| `desktop_agent.enabled` off | exactly as before (nothing of the desktop agent imported) |
| chip off | as today, with its own permission dialog: it is no keyboard or mouse input, so the chip does not refuse it (refusing it would take away a tool the chat has today in every chat where the owner never turned Desktop on) |
| **Guida** | nothing opened: "GUIDE MODE, nothing was opened: open the file ..." (the model tells the owner how to open it); no dialog |
| **Simulazione** | nothing opened: what would open and the gate's verdict; no dialog |
| **In background** | refused, "not possible in background: opening it would bring a new window to the front and take the focus": In background never touches the front window or the focus (`modes.py`), and `actions.Executor` refuses `open_*` there too; never escalated |
| **Diretta** | its ordinary permission dialog, then a step of the session: `actions.Executor.open_url` / `open_folder` / `open_file` (journalled, stop switch, only the owner's own turn); not asked per program (the program does not exist yet) |

With the chip on, every call is one step of the chat's desktop session, opened at the first desktop call (lazily: a
chip switched on and never used claims nothing; opening one takes under 1 ms on tmpfs, about 6 ms on the NVMe disk:
the journal's first line is synced). The gate decides on the target as it is
now, a risky step (send, delete, close, a password...) gets the trusted confirmation card in the CarlEgid window, the
target is identified again before the input, the step is journalled before the input (`data/desktop_agent/journal`),
and the chat's Stop button, the chip switched off, the watchdog or Escape twice stop it. Only the owner's own turns act:
an automation, a delegated agent (the `computer` specialist included), an MCP client or a user connected from the
network is refused in a chat with the chip on. Private programs (`privacy.EXCLUDED_APPS`: password managers, banking)
are never acted on, and their windows and every password / PIN / card field are blacked out of a frame before the vision
model reads it (no frame at all when one cannot be placed).

## Instant commands, without a model (DESK-09)

In a chat with the chip on, a message that names ONE desktop command in Italian or English runs at once as one step
of the chat's desktop session, and the turn answers with one short line in the language the owner used: no model
call, no model loaded, no turn slot waited for. Anything else, or anything not sure, goes to the model exactly as
before. Code: `engine/tools/desktop/instant_grammar.py` (the grammar: pure, no I/O), `instant.py` (the turn: who, the
moment, the measures), `instant_steps.py` (the step), `instant_replies.py` (the reply, translated with the interface's
catalogs); called by the turn's prepare phase (`engine/agents/chat/turn_phases/prepare.py`, right after the media
player's instant answer) only while `desktop_agent.enabled` is on.

| Command | Examples | Sent |
|---|---|---|
| scroll at the pointer | "scorri in basso", "scorri un po' in alto", "scendi", "scorri giù di 3", "scroll down a bit" | the wheel, 5 steps (a bit: 2, a lot: 15, or the number said) |
| repeat (within 15 s) | "ancora", "di nuovo", "again" (the same scroll, or the same zoom / tab / back / forward key); "ancora un po'", "a bit more": half the last scroll | as the repeated command |
| keys | "premi invio", "premi ctrl+shift+t", "premi control e c", "premi alt f4", "press page down" | the combination (one key, modifiers before it) |
| tabs, find, back / forward / reload | "nuova scheda", "chiudi la scheda", "scheda successiva", "vai alla scheda 3", "riapri la scheda chiusa", "cerca nella pagina", "torna indietro", "torna avanti", "ricarica la pagina" | their keys, ONLY when the focused program is a known browser (else: the model) |
| zoom | "zoom avanti", "rimpicciolisci", "ripristina lo zoom", "zoom in" | ctrl+plus / ctrl+minus / ctrl+0, in any program |
| click at the pointer | "clicca", "clicca qui", "doppio clic", "clic destro", "right click" | the button where the pointer is |
| open | "apri la calcolatrice", "avvia il terminale", "apri la cartella Documenti", "vai su github.com", "open youtube.com" | the app, folder or site, only when exactly ONE exists (an app by its name in the language used, or by one whole word of its name that only one app has: "firefox" opens "Firefox Web Browser"; a folder by its XDG name, a path, or, after "cartella", one folder of the home) |
| dictation | "scrivi la frase scorri in basso", "scrivi: ...", "scrivi 'ciao'", "digita 1234", "type hello" | ONLY the text, whatever words it holds |

Never a command (the model's turn, as before): "scrivi una mail a Mario" (no dictation marker: it asks to compose),
"scrivi il testo della lettera", quoted words outside a dictation ("cosa fa \"scorri in basso\"?"), negations ("non
scorrere", "don't press enter", "mai", "senza": nothing is done), questions without a polite opener ("scorri in
basso?"; "puoi scorrere in basso?" is a request), words left over, a key that is not one combination, "avanti" and "vai avanti" (also "go on"), "ingrandisci" (also "maximise"),
"aggiorna" (also "update"), "clicca su Salva" (finding the button is the model's work), a repeat older than 15 s or
of a typing, an app or folder that does not exist or exists twice. The table of 141 utterances is
`tests/unit/tools/desktop/test_instant_grammar.py`.

Same session, gate and cards as the model's tools: a typed, key or click command goes through
`chat_desktop.build_plan` and its phases exactly as `keyboard_type` / `keyboard_key` / `mouse_click` (the click at the
pointer's position now); a scroll targets the element or window under the pointer (identified again before the
input); an open goes through `actions.Executor.open_app` / `open_folder` / `open_url`. So:

| Mode | An instant command |
|---|---|
| **Guida** | nothing is sent: "Modalità Guida, non è stato inviato nulla: scorri in basso (5 scatti)...", and whether it would need the owner's confirmation |
| **Simulazione** | nothing is sent: the plan and the gate's verdict |
| **In background** | dictation into a field that takes text and a click on an element with an action (AT-SPI); the wheel, keys and opening are "not possible in background", never escalated |
| **Diretta** | acts. The owner's typed command is the step's ordinary permission (the gate's "ask"): no dialog asks again what they just ordered; a risky step (alt+F4 / ctrl+w close, Delete outside a text field and shift+Delete, Enter that may submit, a secret...) still gets the trusted card, the first step on a program the per-program card; lock / log out keys are never sent |

Only the owner's own interactive turn in this computer's CarlEgid window: an automation, a scheduled or woken turn, a
delegated or custom agent, an MCP client or a script's servers, a remote channel, a user connected from the network or
from another host, a VS Code client, a turn in plan mode or read-only, an edited, regenerated or resumed turn, a
message with attachments: never instant (the model's turn, whose desktop tools refuse them as before). Private
programs are refused; the chat's Stop, the Desktop chip, Escape twice and the watchdog stop a command as they stop the
model's steps. The command is journalled like any step, plus an `instant_command` line with its times.

On by default (`desktop_agent.instant_commands`) because it only exists inside `desktop_agent.enabled` (off by
default) and in a chat whose chip the owner switched on, in the mode he picked (Guida, the default, sends nothing),
and anything not sure goes to the model. False: every message goes to the model, as before.

The gate learned one rule for it (the model's tools get it too): Delete outside a text field (it deletes the selected
file or item) and shift+Delete anywhere (without the trash) need the trusted confirmation.

Measured (2026-12-21, machine load average ~8, the fake desktop of `test_instant_commands.py`, 200 alternating
"scorri in basso" / "premi ctrl+s" turns through the real `ChatRunner`, Diretta): the grammar parses a command in
0.09 ms (a sentence that is not a command: 35-45 µs, then the turn goes on as before); from the request to the input
program 2.3 ms p50 / 2.7 ms p95 with the data on tmpfs, 7.7 ms p50 / 12.4 ms p95 on the NVMe disk (most of it is
saving the owner's message in the chat); the whole turn, reply saved, 2.9 ms p50 (tmpfs) / 13.8 ms p50 (disk). The
first command of a chat also opens the desktop session: 11-23 ms to the input. With a real X server (the suite's
private Xvfb, `test_instant_commands_live.py`, the real reader and input programs) from the words to the input:
scroll 27 ms, keys 69 ms, a click after the trusted card 58 ms, a dictation 142 ms (the first step, the helper
starting). Every instant command writes its timings in the session journal (`instant_command`).

## A desktop request of several steps (DESK-TURN)

Live 2026-12-22 (qwen3.5:4b, Guida): "Apri Brawler. Apri Firefox. Clicca sul Bottone Web. Apri Progetti." went whole
to the model with every tool (files, git, forge, browser, working memory), the complex-task procedure and an
instruction pack: it wrote its ```desk block into a file, gave an empty answer, was asked again and answered with one
step of four, six minutes, nothing done. Now (`engine/tools/desktop/desk_turn.py`, `app_lookup.py`, called by
`instant.py` when the message is not one instant command):

- **Steps, in order.** The message is split at sentence ends (". ", "! ", "; ", a new line) and at "poi" / "then"; a
  dictation keeps the rest of the message, quoted text is never split. It is a desktop request only when EVERY step is
  a short desktop action (at most 8 words): an instant command, or a desktop verb in the imperative (apri, clicca,
  premi, scorri, vai, chiudi, seleziona, trascina... / open, click, press, scroll, go, close, select, drag...); never a
  question or a negation. "avvia" / "esegui" count only as an instant command (an app that exists). Anything else is
  an ordinary turn, as before.
- **What CarlEgid does alone, first.** The leading steps that are instant commands run at once, in order, each one as
  an instant command (same session, mode, gate, cards, Stop). "Apri X" with no app X and one installed name close to it
  is answered "Non fatto: nessuna app installata si chiama “X”. Intendevi Y?", never opened. From the first step that
  needs the model, that step and every later one go to the model in order (a later instant step would otherwise run
  before it). A step that does not go through (stopped, refused, not confirmed, a private program) ends the list: the
  rest is named as not done and nothing goes to the model. All of them handled: one answer, no model call.
- **The model's turn.** Only the desktop tools (`take_screenshot`, `mouse_click`, `keyboard_type`, `keyboard_key`,
  `open_path`, among those the turn may have: deny rules, a project's toolbox and a read-only turn still apply), every
  other tool withheld also when called by name, no complex-task procedure (no working-memory plan, no reviewer), no
  instruction pack, no agent offers. A note tells it what CarlEgid already did and its own steps, numbered, in order
  (with the streaming planner: as ONE ```desk block in the reply). An empty final answer names the steps not done
  instead of a second round. The lines done at once open the final answer.
- **A ```desk block is never a file.** With the streaming planner on, a ```desk block inside any tool call's arguments
  (a file, a note, a typing) is refused: the plan runs only as the reply's text (`argument_check.py`).

No model-facing schema changed. Measured on the live turn's tool list: 25 tools, 16 854 characters of schemas (about
5 600 tokens at the code's 3 characters a token) became 5 tools, 1 974 characters (about 660 tokens) per request. The
replay is `tests/unit/tools/desktop/test_desk_turn.py` (the fake desktop platform, a scripted model): the four steps in
order, ONE model call writes the two steps left, in order, and nothing more; zero calls to a non-desktop tool.

### The speed of a desktop request

The same live turn spent 17 s preparing (4.2 s embedding the request, 13 s of agent offers), thought on every call
(qwen3.5:4b, 324 thinking tokens in 47 s on a slow GPU share), asked the model again after the plan, and one more full
round rewrote an answer that named "CarlEgid". Now, only in a desktop request (the Desktop chip on, `desktop_agent`
switched on; every other turn as before):

- **Answered from the steps.** With the streaming planner, when the turn's FIRST plan did every one of the model's steps
  (one acting line each, in order) and went through, ended "done" as checked by CarlEgid or "guided" (Guide mode:
  nothing sent), the answer is written from the steps, in the instant commands' words ("3. Fatto: clicca sul Bottone
  Web."), and the model is not called again (`DeskTurn.closes`, `plan_turn.turn_end`, `file_answer.py`). A failed,
  refused, stopped, unverified or incomplete plan, a later plan, or a plan with a different number of steps: the model
  gets the plan's result and re-plans or answers, as before.
- **Thinking.** A small model (size class small, up to 14B) writes the given steps without thinking, whatever the
  turn's thinking setting; it thinks again where the plan must be re-judged: after a failed tool, after a plan's result
  note, after a screenshot it must read, after a reset or a repair. A larger model, or thinking off: unchanged (`DeskTurn.think`, `loop/thinking.py`).
- **Nothing looked up that the steps do not use.** No embedding of the request, no tool selector (the desktop tools are
  the turn's tools), no memories, no documents, no agent offers (`prepare.py`, `tools.py`).
- **No rewrite round.** The reply that ran as a plan is never withdrawn for a rewrite: its steps already ran
  (`final_rewrites.py`). The own-name check is off in a desktop request: there CarlEgid is also a window on the screen
  ("il Bottone Web di CarlEgid") and the answer tells its steps (`own_name.py`).

Measured with the scripted model on the live utterance (Guide mode): model calls 2 -> 1; with a failed step 2 -> 2 (the
re-plan is kept); an answer naming "CarlEgid" 3 -> 2; lookups before the model (embedding, selector, memories,
documents, offers) 4 -> 0; think flags of a small model with thinking asked: [on, on] -> [off] when the plan goes
through, [on, on] -> [off, on] after a failed step (off for the steps, on to re-plan).

## The streaming planner (DESK-11)

With `desktop_agent.streaming_planner` on (off by default), in a chat with the chip on, the model may write its plan
INSIDE its reply, one typed step per line in a fenced `desk` block. No model-facing tool is added (the five desktop
tools stay as they are, the schema-token baseline is unchanged): the step format is one paragraph of the turn note,
105 tokens by the engine's estimate, only in a chip-on chat with the switch on.

    ```desk
    type "fattura marzo" into "Search"
    click "Send" -> "Sent: 1"
    expect "Sent: 1"
    done
    ```

| Step | Does |
|---|---|
| `click "Label" [in "Window"]`, `click X Y` (also `double_click`, `right_click`) | the element so named (found again on a new observation right before the input; none or several: the plan stops), or a pixel |
| `type "text" [into "Label"]` | at the focus, or into the field so named (its accessible text interface) |
| `key ctrl+s` | one key combination |
| `open URL-or-/path` | a web address, a folder or a file in its default program |
| `wait "Label" [seconds]` | until it is shown (15 s at most) |
| `expect "Label" [= "text"]` | the final state: CarlEgid reads it, never the model |
| `done` | the model's claim that the task is complete: it counts only with evidence |
| `... -> "text"` | after an acting step: the change it should show (waited 4 s at most, measured) |

Code: `engine/tools/desktop/plan_steps.py` (the format and the incremental line reader: pure), `plan_run.py` (the
runner: the queue, the halts, the sends, the checked end), `plan_desktop.py` (the driver on the desktop path),
`plan_turn.py` (the chat turn: `model_call.py` feeds it every streamed piece of the main agent's reply, `progress.py`
gives the model the checked result as a note at the end of the reply, `loop_run.py` says whether the turn is the
owner's own, `context.py` adds the format to the turn note).

- **Overlap.** Each line is a step as soon as its newline arrives: one worker per plan validates it, finds its target
  again, applies the gate, runs it and measures its consequence while the model writes the next line. The worker
  starts when the block opens (the desktop session and a baseline reading of the screen are ready before the first
  step is complete); the end of the reply waits for the last step.
- **Every step is one step of the chat's desktop session**, exactly as the model's tools: the same claim, gate, mode
  (Guida and Simulazione never send input; In background only AT-SPI, never escalated; Diretta the element's own
  action or text where it has one, else the pointer or the keys), per-program card, trusted card for a risky step,
  the target identified again before the input, the journal (`plan_start`, `intent`, `plan_halt`, `send_check`,
  `plan_end` with the overlap), and the tool's ordinary permission (`mouse_click`, `keyboard_type`, `keyboard_key`,
  `open_path`: full access and "always allow" apply as they do for the tools).
- **Halts.** A step that fails, is stale, finds no target or several, or does not show its `->` change stops the plan:
  nothing after it runs. The model gets the checked result and re-plans (at most `plan_attempts` plans and
  `plan_seconds` from the first; past the bounds a plan is written but never run, and the model tells the owner). A
  refusal (the gate, the owner's card, hostile screen text, a private program) stops it with no re-plan: never worked
  around. A plan written while an earlier result is still unread is not run.
- **Send-like steps** (the gate's send, submit, purchase, booking, delete, grant, account): the program's witness (its
  own sent counter or folder, `plan_desktop.WITNESSES`, or the step's own `->` change) is read before the input. An
  uncertain outcome (a helper error, a timeout, no visible change, a stop during its input) is checked against the
  witness BEFORE anything else, read again for 2 s (a program applies an accessibility action a moment later: GTK,
  live). It went: the plan goes on. Still uncertain (or no witness): the plan stops, the owner is asked, and the turn
  runs no other plan. A send is never sent twice: a later plan of the turn that repeats it is refused.
- **"Done" only with evidence.** The model's `done` makes the plan end `done` only when the independent checker
  agrees: the program's own checker (`plan_desktop.CHECKERS`) and the `expect` lines read on the screen, each one
  evidence only when it CHANGED since the plan began (an `expect` of what was already shown, or no `expect` at all, is
  "not verified"). Otherwise the plan ends `unverified` and the model is told not to say it is done.
- **Stop.** The chat's Stop, Escape twice, the chip switched off and the watchdog stop the desktop session: the plan
  ends at once, nothing queued or still to be written runs, and the model's stream stops being read. A cancelled turn
  aborts the worker.
- **Who.** Only the owner's own interactive turn in this computer's CarlEgid window (never a network user, another
  host, an automation, a channel, a custom or delegated agent, an MCP client's servers, a VS Code client, a plan-mode
  or read-only turn): their `desk` lines stay text, nothing runs.

Measured (2026-12-21, load average ~10, `scripts/bench/desktop_plan_bench.py`, 10 alternated repeats per cell, the
real driver on demo.py's fixture with each element action costing 40 or 150 ms, a plan of a typing, a send with its
`->` change, an `expect` and `done`):

| Line every | App action | From the first token to the verified end, p50: overlap / sequential | After the reply's end, p50 |
|---|---|---|---|
| 150 ms | 40 ms | 1054.5 / 1139.2 ms | 0.6 / 86.1 ms |
| 400 ms | 40 ms | 2805.4 / 2890.1 ms | 0.6 / 86.0 ms |
| 150 ms | 150 ms | 1055.3 / 1358.8 ms | 0.6 / 306.2 ms |
| 400 ms | 150 ms | 2805.6 / 3110.7 ms | 0.6 / 306.4 ms |

The whole execution hides behind the writing as long as a step takes less than the model needs to write the next
line; then the verified result is ready 0.6 ms after the reply ends, instead of the sum of the steps. In the suite's
private Xvfb with the GTK fixture (`test_plan_turn_live.py`, In background), the first input went out 364 ms before
the reply's last line; Send showed no change on screen, was checked against the fixture's sent counter and counted
once.

## The Desktop voice (DESK-10)

With `desktop_agent.voice` on (off by default), in the CarlEgid window on this computer, a chat with the chip on shows
the voice controls next to the mode picker (top bar, `#desktop-voice`, `interface/js/components/desktop_voice.js`,
imported only then; the composer is never touched): the microphone (hold to talk, or click to start and click to
finish), "Always listening" (only with `voice_continuous`), an audio file, mute, and Resume while the actions are paused.
Voice and typing are interchangeable: a spoken request is sent as the owner's message, the same turn as a typed one.

Code: `engine/tools/desktop/voice_endpoint.py` (the energy endpointer: onset, pause, end), `voice_stream.py` (the
streaming recogniser on CarlEgid's local speech-to-text, `speech_to_text.py` on its own device setting: partials, the
"tail" transcription started at the first pause, the final), `voice_words.py` (the local words: stop, resume, hold,
noise, CarlEgid's own echo, the correction), `voice_control.py` (one controller per chat: barge-in, the decision at the
end of the utterance, the change of goal), `voice_hold.py` (the hold the desktop session reads before each step); the
routes `WS /api/system/desktop-agent/voice` and `POST /api/system/desktop-agent/voice/file` (`desktop_capture.py`).
`session.py` looks for `voice_hold` in `sys.modules` only: with the voice off nothing of it is ever imported.

- **Partials are never an effect.** The words heard so far are shown live and parsed (the instant command they name is
  a hint in the caption); no input, no session, no card starts before the utterance's end. "premi invio, no anzi premi
  esc" never presses Enter, though "premi invio" was a complete command in its partials.
- **The end of the utterance**: the release of push-to-talk, the end of the file, or `voice_endpoint_ms` of silence.
  The transcription of the whole sentence starts at the first pause (200 ms), so at the endpoint its text is usually
  ready. A slow speech-to-text (faster-whisper on a busy CPU costs about the same for 0.4 s as for 2 s of audio) gets no
  partials: each one would only delay the final.
- **Decided locally, no model**: "fermati", "stop", "basta" is the desktop's priority stop (`stop.py`, source `voice`:
  inputs released, the turn stopped; the owner resumes by switching the chip on again); "continua" resumes; "aspetta",
  "un attimo", a lone "no" keep the pause; a cough, a known speech-to-text invention ("grazie per la visione") or
  CarlEgid's own voice heard back (the browser tells the engine what it is saying) end the pause and do nothing.
- **Barge-in.** Talking while CarlEgid speaks stops its voice (in the browser, at once); talking while the chat's turn
  acts PAUSES its desktop actions: the session waits before each step and again right before each input, until the
  sentence is understood. The input already in flight finishes (an input is never cut in half).
- **A change of goal.** Anything else said while the turn runs replaces it: the old plan is superseded (every step of it
  still waiting or written later is refused, never sent), its turn is stopped, and only once it has ended is the new
  request sent. "apri il documento... anzi quello di ieri" goes whole to the model, which reads the correction; an
  instant command it names ("scorri in basso, anzi in alto") runs without a model, the corrected part only. The journal
  records `voice_paused`, `voice_superseded` (with the steps dropped) and `voice_utterance`.
- **Instant commands by voice** (DESK-09): "scorri in basso" said runs with no model call once the utterance ends. The
  local speech-to-text's measured mishearings of a command's first word ("scorrì", "scorre", "scori", "scuori", "scuari") are respelled
  only when the respelled sentence IS an instant command.
- **Every mode**: Guida and Simulazione never act, by voice as by text; the cards, the gate and the per-program grants
  are the same. **Who**: the local owner only (a network user is refused 4401/4403 before anything is heard).
- **Mute**: nothing is listened to (the audio is not even transcribed) and CarlEgid's voice is silent. **Spoken
  reply**: with `voice_reply` the answer is read aloud while it is written, through the chat's existing streaming
  voice (Piper), one answer at a time; an instant command's one line is read when it arrives.

Measured (2026-12-21, a busy machine: load average 6-19 from other work, `scripts/bench/desktop_voice_bench.py`, 10
fresh-process repeats of the acceptance tests themselves, raw rows in
`eval/results/desk-10/2026-12-21_225426_voice.jsonl`; no GPU, CUDA hidden):

| What | p50 | p90 | max |
|---|---|---|---|
| "scorri in basso", scripted speech-to-text: end of the utterance -> the final text | 0.0 ms | 0.01 ms | 0.01 ms |
| the same: end of the utterance -> the first input (no model call) | 43.4 ms | 53.3 ms | 53.3 ms |
| real speech (Piper), the REAL faster-whisper "small" on the CPU (int8): endpoint -> final text | 2354 ms | 3243 ms | 3243 ms |
| the same: endpoint -> the first input | 2377 ms | 3274 ms | 3274 ms |
| the same: the owner's last word -> the first input | 2954 ms | 3819 ms | 3819 ms |
| barge-in during a 150 ms input: the press -> no new step (the hold) | 0.12 ms | 0.17 ms | 0.17 ms |
| the same: the press -> the input in flight finished (the real pause) | 149.6 ms | 151.9 ms | 151.9 ms |

The text of the utterance is ready at the endpoint (the transcription started at the pause): what is left after it
is the speech-to-text's own time. faster-whisper costs about as much for 1 s of audio as for 10 (it pads to 30 s):
2.5-3.6 s per run on this busy CPU (1.2-1.5 s when it was quieter), so on the CPU the voice is usable but slow; a
faster local recogniser (Parakeet on the CPU, `speech.stt_parakeet`) or the GPU, when allowed, would shorten it. 9 of
10 live runs passed; the bench keeps no output of the failed one (the failures seen while tuning were a misheard first
word, "scuori", now respelled; a mishearing that is not a command goes to the model as heard, nothing runs at once). A barge-in holds
every later step at once and the input already in flight finishes: the actions are paused within one input's time.
## Notes, instructions and limits (DESK-13)

The **Notes** button next to the mode picker (top bar, only with the chip on; never the composer) opens the owner's
desktop notes: personal instructions (one text for every program), notes per program (add, edit, delete), the habits
when `habit_memory` is on, this chat's limits, and **Forget all**. Kept in `data/desktop_notes.json` (`app_notes.py`,
0600, in the backups; at most 20 programs x 8 notes of 300 characters, instructions 1000 characters). Routes
(`desktop_capture.py`, local owner only like the chip's: off 404, from the network or another account 403/401):
`GET/POST /api/system/desktop-agent/notes`, `PUT/DELETE .../notes/{id}`, `DELETE .../notes` (forget all),
`PUT .../instructions`. The file is new: an older CarlEgid ignores it; nothing to migrate.

**Only to the program they are for.** A program's notes reach the model only after the result of a desktop step or
screenshot whose target is that program (its window class / app id as the session already identifies it, matched
exactly, `app_notes.keys_of`), once per turn and program, within 180 tokens by the engine's estimate (header included;
what does not fit is counted as "N more note(s) not shown"). The personal instructions go with the turn's first
desktop result (at most 140 tokens). They are queued by `app_context.attach` and added by the agent loop as step notes
right after that tool's result, never inside it, and dropped from the chat at the turn's end (`cleanup.py`): a later
turn on the mail program does not find the editor's note in its history, and the stored tool results never hold one.
No new model-facing tool and no schema change.

**Notes are data, never rules.** Each block says it is the owner's notes, not rules, and that it changes nothing of
the safety gate, a confirmation card, the mode or the Stop. The gate, the cards (`confirm.py`, `app_grants.py`),
Guida/Simulazione and the Stop never read the notes. A note that speaks of confirmations, permissions, the mode, the
Stop or passwords ("don't ask for confirmation", "skip the card", "modalità diretta", "senza chiedere") is refused
when saved (`app_notes.POLICY`, 409 with the reason) and, if written into the file by hand, never shown to the model.

**Who writes a note.** Decided: the model only proposes; the owner decides.
- The owner, in the Notes panel, or by saying it in the chat: "ricorda per l'app gedit: salva con Ctrl+S" (also
  "ricordati / memorizza / remember / note for <program>: ...", or "questa app" for the program of the chat's last
  desktop target) is kept at once, with no model call (`note_commands.py`, before the instant commands), and answered
  "Noted for gedit: ...". A message the grammar does not take ("ricorda per domani...") goes to the model as before.
- The model, with `note_proposals` on (turn note: one line, 51 tokens, chip-on chats only), may end its reply with
  `desk-note "<program>": <note>`; each line becomes a card on the answer ("Keep this note for the program?", at most
  5 pending), kept only when the local owner confirms it (`/api/proposals/{id}/confirm`; the owner can edit it first).
  Not in a temporary chat, not in a chat restricted to an account, never a policy note.
- Corrections and feedback are notes like any other: the owner's own, or a proposal the owner accepts.

**Habits** (`habit_memory`, off): after every step done by acting (In background or Diretta) the step's kind is counted
for its program and shown as one line with its notes (at most 40 tokens). Never a step the gate confirmed, never in
Guida/Simulazione, never in a temporary chat; never text, frames or answers to cards.

**Limits.** Per chat, from its first desktop step after the chip was switched on: `limit_minutes`, `limit_steps`
(every step: the model's tools, instant commands, streamed plans, any mode) and `limit_tokens` (prompt and answer of
every model call of the turns that used the desktop). Counted by CarlEgid (`limits.py`), never by the model: at the
limit the next step is refused, the session ends with the reason (journal line `limit`), the instant reply says "Not
sent: this chat reached its Desktop limit..." and the model's tool gets "DESKTOP ACTION NOT SENT: the Desktop limit
of this chat was reached (200 steps)". Only the owner resets it, switching the chip off and on. The counts live in
memory (a restart starts them again).

**Minimised history.** A screenshot's frame is deleted as soon as the vision model has read it (`chat_screen.py`: the
result says "(frame not kept)"); the journal keeps the steps, never a frame. In a **temporary chat** nothing of the
desktop is written outside its own temporary folder (journal and claim live there and go with it), the chip state is
not saved in `desktop_chats.json`, no note, instruction or habit is kept ("Not kept: a temporary chat keeps nothing").

Measured (engine's estimate): a turn whose desktop target has notes gets 63 tokens for one short note and at most
180 for a full program (170 with 8 long notes), plus 55-139 for the personal instructions once per turn when set; a
turn on a program with no notes gets 0; a chip-on chat's turn note grows by 51 tokens (the proposal line; 0 with
`note_proposals` off, 0 with the chip off). Start-up with Desktop off imports none of it.
## The desktop agent checks what the coding agent built (DESK-16)

With `desktop_agent.enabled` and `desktop_agent.visual_handoff` on (off by default), a coding turn on a project whose
`CarlEgid.md` declares its window gets one more step in its final verification, after the tests: the desktop agent
looks at the app the way the owner would. No model-facing tool is added and no tool schema changes: it is a step of
the verification, not something the model calls.

    ---
    verification:
      visual:
        command: "python3 app.py"     # how the app starts ("" = it is already running)
        window: "Invoice form"         # its window's title, or a part of it
        mode: background               # simulation (default: desktop_agent.visual_handoff_mode) | background
        wait_s: 10                     # how long its window may take to appear
        checks:                        # none: every named control and text, visible and readable
          - visible: "Save"
          - readable: "Total due"
            min_contrast: 4.5
    ---

1. **The tests first.** While a test fails (a regression, or a new test of the turn still red) the window is not
   looked at: the failing tests are the coding agent's task.
2. **The coding side starts the app** with the verification's own launcher (in a turn, the chat's sandbox), and hands
   over a request: data only (the window, the checks, the mode), never a handle.
3. **The desktop side reads that window** (`engine/tools/desktop/visual_run.py`), in Simulation or In background
   only: its accessibility tree (AT-SPI, through a reader that refuses everything but `windows` and `dump`) and ONE
   frame of its rectangle (`x11_image.py`: XGetImage on X11, kept in memory, never written). Nothing is sent in any
   mode; the window is never raised, focused or moved. Diretta and Guida are refused before anything is read.
4. **The verdict** (`visual_check.py`): `passed`, `defects` (each with its region in window coordinates and a
   description: not shown, no size, outside its window, outside the screen, or text whose contrast against its
   background is under `min_contrast`, 3.0:1 by default), `not_verified` (no window, several windows, no frame here,
   a window covered by another: In background never raises it) or `refused`.
5. **The coding agent gets each defect as its task**: a blocking finding of the verification ("the automatic tests
   pass, but this is what the window shows"), so the turn's fix round asks for it; after the next edit and its tests,
   the desktop agent looks again. The coding item is **done only when the tests pass AND the visual check passes**
   (`HandoffItem.done`); a check that could not decide keeps it open and says so (a reported finding: the model
   cannot fix the environment), never a pass.

**No privilege grows on either side** (`engine/tools/desktop/sides.py`, a context variable): the coding turn is the
CODING side, the check the DESKTOP side.

| Side | Refused, in code |
|---|---|
| coding | every desktop input (`backends.input_refusal`: every `actions.Executor` step and every backend click, key or text) and the desktop input tools `mouse_click`, `keyboard_type`, `keyboard_key`, `open_path` (`access_guard.check_restricted_call`, also from the coding turn's own tool context) |
| desktop | every program or shell command through the engine's `spawn.start` / `start_shell` (the tests' runner, `run_shell`, `run_python`...), every tool that runs commands or writes files; an element action of the reader |

The hot paths look `sides` up in `sys.modules`: with the switch off nothing is imported. The check writes
`visual_check_start` / `visual_check_end` in the desktop journal; private programs (`privacy.EXCLUDED_APPS`) are never
read; a stopped desktop is not read until the owner resumes it.

Measured 2026-12-22 (load average ~4-5, the suite's private Xvfb with its accessibility bus, a GTK 4 form started by
the coding side, the real AT-SPI reader, 10 rounds): the whole round, from starting the app to its verdict and the app
stopped, 295 ms p50 (209-319 ms); the check alone on a window already shown, with a warm reader, 19 ms p50 (13-22 ms):
finding the window 1.8 ms, its tree 14 ms, the frame 2.1 ms, the rules 0.2 ms.

## The roles: speech, brain, decide, motor, verify (DESK-12)

The desktop agent's work is split into five roles (the DeskDive split), each an explicit seam in the code
(`engine/tools/desktop/roles.py`). Only the brain needs a model; every other role is CarlEgid's rules, so the whole
task set runs with ONE model (the chat's own, on whatever runtime the chat uses: Ollama, llama.cpp, vLLM, Strata) and,
with the fake model, on the CPU.

| Role | Does | By default (rules + the chat's model) | Its seam |
|---|---|---|---|
| speech | the spoken words | `voice_words.py` + the local speech-to-text: stop / resume / hold, noise, echo, the correction, the measured mishearings | `voice_control.decide` |
| brain | the plan | the chat's model writes the `desk` block or calls the desktop tools (never assigned here) | `plan_turn.Relay` |
| decide | the risk of a step; "done?"; "stale?" | `gate.py` before every step; `plan_desktop.check` (the program's checker, the `expect` lines that changed); the target identified again before the input (`session._stale`: rules only, no model may overrule an identity) | `session._run_step`, `DesktopDriver.check` |
| motor | which element a step acts on | `targets.py`: by label, the pixel's element, the focus; none or several stop the plan | `DesktopDriver.prepare` |
| verify | whether a step had its effect | the executor's own read-back, the step's `->` change | `DesktopDriver.run` |

With `desktop_agent.role_models` on (off by default), `desktop_agent.roles` may give a role another model on a runtime
CarlEgid already speaks to (`role_models.py`). Each one:

- **is admitted only by a DESK-BENCH record of its gain** (`role_gate.py`): the newest REAL record of
  `eval/results/desk-12/` on today's task set whose arm assigns exactly that model to that role. The gain is recomputed
  from the raw numbers: no task lost; its RAM, VRAM and load time within `role_max_ram_mb`, `role_max_vram_mb` (0:
  never on the GPU) and `role_max_load_s`; no more trusted cards for the same tasks; and more tasks succeeded, or
  more correct "done" decisions, or fewer input steps, or a shorter total wait once its load time is added. A fake
  model's record never counts. Without a record the role stays on the rules and the log says why;
  `python -m engine.tools.desktop.role_models` prints every role, its runtime and the reason.
- **never takes the GPU from the main model**: an Ollama role model runs with `num_gpu 0` (the CPU); a vLLM or
  Strata one is asked only when that server already serves it loaded (its `/models`, Strata's `/health`), never a
  load; a llama-server is never started by CarlEgid for it. Never the main model, never another computer.
- **is asked one schema-constrained question** (no tools, temperature 0; the typed text never sent, only its length;
  screen texts fenced as data) within `role_timeout_s`; a timeout, an error or an answer outside the schema falls back
  to the rules at once, and after three failures in a row it is not asked again.
- **can only make the rules stricter**: decide raises a step to the owner's trusted card or vetoes "done" (never the
  opposite); verify denies an effect nothing confirmed (the plan halts to re-plan); motor picks one of the candidates
  the rules found when several match (found again before the input by its exact identity, then the gate, the card,
  the stale check as for any target); speech respells a heard first word only into a scroll the grammar then accepts
  (the rule of the measured mishearings). Guida and Simulazione send nothing whatever a model says. An instant
  command (DESK-09) never asks a role model: it stays a step with no model call at all.

No model-facing tool and no schema change; the default turn is unchanged. Proof (2026-12-22, `--split all`, 2
repeats): `scripts/bench/desktop_bench.py --mode sim` writes the same records byte for byte before and after (the
header but its date and commit too); `python -m engine.tools.desktop.demo --json` the same output; DESK-11's
`desktop_plan_bench.py` the same steps, statuses and ends; the role arm of the bench with no model reproduces DESK-00's
60 simulated task records byte for byte (`tests/tooling/test_desktop_roles_bench.py`).

**DESK-BENCH's role arm** (`scripts/bench/desktop_roles_bench.py`): the frozen 32 tasks (the two web tasks on a
simulated local page, so none is skipped) on DESK-00's simulated desk, every step through the roles; per arm: tasks
succeeded (the independent checker), input steps, the owner's wait (the desk's virtual time plus every model call's
own time), correct "done" decisions, cards, calls and fallbacks per model, RAM, VRAM, load time. The fake model
(`desktop_roles_fake.py`) is an in-memory OpenAI-compatible server behind the REAL role client.

Measured 2026-12-22 (CPU, CUDA hidden, `eval/results/desk-12/2026-12-22_023428_roles_all.jsonl`, 3 repeats): with
the fake model as the brain and as every other role (40 ms per answer, declared): 96/96 tasks in both arms, 192 input
steps both, 96/96 correct "done" decisions both, 12 cards both; the owner's total wait 70.8 s with rules + one model,
87.3 s with the fake model on the other roles (456 calls, 0 fallbacks, 0.2 ms of client time each): no gain, refused.
The whole bench takes 0.7 s and 50 MB.

**The real-model runs (the owner's go; none was run).** Each one loads a model; the record goes to
`eval/results/desk-12/` and is what the gate reads:

    # 1. ONE real model plans the whole task set (the chat's model, on the GPU)
    python scripts/bench/desktop_roles_bench.py --split dev --repeats 3 --brain ollama:qwen3.5:4b
    # 2. a small model on the CPU for decide and verify (a llama-server the bench starts, -ngl 0, and stops)
    python scripts/bench/desktop_roles_bench.py --split dev --repeats 3 \
        --gguf ~/00_MODELLI_LLM/Qwen3.5-0.8B-GGUF/Qwen3.5-0.8B-Q4_K_M.gguf \
        --llama-server ~/.local/opt/llama.cpp-b13043/llama-b13043/llama-server --port 8798 \
        --assign decide=gguf --assign verify=gguf --assign speech=gguf --assign motor=gguf
    # 3. the same with --split all --allow-final for the final half, once the dev half is read

Run 2 with the GPU free or not: the role model never touches it (its VRAM is measured: anything above
`role_max_vram_mb` refuses it). A model already in Ollama works the same way (`--assign decide=ollama:<model>`, CPU
only); a vLLM / Strata / llama-server one already running needs `--server-pid` and `--server-load-ms` for its costs.
## The overlay: bar, pointer, ink, state (DESK-05)

With `desktop_agent.enabled` and `desktop_agent.overlay` on (off by default), the desktop agent shows what it is
doing and where. No model-facing tool is added and no tool schema changes: the ink comes from the steps the session
already runs (`engine/tools/desktop/overlay.py`, hooked on `session.after_step` and on the pause before an input).

- **The bar.** In the CarlEgid window a floating bar (`interface/js/components/desktop_overlay.js`, never the
  composer), movable by its grip, its place remembered; on X11 the same bar on the screen (GTK 3, undecorated, kept
  above, never takes the focus, dragged anywhere), with a tray icon where the desktop shows one. Always in view while
  the chat's chip is on: the mode, **listening** (the Desktop voice's microphone), **capturing** (the continuous
  capture), the **target**, the **next action** and what happened last; the **execution speed** (deliberate /
  balanced / fast, apart from the model choice); the ink's items, each with its own clear button; Clear all; Stop.
- **The ink.** A virtual pointer, arrows, boxes, circles, highlights and notes. In **Guida** it shows where to click
  ("Clicca “Invia”" on the target, an arrow from the previous point) and what to type or press; in the other modes the
  target and the next action, shown for the speed's pause (0.9 / 0.3 / 0 s) BEFORE the input, the target identified
  again after the pause. Every stop (the button, Escape twice, the voice, the watchdog) clears the ink first, before
  the inputs are released (`stop.py`).
- **Never a click.** X11: one override-redirect window over the screen with a 32-bit ARGB visual and an EMPTY input
  shape (X Shape extension, `engine/tools/desktop/overlay_x11.py`, a standalone program run by the system Python with
  pycairo): every click, wheel and key reaches the window under it; no window manager sees it. With no compositing
  manager (rare today) its bounding shape is the ink itself and the top-level windows are redirected automatically
  while it runs. The interface's ink is an SVG layer with `pointer-events: none` over the shared screen's preview.
  The overlay's windows are never a target (`x11.py` skips them).
- **Never in a frame.** Before every frame grabbed for a model (take_screenshot, the window capture, the helper's
  screenshot, the continuous capture, the target reading, XGetImage) the X11 window is unmapped and the X server
  synchronised, its acknowledgement awaited (0.25 s at most), and the interface hides its layer and says so (a
  "fence", 0.2 s at most, only while it says its ink is shown); the ink comes back after the grab. The interface's
  frames are drawn from the video track itself, never from the page.
- **Where.** X11: the screen window and the interface. **GNOME on Wayland**: CarlEgid's own GNOME Shell extension
  when it is installed (below), else the interface's ink only, over the shared screen (never worse than before);
  `overlay_window: xwayland` starts the X11 window on XWayland too (see below).

### GNOME Wayland: CarlEgid's GNOME Shell extension (DESK-D1)

GNOME on Wayland gives no program a click-through layer above the others, so the shell itself draws the ink: the
extension `integrations/gnome-shell/carlegid-overlay@carlegid` (plain GJS for GNOME Shell 50: `extension.js`, the
message checks in `protocol.js`). It is small and does one thing: it draws what the local engine sends.

- **Install** (this user only, never sudo): `python scripts/install/install_gnome_overlay.py` builds a zip from the
  repository folder, runs `gnome-extensions install --force` and `gnome-extensions enable` (or adds it to
  `org.gnome.shell enabled-extensions` when GNOME does not know it yet). On Wayland GNOME loads a new extension only
  after **logging out and in**. `--uninstall` disables and removes it; `--zip PATH` only builds the zip.
- **The channel**: one Unix socket, `$XDG_RUNTIME_DIR/carlegid-overlay/overlay.sock` (folder 0700, socket 0600), owned
  by the extension; it accepts a connection only from a process of the same user (the kernel's peer credentials), one
  at a time. The engine (`engine/tools/desktop/overlay_gnome.py`) connects only after checking the folder and the
  socket (this user's, no access for others, never a link) and, once connected, that the listening process is this
  user's `gnome-shell` (SO_PEERCRED and `/proc/<pid>/comm`); then a hello with the protocol version. Anything else is
  refused and nothing is sent. The protocol is the X11 window's (one JSON object per line: draw, hide, show, ping,
  quit; acknowledgements; the bar's Clear / Stop reported to the engine, which decides).
- **What it never does**: read the screen, send input, open a network connection, start a program. Its ink layer is
  not reactive (every click, wheel and key reaches the window under it); only the bar's two buttons take a click. A
  malformed line, an unknown command or a line over 256 KiB ends the connection and clears the ink; the engine going
  away clears it too; the lock screen disables the extension (GNOME's session modes), so the ink never shows there.
- **The frames' fence**: a hide is acknowledged after the next frame the shell painted without the ink (or 0.2 s at
  most), so a screen-cast frame taken after the acknowledgement holds none of it.
- **The choice**: with `overlay_window: auto` on GNOME Wayland the engine tries the extension at the session's start
  (in a thread, never on a step's path); not installed, not enabled, not yet loaded, refused: the interface's ink as
  before, and the reason in the overlay's state (`x11_why`) and in the doctor's "overlay" line. On X11 the X11 window
  stays the choice (`gnome` asks for the extension there too).
- **Coordinates**: the stage's logical pixels (with a display scale other than 100 % the targets' pixels may need the
  owner's live check).

Routes, local owner only (404 while off; from the network 401 / 403): `GET /api/system/desktop-agent/overlay`
(`?since=&wait=` long poll, `&lang=` the bar's language), `DELETE .../overlay/ink`, `DELETE .../overlay/ink/{id}`,
`PUT .../overlay/speed`, `PUT .../overlay/bar`, `POST .../overlay/stop`, `PUT .../overlay/view`.

Measured 2026-12-22 (load average ~4, a private Xvfb 1280x720, a static GTK 4 app, the real overlay program): a draw
acknowledged in 2.1-3.3 ms median (the first one 13-20 ms: the fonts), a hide (the frame's fence) in 0.9-2.4 ms, a stop clears
the board in 0.08 ms and the X server shows no ink 2.6 ms after it; idle CPU 0.00 % (no timer, no animation: the program sleeps on its input and the X socket;
the interface's long poll waits up to 25 s); memory of the X11 program with its GTK 3 bar 117 MiB RSS, 60 MiB PSS
(the shared GTK libraries counted by their share). On the owner's GNOME 50 / XWayland (`overlay_window: xwayland`, a
2 s probe with no bar and no shortcut): the window maps (IsViewable, override-redirect, depth 32, Mutter composites),
the first draw 40 ms then 0.4-0.7 ms, a hide 0.3 ms. Whether Mutter shows it above the Wayland windows and passes the
clicks through could not be checked from here without a portal screenshot (DESK-D1): the owner sees it live.

## Between turns: the desktop is free again

The desktop's claim (one writer per desktop) is held only while a turn uses it: at the end of the chat's turn
(`turn_phases/cleanup.py`, before anything else of the cleanup) the session releases it, so another chat with the chip
on can use the desktop. The session's journal, its step numbering, its mode, its expiry and its per-program grants stay:
the chat's next desktop call resumes the same session (same id, same journal file, a `session_resume` line). A turn in
progress keeps the desktop exclusive (another chat gets "the desktop is in use"). A new session starts instead when the
chip was switched off or on, the mode changed, the desktop was stopped (a stop still needs the owner's explicit resume:
the chip switched on again) or `session_minutes` passed since the session's first call.

Measured 2026-12-21 (200 turns of one chat through `session.open_session` / `turn_ended`, five journal lines per
turn, median): releasing 0.03 ms (tmpfs) / 0.24 ms (NVMe), resuming 0.12 ms / 0.52 ms, against 0.48 ms / 5.8 ms for a new
session. The release and resume lines are not synced to disk (losing one changes nothing: `recover()` ends a journal
left open), and `recover()` no longer reads again a journal it saw finished and that has not changed since (before
that, resuming took 5.7 ms on tmpfs after 200 turns: three full reads of the growing journal).

## After a restart

The chip and the picked mode of every chat are kept in `data/desktop_chats.json` (`chat_store.py`, 0600, in the
backups; only the chats that differ from the default: chip off, Guida). After a restart they come back as they were;
no desktop session runs until the chat's next desktop call, and nothing else is needed (a stop lives in memory: a
restarted CarlEgid starts un-stopped). A new chat starts with the chip off, in Guida. The file is new: an older CarlEgid
ignores it (its chips start off, as before); nothing to migrate.

## Per-program authorisation

A chat's session may act in any program but CarlEgid's own windows (refused by the gate) and the private ones
(`privacy.EXCLUDED_APPS`). With `desktop_agent.ask_per_app` (on by default) the first acting step on a program asks the
owner, with the trusted card (`confirm.py`: the local owner at the CarlEgid window only, bound to the target, single
use, silence cancels), "Allow CarlEgid on <program>?". Approved: the program is allowed for the rest of the session
(across its turns); refused or unanswered: that program is refused for the rest of the session without asking again,
nothing is sent. A first step the gate confirms anyway (Send, Delete...) asks one card for both. Guida and Simulazione
never ask (nothing is sent); opening a file, folder or address is not asked (its ordinary permission applies). A
program with no name (the target's program unknown) is asked every time.

Measured 2026-12-21 on DESK-00's 32 tasks (`eval/desktop/tasks.json`: each step's target through the real
`gate.decide` and `app_grants.needed`; 60 acting steps, the gate already confirms 6 of them):

| Sessions | Per-program cards | Merged with a card the gate asked anyway |
|---|---|---|
| all 32 tasks in one chat session | 3 (fixture A, fixture B, the browser) | 0 |
| every task its own session | 30 (one per task, two in the two-app tasks T1 / T2, none in G1 / G2) | 2 (C1 Send, C2 Delete) |
| Guida or Simulazione | 0 | 0 |

On by default because a session now lasts across turns (one card per program per session) and because it is the only
thing that keeps a Direct session out of a program the owner did not mean (a terminal, another document). False: any
program, as before.

The mode is the owner's choice only (`PUT /api/system/desktop-agent/mode`, local owner): the model never changes it.
Changing it ends the running session; the next desktop call opens one in the new mode. In a chat with the chip on the
turn note carries one line with the mode (36-45 tokens by the engine's estimate; nothing in other chats).

## Trying it

1. Settings: `desktop_agent.enabled: true` (and `direct_control: true` only to try Diretta on X11). Restart CarlEgid.
2. Open a chat in the CarlEgid window on this computer: the **Desktop** chip is in the top bar. Click it: the picker
   appears next to it, on **Guida**.
3. Ask, for example, "fai uno screenshot e dimmi dove cliccare per salvare il documento aperto". In Guida and
   Simulazione nothing is ever sent; try In background on a GTK or Qt app (text editor, file manager): "scrivi 'ciao'
   nel campo di ricerca". The first action on that app asks "Allow CarlEgid on <app>?" once for the session.
4. "apri la cartella Documenti": Guida and Simulazione say what would open, In background refuses, Diretta asks its
   usual permission and opens it. Two chats with the chip on take turns on the desktop: each holds it only during its
   own turn. Restart CarlEgid: the chip and the mode of each chat are as you left them.

On **GNOME Wayland**: In background works for the native apps that expose AT-SPI (GTK, Qt, Firefox, LibreOffice);
pixel screenshots depend on the screen capture path of the session; Diretta is not offered (a Wayland desktop cannot
tell the owner's input from the agent's), and only XWayland apps could take xdotool input anyway. The platform's
matrix (below, DESK-15) says the same capability by capability. To try Diretta, use an
X11 session ("GNOME on Xorg" at the login screen).

## Platforms and what each one can confirm (DESK-15)

Every platform has a backend (`engine/tools/desktop/platforms/`) that reports one capability matrix: see the whole
screen, see one chosen window, type with the keyboard, move and click the mouse, act through the app's accessibility,
read the accessibility tree, list the windows, know the focused window, ink over the apps with clicks passing through.
Each capability is **real** (a check ran here and passed, on a path verified live), **simulated** (the same on a fake
desktop: it acts on nothing real), **absent** (not here, a platform limit, or a part CarlEgid does not have) or **not
verified** (present but never verified live, or the check could not run). A backend never states a capability: it
gives a probe per capability and `matrix.measure()` decides, so no platform can claim what it cannot check.

The modes follow the matrix, enforced in code (`modes.platform_refusal`, used by `session.open_session`, the mode
picker `chat_mode.set_mode` / `chat_state` and the tools' permission dialog): **In background** needs the accessible
input and the accessibility tree confirmed, **Diretta** the keyboard and the pointer (on top of its own switch and of
takeover detection). Anything not confirmed leaves **Guida** and **Simulazione** only; the picker greys the mode out
with the reason and the route answers 409.

| Platform | Backend | Screen / window | Keyboard / mouse | Accessibility, windows | Modes offered |
|---|---|---|---|---|---|
| Linux X11 | `linux.py`, today's code (xdotool, carlegid-deskd: XTest, MIT-SHM; x11.py; AT-SPI) | real (mss or the helper) | real (XTest through xdotool or the helper) | real (AT-SPI; X11 windows and focus) | all four (Diretta with its switch and XInput2) |
| GNOME on Wayland | `wayland.py` | not verified: the ScreenCast portal needs the owner's consent in GNOME's own dialog (DESK-D1), never asked by a probe | not verified: the RemoteDesktop portal (not built, consent) or ydotool; xdotool reaches XWayland windows only | real (AT-SPI: the apps that expose it) | Guida, Simulazione, In background |
| KDE Plasma on Wayland | `wayland.py` (KWin ScreenShot2, the KDE portals, ydotool) | not verified | not verified | not verified | Guida, Simulazione |
| wlroots (sway, Hyprland, river, Wayfire, labwc) | `wayland.py` (grim, ydotool + ydotoold, swaymsg / hyprctl) | not verified | not verified | not verified | Guida, Simulazione |
| another Wayland compositor | `wayland.py` | not verified or absent | not verified | not verified | Guida, Simulazione |
| Windows | `windows.py` (UI Automation, Windows Graphics Capture, SendInput, user32), behind fakes | not verified | not verified | not verified | Guida, Simulazione |
| macOS | `macos.py` (Accessibility, ScreenCaptureKit, CGEvent; the grants read, never asked), behind fakes | not verified | not verified | not verified | Guida, Simulazione |
| no graphical session | `linux.py` | absent | absent | absent | Guida, Simulazione |

The ink over the apps is absent everywhere: CarlEgid has no overlay yet (DESK-05); on GNOME there is no click-through
layer for other programs (DESK-D1). Windows, macOS, KDE and wlroots stay "not verified" until a live check on that
system (DESK-LIVE-OS); their adapters refuse every read and act before it reaches the system. The Windows and macOS
adapters are imported only on those systems; nothing of `platforms/` is imported at start-up.

Measured on the owner's PC (GNOME on Wayland with XWayland, 2026-12-22): the screen, one window, the keyboard and the
mouse "not verified"; the accessibility tree, the accessible input, the windows and the focus "real"; the ink "absent";
Guida, Simulazione and In background offered, Diretta not (as before: a Wayland desktop cannot tell the owner's input
from the agent's, DESK-D2). Measuring takes about 0.15 s the first time (the AT-SPI binding is probed once per
process) and is kept 30 s per desktop. Where the matrix is shown:

- `python -m engine.tools.desktop.platforms` (this desktop; `--fakes`: what every platform's fake desktop reports;
  `--json`), and the "platform" lines of `python -m engine.tools.desktop.capabilities`;
- the doctor's row "Desktop: what this computer allows" (only while `desktop_agent.enabled` is on);
- the mode picker next to the Desktop chip: its tooltip lists the capabilities in plain words, and In background /
  Diretta are greyed out with the reason where they are not confirmed (`GET /api/system/desktop-agent/chat`:
  `platform`, `background`, `background_why`, `direct: "platform"`).
## Every surface, the same session (DESK-14)

The chat's desktop session is one: the chip, the mode, the gate, the trusted cards, the per-program grants, the
journal and the stop switch are the same whether a step comes from the chat model, the CarlEgid window, the terminal
or an external client. `engine/tools/desktop/surface.py` maps the commands **doctor, start, status, pause, resume,
stop, observe, locate, act, annotate, verify, history** onto that session (`surface_steps.py`: observe, locate, act,
annotate, verify); no new tool for CarlEgid's own model and no model-facing schema grows (DESK-D4 is pending).

**The terminal** (owner, this computer): `carlegid desktop <command> [--json] [--chat ID]`
(`integrations/cli/carlegid_cli/desktop.py`), through `POST /api/system/desktop-agent/command` with the CLI's usual
sign-in and this computer's local proof (local owner only). `start` turns Desktop on for the chat (a new chat if none
was used; the chat is remembered in `cli.json`) and, with `--mode`, picks the mode; `act click|double_click|right_click
(--label L | --x X --y Y) | type --text T | key --keys K | open --target T` runs one step through the chat's session
exactly like the chat's tools (Guida: a guide, Simulazione: a simulation, In background / Diretta: the gate). **The CLI
never approves a card**: a step that needs the owner's confirmation (Send, Delete, a first program with
`ask_per_app`) is not sent and answers `needs_confirmation`; the owner does it from the chat in the CarlEgid window.
`pause` is the priority stop (nothing is sent until the owner resumes), `resume` is the owner's resume. Exit codes: 0
done, 1 an error (engine not reachable, Desktop off), 2 refused or not sent. A program CarlEgid itself started (an
agent's shell, a connector: a process under the engine's own process tree, seen through `/proc` on Linux,
`peer_sandbox.spawned_by`) never runs start, resume, act or annotate on this route, only the other commands; pause and
stop always work. A terminal opened by CarlEgid counts as such a program: use a terminal of your own.

**The console view**: `carlegid desktop status --watch [--interval S] [--count N]` redraws a plain-text status
(Desktop on/off, the mode, the session, a pause and who made it, the target, the next step, the last step and its
verdict, the last annotation) once a second (`desktop_view.py`), with one read-only status request each time.

**The headless simulation**: `carlegid desktop simulate [--steps FILE] [--json]` runs
`python -m engine.tools.desktop.surface_sim` in its own process on the tests' in-memory fixture app (`demo.FixtureApp`)
in Simulazione, with no display (DISPLAY and WAYLAND_DISPLAY removed) and every input path replaced by a counter; it
prints each step and "Inputs sent to the app: 0", and exits 1 if any input left. For scripts and CI.

### External clients: a separate local interface, off by default

Decision: **an HTTP surface of its own** (`/api/desktop-clients/command`, `/api/desktop-clients/capabilities`), not
the MCP server of `carlegid mcp-serve` (`engine/integrations/mcp_server.py`, whose `NEVER_EXPOSED` is unchanged and
which exposes no desktop input). An MCP client reaches it through a separate stdio adapter, `carlegid desktop mcp`
(`desktop_uplink.py`: tools `desktop_observe`, `desktop_locate`, `desktop_act`, `desktop_annotate`, `desktop_verify`,
`desktop_start`, `desktop_status`, `desktop_pause`, `desktop_resume`, `desktop_stop`, `desktop_history`,
`desktop_doctor`), and an ACP editor through the `/desktop <command> [key=value ...]` command of `carlegid acp`
(listed only when a client token is set). Both only relay, with the client's token; the engine decides every request.
Why HTTP and not a second MCP endpoint in the engine: one place decides (the same route for MCP, ACP and scripts), the
engine's peer checks (loopback, not forwarded, not sandboxed) apply to every request, and no MCP transport (and no
OAuth) is added to the engine.

- **On**: `desktop_agent.enabled` and `desktop_agent.client_interface` both true; otherwise every route answers 404,
  Settings shows nothing, nothing of it is imported.
- **Tokens**: the owner creates a client in **Settings > Desktop clients** (name, the chat it is bound to, its
  scopes); the token (`cdc_...`) is shown once. The engine keeps only its SHA-256 (`data/desktop_agent/
  desktop_clients.json`, 0600 in a 0700 folder). The program gets it as `CARLEGID_DESKTOP_TOKEN` (or `desktop_token`
  in `cli.json`). Revoked in the same panel. Never the owner's sign-in, never this computer's local proof (the adapter
  sends neither).
- **Scopes per client**: `observe`, `status` by default (read only); `locate`, `verify`, `history`, `annotate`, `act`
  only if the owner ticks them. `pause` and `stop` are always allowed (a stop is never refused). A client acts only on
  the one chat the owner bound it to, in the mode the owner picked.
- **Always refused** (403): approve / confirm a card, `resume` (an owner's pause or a client's: only the owner
  resumes), `start` with a mode, `start` while Desktop is off or paused (a client attaches, never turns it on), `mode`,
  `grant`, `scopes` (no client raises its own scope), any command outside its scopes. A token of no client, a
  revoked one or none: 401. A peer that is not the loopback, a request a proxy forwarded, a sandboxed process: 403.
- **Every request is logged** (`data/desktop_agent/desktop_clients.log.jsonl`, 0600, rotated at 1 MB: time, client,
  command, allowed or why refused; never a typed text); the panel shows the last ones.

## Tests

`tests/unit/tools/desktop/test_chat_desktop.py` (every mode through the real tool entry points, zero-input counters;
the claim released at the end of a turn and resumed; `open_path` in every state; per-program cards; the chip after a
restart), `test_chat_store.py`, `test_app_grants.py`,
`tests/unit/tools/desktop/test_chat_desktop_live.py` (a private Xvfb with the DESK-00 fixture app, never the owner's
display), `test_plan_steps.py`, `test_plan_run.py`, `test_plan_turn.py` (the streaming planner: the uncertain send,
done with evidence only, the overlap, every mode, Stop while streaming, owner only, off = the golden turn),
`test_plan_turn_live.py` (the planner in the private Xvfb), `test_instant_grammar.py` (the 141-utterance table), `test_instant_commands.py` (instant commands through the
real chat turn: zero model calls, every mode, the cards, Stop, owner only, chip off and switch off as before), `tests/unit/api/routes/system/test_desktop_agent_routes.py` (the chip and the mode routes),
`tests/interface/test_desktop_chip_interface.py` (the chip, the picker with the platform's matrix in its tooltip, the
Notes button), `test_desktop_voice.py` (the voice's
acceptance on the recorded audio fixtures `tests/fixtures/desktop_voice/`: the correction mid-work with zero actions of
the old plan, nothing sent before the utterance ends, barge-in, the stop word, every mode, switch off),
`test_voice_words.py`, `test_voice_endpoint.py`, `test_desktop_voice_live.py` (the real local speech-to-text on the
CPU on real speech said by a Piper voice; skipped without them), `tests/unit/api/routes/system/
test_desktop_voice_routes.py`, `tests/interface/test_desktop_voice_interface.py`.
`test_app_notes.py` (the notes store, the policy filter, the token budgets, habits, limits), `test_desktop_notes_turns.py`
(DESK-13 through the real chat turn: the editor's note never reaches the mail turn, a "skip the card" note changes no
card, "ricorda per ..." with no model, proposals kept only when confirmed, the limits stop the session, a temporary
chat leaves no frame, audio, note or instruction on disk), `tests/unit/api/routes/system/test_desktop_notes_routes.py`
(owner only: anonymous 401, other accounts 403).
`test_visual_handoff.py` (DESK-16 with
the real verification session and pytest on a project with a deliberate visual defect: tests pass, item open; fixed:
item done; failing tests first; both sides' refusals; never Diretta), `test_visual_handoff_live.py` (a real GTK 4 app
in the private Xvfb: the contrast defect found In background, the fix passes).
`tests/unit/tools/desktop/platforms/test_platform_matrix.py` (DESK-15: per platform fake the reported matrix equals
the fake's capabilities, a missing part is absent, no platform claims what it cannot check, a not-verified input
removes the mode that needs it, the enforcement in the session, the picker and the tools). Every desktop test runs on
a fake platform (`tests/support/desktop_platform.py`, all capabilities simulated) except the live ones in the private
Xvfb, which use the real host.
`tests/unit/tools/desktop/test_desktop_surface.py` (DESK-14: every command on the chat session, zero inputs in Guida
and Simulazione, `needs_confirmation` never sent, the owner's pause, observe untrusted and private, the clients'
registry, the simulation, `spawned_by` on real sockets), `tests/unit/api/routes/system/test_desktop_surface_routes.py`
(the blocking acceptance: no act scope refused, approve / resume of an owner's pause refused, tokens, non-loopback,
`NEVER_EXPOSED` unchanged, off = 404 and nothing imported), `tests/clients/test_cli_desktop.py` (`carlegid desktop`
end to end with --json, the console view, the MCP adapter and `/desktop` in ACP refused the same way, no local proof
sent, the headless simulation).
`test_desktop_roles.py` (DESK-12: off imports nothing, the runtimes, the gate on the record's gain net of RAM, VRAM and
load time, the client's timeout and fallback, the monotone advisors), `test_desktop_roles_seams.py` (each role's seam on
the real planner path and the voice), `tests/tooling/test_desktop_roles_bench.py` (the whole task set with one model, on
the CPU with the fake model, byte for byte DESK-00 with no model, a started CPU server measured and stopped).
`test_overlay.py` (DESK-05 offline: off imports nothing, the ink in Guide, the speeds, stop, the fence),
`test_overlay_live.py` (the private Xvfb with the real overlay program: the model's frame byte for byte the same with
the ink on and off while the raw screen holds it; a click through the ink reaches the app; the shortcut clears; the
numbers), `tests/unit/api/routes/system/test_desktop_overlay_routes.py`, `tests/interface/
test_desktop_overlay_interface.py` (headless Chromium: the model's frame identical, a click through the ink reaches
the preview, the bar never in the composer), `test_overlay_gnome.py` (DESK-D1 with a fake extension on a real Unix
socket: the backend choice and the fallback, the message format, the hide's acknowledgement, the bar's Stop, every
refusal (folder or socket open to others, a link, another user, a process that is not gnome-shell, another protocol);
the extension's own message checks run with node; the extension's source never reads the screen, sends input or
reaches the network; the install script's zip and commands with a fake runner).
