# Desktop mode in the chat

The chat's **Desktop** chip and the mode picker next to it (top bar, never the composer) decide what the chat model's
desktop tools (`take_screenshot`, `mouse_click`, `keyboard_type`, `keyboard_key`) do in that chat.
Code: `engine/tools/desktop/chat_desktop.py` (the input tools), `chat_screen.py` (`take_screenshot`), `chat_mode.py`
(the picker), on top of the desktop session (`session.py`), the gate (`gate.py`), the modes (`modes.py`), target
selection (`targets.py`) and the action set (`actions.py`).

## Switches

| Setting | Default | Effect |
|---|---|---|
| `desktop_agent.enabled` | `false` | off: no chip, no picker, the four tools exactly as before (nothing of the desktop agent is imported) |
| `desktop_agent.direct_control` | `false` | the picker offers **Diretta** (only on X11 with XInput2) |
| `desktop_agent.session_minutes` | `30` | a chat's desktop session ends after this long; the next desktop call opens a new one |
| `desktop_agent.watchdog_s`, `double_escape` | `10`, `true` | the priority stop paths (DESK-03) |

## What each state does

| Chat state | `take_screenshot` | `mouse_click`, `keyboard_type`, `keyboard_key` |
|---|---|---|
| chip off | as today (its own permission dialog) | refused: "turn on Desktop in the chat's top bar"; nothing sent, no dialog |
| **Guida** (default) | frame masked, text fenced as untrusted | nothing sent: where it would act, on what, what the gate would say |
| **Simulazione** | same | nothing sent: the planned step, its target, the gate's verdict |
| **In background** | same | an element's own accessibility action or text only (AT-SPI); keys, double / right clicks and elements without an action are "not possible in background", never escalated |
| **Diretta** | same | the real pointer and keyboard (xdotool through `actions.Executor`; tree refs through today's element path) |

With the chip on, every call is one step of the chat's desktop session, opened at the first desktop call (lazily: a
chip switched on and never used claims nothing; opening one takes under 1 ms). The gate decides on the target as it is
now, a risky step (send, delete, close, a password...) gets the trusted confirmation card in the CarlEgid window, the
target is identified again before the input, the step is journalled before the input (`data/desktop_agent/journal`),
and the chat's Stop button, the chip switched off, the watchdog or Escape twice stop it. Only the owner's own turns act:
an automation, a delegated agent (the `computer` specialist included), an MCP client or a user connected from the
network is refused in a chat with the chip on. Private programs (`privacy.EXCLUDED_APPS`: password managers, banking)
are never acted on, and their windows and every password / PIN / card field are blacked out of a frame before the vision
model reads it (no frame at all when one cannot be placed).

The mode is the owner's choice only (`PUT /api/system/desktop-agent/mode`, local owner): the model never changes it.
Changing it ends the running session; the next desktop call opens one in the new mode. In a chat with the chip on the
turn note carries one line with the mode (36-45 tokens by the engine's estimate; nothing in other chats).

## Trying it

1. Settings: `desktop_agent.enabled: true` (and `direct_control: true` only to try Diretta on X11). Restart CarlEgid.
2. Open a chat in the CarlEgid window on this computer: the **Desktop** chip is in the top bar. Click it: the picker
   appears next to it, on **Guida**.
3. Ask, for example, "fai uno screenshot e dimmi dove cliccare per salvare il documento aperto". In Guida and
   Simulazione nothing is ever sent; try In background on a GTK or Qt app (text editor, file manager): "scrivi 'ciao'
   nel campo di ricerca".

On **GNOME Wayland**: In background works for the native apps that expose AT-SPI (GTK, Qt, Firefox, LibreOffice);
pixel screenshots depend on the screen capture path of the session; Diretta is not offered (a Wayland desktop cannot
tell the owner's input from the agent's), and only XWayland apps could take xdotool input anyway. To try Diretta, use an
X11 session ("GNOME on Xorg" at the login screen).

## Tests

`tests/unit/tools/desktop/test_chat_desktop.py` (every mode through the real tool entry points, zero-input counters),
`tests/unit/tools/desktop/test_chat_desktop_live.py` (a private Xvfb with the DESK-00 fixture app, never the owner's
display), `tests/unit/api/routes/system/test_desktop_agent_routes.py` (the chip and the mode routes),
`tests/interface/test_desktop_chip_interface.py` (the chip and the picker).
