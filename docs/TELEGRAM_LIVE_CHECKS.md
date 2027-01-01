# Telegram: live checks on the phone

What the owner tries by hand, with his own phone and bot, to confirm what the offline tests (a fake Telegram API,
`tests/unit/integrations/channels/test_telegram_*.py`, `test_remote_control_telegram.py`) cannot: the real Bot API, the
real app. Code: `engine/integrations/channels/telegram*.py`, `channels/inbound.py`, `channels/base.py`; the PC side
`interface/js/components/remote_control.js` (the R button) and `phone_handoff.js`.

How to use it: do the checks in order; tick each one, and for a failure write down what the phone showed and the time
(the engine's log is `data/logs/engine.log`). The switches of part C are OFF by default: turn ONE on at a time in
`config/settings.local.yaml` (`integrations: telegram: <switch>: true`), restart CarlEgid, check it, then decide
whether it stays on. Nothing here needs the GPU beyond a normal chat.

## A. Setup and safety (switches as they are today)

| # | Try | Expected |
|---|---|---|
| A1 | PC: click the grey **R** in the chat bar; create a bot with @BotFather (`/newbot`), paste its token, optionally your own @username | The token is accepted (checked with Telegram); a one-time pairing code and a link to the bot appear. The token is never shown again and is not in `settings.yaml` |
| A2 | Phone: open the bot from the link (or send the code) within 10 minutes | "Paired with CarlEgid…" with the help text; the **R** turns green |
| A3 | From ANOTHER Telegram account (or a group), write to the bot; also send a wrong code | No answer at all, ever. Several wrong codes in a row cancel the pending pairing (a new code must be made on the PC) |
| A4 | Phone: `/help`, then a plain question ("che ore sono a Tokyo?") | The help lists `/new`, `/chats`, `/continue N`, `/mirror`; the answer arrives formatted (bold, lists, code), long answers split into several messages, never cut |
| A5 | Send 7 or more messages within one minute | From the 7th: "Too many messages: wait a minute and try again" (once a minute), nothing else |
| A6 | Ask for something that needs the computer ("apri il file X", "esegui ls") | A polite refusal: from Telegram CarlEgid cannot use files, programs or the desktop; nothing runs on the PC |
| A7 | Ask "ricordami tra 5 minuti di bere" | The reminder is set without asking (the owner's own reminder, the only automatic approval) and arrives on time |
| A8 | Ask for an action outside the channel's tools ("manda una mail a …", "crea un evento in calendario") | Not done: the calendar is only read from Telegram, and any request that would need a permission is refused at once with "approve it in CarlEgid"; nothing is approved from the phone |
| A9 | Send a voice note (Italian) | It is transcribed by CarlEgid's speech recogniser and answered as text; an inaudible note gets "I could not understand the voice note" |
| A10 | Send a photo with no text, then a PDF | Photo: "what is in this image" is answered from the picture. PDF: it joins the chat and is answered. A file over the limit gets "could not be downloaded" |
| A11 | Share a location | A location card in the chat (an OpenStreetMap link in the answer when relevant) |
| A12 | "Cerca sul web e cita le fonti: …" | The answer ends with numbered sources and their links (the PC's source cards as text); cards that only make sense on the PC are left out |
| A13 | `/new`, then `/chats`, then `/continue 2` | A new chat starts; the list shows recent chats; the second one continues (the PC shows "continues on Telegram" on that chat) |
| A14 | `/mirror on`, then write in the same chat on the PC | The PC answer also arrives on the phone ("On the PC you asked: …" then the answer). `/mirror off` stops it |
| A15 | PC: with the replica on (default), start a turn in a chat on the PC | The phone shows the question, ONE status message updated with the steps, then the answer and its files; a reply from the phone continues that chat |
| A16 | Open a confidential chat on the PC (health, legal or financial files) and ask in it from the phone | No dialogue: only a generic notice (no category, no data); its PC turns are not mirrored |
| A17 | PC: click the green **R** (off), send two messages from the phone, click **R** again (on) | While off nothing is read or answered; back on, the messages sent meanwhile are skipped (not answered late); the pairing is kept |
| A18 | PC: press **WEB** (red), then from the phone ask "cerca sul web le notizie di oggi" | The bot still receives and answers (its own connection to Telegram is not the turn's work: this is the check), but no web tool is offered to that turn and the answer says plainly that the Internet is blocked by your WEB button; any attempt that was made shows in the PC's WEB alert (where, what). Press WEB again (green) and ask again: it searches |
| A19 | Put a PC chat in away mode ("vado via, procedi"), then write in that chat from the phone | A Telegram message does not change away mode (channel turns never enter or leave it); the return card waits on the PC with what was held |
| A20 | PC Settings > Integrations: unpair | The bot stops answering at once; pairing again needs a new code |

Known: a bot that had a webhook set elsewhere must have it removed by hand (`deleteWebhook`) before CarlEgid's polling
can receive anything (TODO_LIST, Telegram).

## B. Agent tasks from the phone (`integrations.telegram.tasks.enabled: true`, a project or folder set)

| # | Try | Expected |
|---|---|---|
| B1 | "@carlegid aggiungi un test per la funzione X" | A task starts in its task chat in plan mode (read only by default); its progress in one status message updated as it goes; a report at the end (shortened over 3,000 characters, whole on the PC) |
| B2 | A task that needs a permission | The request arrives with a code: `approve CODE` / `deny CODE` work; no answer within 10 minutes = denied |

## C. The switches, one at a time (each OFF until the owner keeps it on)

| # | Switch | Try | Expected |
|---|---|---|---|
| C1 | `stream_drafts` | A long question; press **Stop** while it streams | Text appears within about a second as a draft ("Thinking…" first), updated at most once a second; Stop ends the turn like the PC's Stop and sends what was written with a "stopped" line; no duplicate draft stays behind |
| C2 | `approval_buttons` (with B on) | Tasks needing a low, a medium and a high-risk approval | Low: Approve / Deny / Open on the PC, one tap approves. Medium: the first tap shows the command, only **Confirm** approves. High: no Approve (PC only). After the decision the message keeps one greyed button with the outcome; typed codes still work |
| C3 | `topics` | Write, then `/new`, `/continue N`; create a topic yourself | Topic mode and its sidebar are turned on for the bot; each CarlEgid chat has its own topic; a topic you create becomes a new chat with its name; `/continue N` answers with the topic's link; agent tasks get their own topic; a confidential chat never gets one |
| C4 | `rich_messages` | Ask for a table and a very long answer | Real tables and headings; a long answer shows a short summary and a collapsed detail that opens with a tap; no HTML, button or image comes from the model's text |
| C5 | `applice_widgets` | Make a quiz or a form AppliCE in a turn; `/applice` | It arrives as a small working widget in the chat; a too-big or other kind arrives as a picture (PNG / PDF) with "open CarlEgid to see it" |
| C6 | `voice_replies` | Send a voice note; `/voice`; `/voice on`; `/voice off` | The text answer always first, then a voice note in one neutral voice, AI-marked in the file and said in its caption; a long answer reads only the first part (the caption says so); `/voice on` speaks every answer, `/voice off` only when you speak |
| C7 | `command_menu` | Open the bot's menu (the "/" button); look under an answer | The commands in your app's language, only in your private chat; the follow-up suggestions as one-tap buttons (one use each; an old one says it is no longer available) |
| C8 | `reactions_feedback` | Put 👍 then 👎 on an answer, then remove it | The PC shows the same thumbs up / down; removing the reaction takes it back; other emoji change nothing; no message back. Also confirms whether Telegram delivers reactions in a private chat at all (the Bot API page is unclear: this is the live check) |
| C9 | `attentive_notices` (+ `quiet_hours: "22:00-07:00"`) with B on | A task from the phone, inside and outside the quiet hours | A silent start; nothing in the middle except approvals (always at once, with sound); ONE message at the end with result, time, changes and a **Continue** button. Inside the quiet hours: held, then one digest when they end |
| C10 | `continue_on_phone` | PC chat menu: "Continue on the phone" while a turn runs; reply from the phone; then "Back to the PC only" (or `/pc`) | The running turn streams to the phone at once; a reply there continues the same chat and the PC follows live; the end works from both sides; never offered for a temporary or confidential chat |

## D. What to report back

For each row: ok / not ok, and for "not ok" what the phone showed. A switch of part C stays on only if its row is ok;
the others go back to `false`.
