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
| open | "apri la calcolatrice", "avvia il terminale", "apri la cartella Documenti", "vai su github.com", "open youtube.com" | the app, folder or site, only when exactly ONE exists (an app by its name in the language used; a folder by its XDG name, a path, or, after "cartella", one folder of the home) |
| dictation | "scrivi la frase scorri in basso", "scrivi: ...", "scrivi 'ciao'", "digita 1234", "type hello" | ONLY the text, whatever words it holds |

Never a command (the model's turn, as before): "scrivi una mail a Mario" (no dictation marker: it asks to compose),
"scrivi il testo della lettera", quoted words outside a dictation ("cosa fa \"scorri in basso\"?"), negations ("non
scorrere", "don't press enter", "mai", "senza": nothing is done), questions without a polite opener ("scorri in
basso?"; "puoi scorrere in basso?" is a request), two commands ("scorri in basso e poi clicca su Salva"), words left
over, a key that is not one combination, "avanti" and "vai avanti" (also "go on"), "ingrandisci" (also "maximise"),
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
tell the owner's input from the agent's), and only XWayland apps could take xdotool input anyway. To try Diretta, use an
X11 session ("GNOME on Xorg" at the login screen).

## Tests

`tests/unit/tools/desktop/test_chat_desktop.py` (every mode through the real tool entry points, zero-input counters;
the claim released at the end of a turn and resumed; `open_path` in every state; per-program cards; the chip after a
restart), `test_chat_store.py`, `test_app_grants.py`,
`tests/unit/tools/desktop/test_chat_desktop_live.py` (a private Xvfb with the DESK-00 fixture app, never the owner's
display), `test_instant_grammar.py` (the 141-utterance table), `test_instant_commands.py` (instant commands through the
real chat turn: zero model calls, every mode, the cards, Stop, owner only, chip off and switch off as before), `tests/unit/api/routes/system/test_desktop_agent_routes.py` (the chip and the mode routes),
`tests/interface/test_desktop_chip_interface.py` (the chip and the picker).
