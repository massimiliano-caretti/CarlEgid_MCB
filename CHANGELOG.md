# CarlEgid changes

What each version brings, newest first. Settings > Updates shows the sections newer than the installed version
before the owner updates, and the push check (scripts/ci/check_release_notes.py) refuses a push to GitHub's main
without the section of its version. How to write one: docs/UPDATES.md, "Every push is an update".

A section is `## <version> - <date>`, then one line per change (`- ...`). A step the owner must do by hand after
updating (a package to install, a setting to write) is a line `- Action: ...`: the page shows it apart.

## G:001.0837 - 2027-01-01

- The companion window always shows CarlEgid's animated sphere, and there is one voice setting: your reading voice at its natural speed.
- Optional functions that were off by default and little used are gone. Their settings in an older `settings.local.yaml` are ignored.
- The repairs of Italian word forms have one switch of their own, `agent.italian_forms_fix`, off by default.
- Test files and examples rewritten, comments tidied; notes, word lists and recorded measurements that no part of the program used any more
  are gone: the download is smaller.
- Action: only if you had turned on `agent.gender_agreement_fix`, set `agent.italian_forms_fix: true` to keep the repairs of word forms.
- Action: none for the packages. `requirements/engine.txt` changes only in its comments.
- Action: a copy installed before this version cannot update itself this once, because the repository starts again with a new history. In its
  folder, with CarlEgid stopped: `git fetch origin main`, `git branch before-0837`, `git reset --keep origin/main`, then start CarlEgid.
  Your data and your settings stay as they are. Cloning again works too.

## G:001.0836 - 2027-01-01

- Repaired a fault of 0835: the new limit on a step's length was taken as the length of the answer, so CarlEgid enlarged the context (from 28,672 to 40,960 tokens with the 9B), loaded the model again and left part of it outside the graphics card. The context now stays as planned; the limit still stops a step that never ends.
- Skills, the test cases: a check that looks for a text or a figure now reads the answer and the files (it looked for a file with the check's own name and always failed), and a file in the working folder itself is found.
- Skills, the test cases: the file to look into, written in the page, is kept when the case is opened and saved again.
- The Godot skill's test case refuses a scene Godot cannot open.

## G:001.0835 - 2027-01-01

- Fewer pauses while CarlEgid answers: the check that tells a sandboxed program from you no longer stops everything for 0.2-0.8 seconds when other work is going on (it caused two pauses out of three).
- Changing model is quicker when the graphics card is nearly full: the small search model goes straight to the processor (2-3 seconds) instead of looking for room on the card for 10-25 seconds, and it is no longer loaded twice in a row.
- The list of models, the Projects page, the permissions page and the first message of a chat no longer stop the other requests for 0.2-0.3 seconds.
- A step that never ends is stopped: a model that writes the same block again and again inside a tool call, or writes far more than any real step needs, is cut and told why (setting `agent.step_output_ceiling`, 10,240 tokens; 0 = no limit).
- A command that waits forever doing nothing (a program that opened its window, a prompt nobody answers) is stopped after 90 seconds without output and without work, instead of 10 minutes (setting `agent.idle_command_s`; 0 = off). A command that works or prints is never touched.
- Godot games: a command that would open Godot's project manager or run without an end is refused with the right command, and an unreadable `project.godot` is reported at once. The Godot skill is shorter and builds the game in small files.

## G:001.0834 - 2026-12-31

**CarlEgid starts answering sooner when other programs keep the processor busy**

- Before answering, CarlEgid compares your request with its tools, memories and skills through a small model that
  often runs on the processor. Ollama gave it every core: with other programs at work each step waited for the slowest
  one, and a short request often took 2-3 seconds. Past 20 seconds CarlEgid went on without it, so without the right
  skill and with a poorer choice of tools.
- It now uses half of the processor's threads, eight at most. Measured on a busy computer with 20 threads: a short
  request takes about 0.15 seconds instead of 0.4-3, the first one, with the loading, 3 instead of 7-10, and sixteen
  paragraphs together 7 instead of more than 30. The results are exactly the same. On a calm computer it was not
  measured.
- It is on for everybody. To go back: `performance.embedding_threads: -1` in the settings; a number sets the threads.
- Two tests that failed only after another one in the same run are repaired; nothing changes in the program.

## G:001.0833 - 2026-12-30

**A model that slowed down because the graphics card was busy is fast again as soon as the card is free**

- When another program takes part of the graphics card, a large model may not fit whole and continues partly on the
  processor, much slower. Until now it stayed that way for as long as it was used, even after the other program had left.
  Now, at the start of the next request, it is loaded again whole, once, if there is room; nothing of the other programs
  is touched.
- Measured on an 8 GB card with a 9B model, on a computer that was busy: about 50 tokens a second after one load of 7
  seconds, where before it stayed at 0.4. On a calm computer the slow case is less extreme, and the gain smaller.
- A moment with the card busy no longer teaches CarlEgid a wrong size of the model, so the length of the context it
  chooses afterwards is right again, also after a restart.
- It is on for everybody. To go back: `ollama.context_shared_card: false` in the settings.
- The check that measures this frees the card also when it is stopped at its time limit, and keeps what it had measured.

## G:001.0832 - 2026-12-30

**Coding skills: the eleven that were missing (on trial, like the others)**

- New procedures for the jobs of a developer that had none: tests for code without any, tidying code up without changing
  what it does, a security check of your own code, designing a web service, using somebody else's, a whole application from
  nothing, a project left half done, automatic checks on every push, a release that others can install, putting an app
  online, getting out of a git accident. With the seven already there they are 18.
- Each one has its steps, a list of what must be true before saying "done", and a test case with invented data whose
  checks refuse the untouched files and accept a right solution.
- Like the first thirty they are not used in the chats yet: they wait for a comparison with and without them. Published
  studies found that such texts help little in programming and sometimes harm, so each one must earn its place.
- Moving code to a new version now also asks for the errors and exit codes of the old program to be found again.

**The right skill is recognised more often**

- A small classifier, ready in the program, now tells which procedure a request asks for. On 72 new coding requests it
  loads the right one 53 times, where the comparison with examples did 31 times, and never a wrong one; 2 of 60 everyday
  requests load one that was not needed. In doubt it loads nothing.
- The choice takes less time than before (about 3.1 ms instead of 3.7) and computes nothing in the background.
- A skill of yours that clearly matches still goes first, and another embedding model works as before.
- The comparison can now be run for the programming skills alone.

## G:001.0831 - 2026-12-30

**Skills: found when they are needed, by the chat and by the agents it delegates to**

- A skill can now carry example requests (`carlegid-examples` in its SKILL.md). A request is compared with them, so a
  skill is found by what people really write, in more than one language, and not only by its description.
- Everyday requests are used as counter-examples: "wake me at seven" no longer looks like "give me my morning briefing".
  On 270 test requests that are not examples the right skill was loaded 221 times, a wrong one once; 6 of 240 everyday
  requests loaded one that was not needed.
- When a request clearly asks for a skill's job, an automatic quick answer becomes a normal one, so the procedure is
  really followed. An effort you chose stays as you chose it.
- The agents that do a part of the work receive the skill too, one per task and within a limit of space. Before, only the
  main chat did.
- The trace of a turn says which skill was loaded.

**Thirty new built-in skills, not active yet**

- Each one is a procedure from the start to the final check: 3D scenes, Godot games, small web apps, data from documents,
  tables to clean, long documents, minutes, forms, official letters, job applications, videos, audiobooks, subtitles,
  tidy folders, mail, daily briefing, automations, privacy, web pages, code that is slow, bugs that come and go, upgrades,
  MCP servers and more. Each has a test case with invented data.
- They stay out of the chats until a measured comparison, with and without them, shows that they help. To try them
  before that: `agent.builtin_skills: all` in `config/settings.local.yaml`.

**Repairs**

- A request for a 3D scene, an animation or a Godot game no longer receives the instructions for editing videos.
- The light of a 3D scene can be described in plain words ("warm", "soft", "a cloudy afternoon"): before, such a word
  could make the scene fail.

## G:001.0830 - 2026-12-29

**A model stays whole on a graphics card that other programs use too (off until it is measured on a real card)**

- When another program holds part of the graphics card, a model is loaded partly on the processor and writes many times
  slower. Until now CarlEgid took what it measured in that moment for a property of the model: it kept a wrong size on
  disk, planned too small or too large a window afterwards, and left the model split even when the card was free again.
- With the new setting `ollama.context_shared_card`, a measure taken on a crowded card counts only for a crowded card;
  a model that has to be loaded again during an answer gets the window it needs instead of an older, larger one; and at
  the start of a message a split model is loaded again whole as soon as there is room. No other program's model is
  removed for it.
- The setting is off: a check of about six minutes on the real card decides whether it is worth turning on
  (`scripts/trials/run_all.py --only shared-card`).

## G:001.0829 - 2026-12-28

**A model can be moved to CarlEgid's own llama-server without surprises**

- When other programs take part of the graphics card, llama-server keeps more of the model on it than Ollama does.
  Measured with a 9B model and 6.4 GB free: about 20 tokens per second instead of about 1. With the card free the two
  are equally fast. The choice is yours, model by model, in Settings > Models (llama.cpp).
- Fixed: after a message with a picture (always read by Ollama), the next message without one could wait for ever when
  the model is served by llama-server. Now each of the two gives the graphics card back to the other.
- Fixed: a model already on llama-server was given a much smaller window from the second message on, so long chats were
  summarised too early.
- If another program's model on Ollama holds the graphics card and the chosen model would run partly on the processor,
  Ollama answers, because it can make room; loading the model you choose from the list follows the same rule.
- The measure that compares the engines asks different questions at each round. Before, llama-server could copy its own
  earlier answer and look much faster than it is: the proposals born from those measures are withdrawn, what you
  already decided stays.

## G:001.0828 - 2026-12-28

**The project folder is tidy: one folder per system, no loose files**

- What only one system needs is now in the folder of its name: `WINDOWS`, `LINUX` and `MAC_OS`. Each has a short guide
  that says what every file does. To install CarlEgid, open the folder of your system: `WINDOWS/Install CarlEgid.cmd`,
  `LINUX/install.sh` or `MAC_OS/Install CarlEgid.command`.
- The legal notices are in `docs/legal`, the security notes in `docs/SECURITY.md`, the list of optional components in
  `docs/OPTIONAL_COMPONENTS.md` (it was `TO_DO_INSTAL`) and the plans in `docs/plans`.
- The main folder keeps only the files that GitHub or the updates look for there: the presentation, the license, this
  list of changes and the project's rules.
- Icons, start-up entries and the `carlegid` command made before keep working: the old places pass the call on to the
  new ones. After going back to an earlier version the `carlegid` command finds its launchers too.
- Nothing changes in how CarlEgid works, and your data and settings stay where they are.

## G:001.0827 - 2026-12-28

- "Model ready" is said only when the chosen model is really in memory. If another program that uses Ollama takes its
  place right after the load, CarlEgid waits for that program and loads the model once more; if it is thrown out again,
  it says nothing is ready, and the next message loads it.
- The model you choose is ready sooner: the message no longer waits for the small model that searches memories, which
  loads by itself afterwards (about 10 seconds less on a busy computer).

## G:001.0826 - 2026-12-28

- The model you choose from the list is loaded at once, not when you send the next message: the Model button shows it
  while it loads, and a note says when it is ready. If an answer is being written, the change waits for it to end; if
  you change your mind, the last choice counts.
- At start-up CarlEgid loads the model of your newest chat, instead of always the one in the settings, and the small
  model that searches memories and documents with it.
- That small model no longer takes the graphics card just before a large chat model that needs all of it: it was
  thrown out and loaded again at every such message.
- A code file says "no errors" only when something really checked it. Types CarlEgid cannot check (a Godot script
  without Godot, Visual Basic...) now say so, and languages checked for syntax only say that too: before, the model
  was told there were no errors, and built on it.
- Godot games: every script is checked by Godot itself as soon as it is written (half a second, never run), and scenes
  and resources are checked for what Godot would refuse: a wrong header, a missing resource, a wrong parent.

## G:001.0825 - 2026-12-28

- Coding, long sessions: the first request and the rules you set ("use SQLite", "never change this function") are kept
  when the session gets long. Before, a few short messages such as "ok" and "continue" could push them out. With very
  many rules the oldest can still drop out.
- Projects with several agents: every agent's work is kept. A change to a file that an earlier agent had created could be
  lost when the final change was put together, and work done on an older version of a file could overwrite a newer one.
- Projects with several agents: the final change is checked for parts that do not fit together (Python): a call to a
  function that another agent renamed, or an import of a file that moved, is listed with its line, also when no test
  runs it.
- Projects with several agents: "verified" is said only of exactly what was checked. It is taken away when only part of
  the change is applied, when a file it uses has changed since, when a bug that was reproduced still shows, or when the
  review was about an earlier version.
- Projects with several agents: each task answers its "done when" points one by one; one that is not met is not "done".
  A task that runs again is told what already failed.
- Projects with several agents: if you edit one of the same files while a change is waiting, your edits are kept and merged
  when they are on other lines; on the same lines nothing is written and you are told.
- A change of several files is written whole or not at all: after an error or a sudden stop the files go back as they were.

## G:001.0824 - 2026-12-28

- `/goal stop` and stopping a loop now hold: work stopped, paused or edited while an answer was being prepared no
  longer starts again by itself.
- When CarlEgid says a goal is finished but its own tests fail, it is sent back once to finish the work.
- After a restart, a scheduled task that was cut halfway no longer repeats what it had already done: a mail already
  sent is not sent a second time.
- `carlegid update` is now as careful as the button in Settings: it waits for the chats to end, and goes back to the
  version before when the new one does not start.
- Settings > Updates can take CarlEgid back to the version before the last update, with a backup of your data first.
  The button is not shown when the update also converted your data.
- The results inbox says when a finished job is only partial, and why, or that it was verified.
- The live monitor says when an answer is waiting for the model because another chat is using it, and for how long.
- A citation of a text, slide or sheet document opens the cited passage, marked, instead of the start of the file.
- The guides were corrected: the repository is public, releases are signed, and the comparison with OpenHands is told
  as it was measured (no difference shown so far).
- A file of a chat that no longer exists is shown as a note, instead of a broken picture.
- With the Linux technician on, a repair made before the computer was restarted, and never checked, is named once in a
  notice that opens its chat.
- Pictures added in a whiteboard, a design, a timeline, slides, a document or a CodiCEBook are shown again when the
  AppliCE is opened at its own address. A page published before this version shows them after its next save.
- "Save a copy" of an AppliCE takes along its pictures and audio: deleting the original no longer empties the copy.
- CodiCEBook: a cell says when a file it read has changed, or is gone, since it ran; a large HTML or SVG result is kept
  in the notebook's folder instead of being lost; the .ipynb and .html files you export carry their large figures inside.
- A document with scanned pages that could not be read is now reported as partially read, with how many pages are
  left. Before, it was reported as complete. Documents already read keep the old report until they are read again.
- A training continues only on the data it started with: if the files changed, CarlEgid says which and stops.
- When a video extension stops halfway, you get the pieces already made and the step to continue from.
- A request about a game engine (Godot, Unity, Unreal...) now gets the tools to find, write and run the project, instead
  of the AI video generator.
- After a permission nobody answered, the next ones of the same chat wait 2 minutes instead of 10, until you answer or
  write. Without an answer nothing is done, as before.
- Notices no longer cover the buttons of an open dialog in a low window.
- With the Godot bridge on (off by default), CarlEgid can play a sandboxed copy of your Godot game from the chat and say
  which checks passed.
- Asking where a file, a folder or a plugin is now gives CarlEgid the search by name, in every language.
- A request for an animation "for Blender" is recognised also when the two words are far apart.
- On a slow computer the first message sent right after a start could end in "an internal error": fixed.

## G:001.0823 - 2026-12-28

- Coding: CarlEgid no longer stops a turn that is still moving on only because it says the same sentence again ("now let
  me run the tests again") between one correction and the next.
- Coding: when a settings or data file is converted to another format and an entry or a section gets lost, CarlEgid now
  notices before it says it is done.
- Coding: a build, test or lint command that failed now stays open until it passes, also when other commands succeed after
  it; and tests that pass afterwards close a failed test command that before was still reported.
- Coding: the first request after a start no longer waits up to 20 seconds for the list of the tools to be prepared.
- Coding: a script that deletes its own temporary file is no longer refused when it had opened it twice.
- Coding: small models are asked to change files in place and to write whole only new or very short files.
- The coding comparisons read the model's own final report, so that a false "done" is always counted.

## G:001.0822 - 2026-12-28

- Fast engine (llama.cpp): a model that started partly on the processor, because the graphics card was briefly busy at
  that moment, now moves whole to the graphics card as soon as there is room. Before, it stayed slower until its next
  start. The chat is kept, and nothing moves while an answer is being written or when you chose the split yourself.
  Checked with automatic tests; the check with a real model on the graphics card is still to be done. It follows the
  existing setting `performance.chat_gpu_priority`.

## G:001.0821 - 2026-12-27

- When a chat goes through a local link set in the settings, the model written in the bar is now the model that answers.
  Before, a model that only CarlEgid can run was shown while another, smaller one answered, or the message was refused.
  The menu now lists only the models the other program can use, and one it lacks is replaced by the same model under the
  name it has there.
- A picture above an answer that comes through a local link no longer fills the page for a moment before taking its size.
- With Ollama off, the models that do not need it stay in the list and can be used; Ollama's come back by themselves
  when it answers again.

## G:001.0820 - 2026-12-27

- The first page after a start no longer waits for the voice programs to load: on a busy computer it could take from
  12 to 70 seconds. The Kokoro voices also no longer disappear until the next start when the computer was too busy to
  answer; the same goes for the sentence check of the answers on documents and for the reading of difficult PDFs.
- With Ollama off, every page now says so clearly. Settings > llama.cpp and the configurations for other programs keep
  working; the model arena shows "Ollama does not answer" instead of an internal error.
- On a low window, an open More section no longer hides the chat list: the chats keep their room and More scrolls.
- The top bar no longer shows a sliver of cut text beside the Modes button.
- A local link set in the settings that is down is now reported in your language.
- Finding the rule behind the examples of a request no longer gives up early when the computer is busy.
- Quieter logs: a browser that closes its connection is no longer logged as an error, and the measuring scripts no
  longer leave an "invalid request" line at every check.

## G:001.0819 - 2026-12-27

- Privacy: no version can be published any more without a check of everything it sends, commit by commit: private
  folders, chats, names, addresses, passwords and generated files stop the publication (docs/UPDATES.md, "The privacy
  check"). Nothing changes in the use of CarlEgid.

## G:001.0818 - 2026-12-27

- Interface: a chat of a local link set in the settings can also receive words said aloud; what is being typed in the
  message box stays as it is.

## G:001.0817 - 2026-12-27

- Security: the engine's log no longer keeps the sign-in that the address of a picture or of a link carries; it writes
  `***` in its place.
- Action: with accounts in use, sign out and in again once after this update: a sign-in written in the log before
  then stops working.

## G:001.0816 - 2026-12-27

- Privacy: while a chat of a local link set in the settings is open, no request of the page tells CarlEgid's engine
  which chat it is; what only CarlEgid's own chats can do says so at once.

## G:001.0815 - 2026-12-27

- Interface: on a phone or in a narrow window the message box stays in view in a long chat (it went below the screen).
- Security: a page or a file read through a local link set in the settings keeps its own protections (what it may run,
  whether it opens or downloads), and the sign-in written in an address never travels further than CarlEgid.

## G:001.0814 - 2026-12-27

- Security: with accounts in use, what belongs to the owner's account through a local link set in the settings is
  given only after signing in, on this computer too.

## G:001.0813 - 2026-12-27

- Small fixes to the interface.

## G:001.0812 - 2026-12-27

- Docs: shorter project rules (CLAUDE.md). Nothing changes in how CarlEgid works.

## G:001.0811 - 2026-12-27

- Coding: a file that CarlEgid deletes, moves to the trash or removes with undo while tests or a server run in the
  background stays removed. The protection against unwanted deletions took it for a file the command had deleted and
  put it back when the run ended. What the command itself deletes without your consent is still put back.
- Tests: three speed tests of pure calculation read the processor time, so a busy computer no longer makes them fail.

## G:001.0810 - 2026-12-26

- Coding: on a new installation a model of 9B now works in the open loop from its first task. Until something was
  measured for it, a bug fix went through a fixed procedure that took about 83 seconds and solved none of 11 recorded
  tasks. That procedure stays for models up to 5B and for those measured weak at calling tools or editing.
- Coding: CarlEgid finds the place to change more often. It follows the calls from the function you name to the code
  that makes the value you speak of, and files that everything uses no longer come first. On 300 real changes of five
  open source projects the right file is first 99 times (84 before) and the exact place is in it 131 times (103 before).
- Coding: when a request only asks for tests and the time ends with some of the new ones still red, those are removed
  and named with their reason, so the suite you receive passes.
- Coding: when an edit replaces a whole function the model remembered with small differences, it is applied to that
  function instead of being refused.
- Coding: help texts of argparse that would make `--help` crash (`%prog`, a lone `%`) are reported right after the edit.
- Coding: a command runs exactly as it was written. On a recent Linux (systemd 254 or later) `${NAME}` and `$$` were
  replaced before the shell read them: a loop could lose its file names and a file written from the shell its
  `${...}`. This concerned every command run in the sandbox.
- Coding: the text of a file written from the shell is left as it is: a path with a space inside it no longer gets
  quotes around it.
- Coding: a module of the project that was moved, deleted or not written yet is no longer taken for a library to
  install. CarlEgid names the file and the imports to update, and no longer refuses the edits that create it.
- Coding: tests that import compiled TypeScript run after the build, so they judge the code as it is now.
- Coding: a test whose new expected value is written in your request is no longer reported as weakened.
- Coding: a new project without tests is no longer stopped after 12 files with "run the tests first".
- Coding: a patch keeps, adds or removes the last newline of a file as it says; a byte order mark is never doubled.
- Tools: `scripts/bench/perfect_model.py` runs the development tasks with a model that makes no mistake, in eight ways
  of working: what fails there is a defect of CarlEgid. It found all of the above.
- Interface: Settings > Health shows a row about data of an earlier version only when there is some. Settings nothing
  used any more are gone, and an older local settings file still loads.
- Coding: a file can be edited while tests or a server run in the background. The safety copy kept during such a run
  made the file look shared with another name, and edits, the arena and undo could refuse it.

## G:001.0809 - 2026-12-26

- Coding: a run in which no test ran is never shown as passed. In Rust, C and JavaScript, asking for a test that does not
  exist could answer "all passed" with 0 tests; now the answer says that nothing was verified and lists the real names.
- The name of a failing test can be used to run that test again in Python, JavaScript, Go and Rust.
- Code that does not start (a syntax error, a wrong import, a build error) is reported with its own file and line, not
  with the test file. One broken file no longer hides the results of the others (Python and Rust).
- Go: tests with the same name in two packages are kept apart.
- Tests are found in subfolders, in `tests.py`, and under the other file names Node accepts. With several projects in one
  folder, they are listed. For Django the right command is given. TypeScript tests run only on a Node that reads them.
- Tests the model runs in the terminal with `npm test`, `node --test` and `go test` count as evidence, with their numbers
  and the names of the failures.
- Edits: a change written with another indentation step is converted at every depth, and a failed edit shows the first
  words that differ. When several blocks are not closed, each one is named.
- Health: a new row says when Linux has no file watches left, which program uses them and the command that raises the limit.

## G:001.0808 - 2026-12-26

- Coding, command-line programs: a help text that makes `--help` fail (a bare `%`, or the old `%default` left after moving to
  `argparse`) is now named as soon as it is written. Tests rarely notice this mistake.
- Slow model: when other programs keep the processor busy, the note about a slow model now names them. Nothing is stopped.
- Coding, new option, off until it is measured with a real model (`agent.coding_embed_wait_cap`): a coding turn waits at most
  1.5 seconds for the search model before its first step. In recorded trials that wait was 9.7 seconds on average.
- Coding, new option, off until it is measured (`agent.cut_write_resume`): when a long new file is cut off at the model's
  output limit, the part already written is kept and the model goes on from there. A file left unfinished is never saved, and
  the answer says so.
- Coding, new option, off until it is measured (`agent.near_variant_checks`): at the end of the turn the changed Python
  functions run on inputs close to the examples of your request and of your tests (other accented letters, one more item,
  other month ends), and the model is told once when only the example itself was fixed.
- Coding, the option that checks that a refactor keeps the results (`agent.kept_behaviour_check`, still off): it now compares
  classes too, with the whole project as it was before the turn.
- For developers: the coding trials can compare settings with repeated runs, and a plan measures which tasks can be solved at
  all with a wider time limit (not run yet).

## G:001.0807 - 2026-12-26

- Coding, trial scripts: when the model uses a harmless standard module (`re`, `math`, `random`...) before importing it, or
  without importing it, CarlEgid adds the import at the top and says so in the result, instead of losing a step on the
  error. Modules that reach files, processes or the network are never added, and your project's files are not changed.
- For developers: one test no longer fails in the first minutes after midnight, and one no longer depends on how many file
  watches the editor has left free.

## G:001.0806 - 2026-12-25

- Coding, refused edits: when an edit leaves a bracket open, the message now names the line where that bracket opens, not
  only the end of the file where the error shows up. It is said only when closing that bracket really makes the file
  correct; in every other case the message is the one of before. What is accepted or refused does not change.
- For developers: two tests that waited a fixed 50 and 80 ms now wait for the event itself, so they no longer fail on a
  busy computer.

## G:001.0805 - 2026-12-25

- Coding: when an attempt makes the code worse, CarlEgid goes back to the best state of the turn, now compared only under
  the same tests. New tests and working code are no longer thrown away by mistake.
- Coding, projects with several languages: every changed file is checked by the tests of its own language; the green tests
  of one language no longer cover a change in another.
- Coding: files changed or deleted by a command (a script, `sed`, a generator) now count as edits. They are verified, and
  a test removed or weakened that way is noticed.
- Coding, failing tests: a test that fails only when run with the others is no longer excused as "flaky", and a new error
  is no longer hidden behind one that was already there.
- Coding: repeating "done" while a test is still red no longer ends the work: one more round asks for the fix or the reason.
- Coding: tests you asked for are no longer called "outside the request", and are not taken out again.
- Coding, reading your request: "Remove app.py's global state" is no longer read as "delete app.py"; "Why is the total 0?
  Fix it" may change the code; "we need pagination" and "mean() should ignore None" are requests, not questions.
- Coding, small models: a failed build, test or lint command (go, tsc, gcc, jest, eslint, make and others) after the last
  edit now stops the "done". Only the outcome of the last such command is looked at.
- Coding with a time limit (API, automations, delegated work): tests, commands and extra attempts stop in time, and the
  answer says what was changed, what is verified and what is not. Without a time limit nothing changes.
- Coding, edits: an edit whose only fault is the spaces at the start or end of the lines is applied when it can be only one
  place of the file, and the result says so. With two possible places it is refused, as before.
- For developers: a trial plan that compares a faster engine mode and a larger model for coding
  (`eval/plans/ca0-mtp35b.yaml`). It starts only by hand and changes no setting.

## G:001.0804 - 2026-12-25

- 3D scenes: if the "AI-generated" mark could not be written into a .blend, the whole scene used to fail. Now only that
  .blend is left out, with a note, and you still get the video. A .blend without the mark is never delivered.
- Notifications on a phone that is offline are no longer lost: they now wait up to a day, whichever sender is installed.
- "When a new email arrives" and "when a feed has something new": with more than 15 new items at one check the others
  were skipped without a word. They now follow at the next checks, and the text says how many are waiting.
- Security: the sender and subject of a new email now reach the model marked as outside content, not as instructions,
  as feeds already did. A plain reminder shows you the text without those marks.
- Coding, safe mode for small models: a sampled fix is applied only when a test that failed before passes on it, and
  only such a fix is called "validated" (`agent.agentless_require_proof` is now on; before, an unproven change could be
  written in the project and presented as checked). Small projects are shown whole, so a right fix is no longer refused
  because its file had not been shown.
- Coding: a request written on several short lines is read as whole sentences; values and formats at the start of a new
  line are no longer lost from the list of requirements.
- Coding: a bug is said to be reproduced only when the code under test is what fails, not the test itself; folders and
  modules that exist are no longer reported as "not found in the project"; the same order is not repeated in two notes.
- Coding: words like "report" or "summary" in a request about code no longer bring the procedure for writing a document.
- New, off: `agent.localized_code` ("auto") shows the code of the most likely places of a bug at once, without a model
  call.
- Coding, tests: when a JavaScript test fails, the model now sees the expected and the actual value and the line, and
  what a failing Python test printed. Before, 34 of 41 failing JavaScript runs in our trials showed no value at all.
- Coding, edits: a new file with one wrong bracket is no longer thrown away: the text is kept and a small correction
  writes it, never while it is still broken. Edits whose indentation is off by the same amount are applied. An edit
  that touches a line with a hidden password no longer fails, and never writes the hiding text over the password.
- Coding, advice: a failing test after an edit is no longer called "a failing tool"; a test the model wrote is no longer
  always blamed before the code; "Requirement not met" is no longer said of changes that respect the request; a debug
  print is no longer announced as the fix.
- Coding: "do not modify anything under src/" now protects the whole folder, and files named after "except" or "outside"
  stay editable.
- Tasks with a time budget (API, delegated work): one endless script can no longer take the whole time.
- New, off: `agent.probe_cap_new_target` lets a debugging script past the limit run when it checks a function no script
  has checked yet.

## G:001.0803 - 2026-12-24

- Unused code of an earlier version has been removed, about 1,200 lines less. CarlEgid works exactly as it already
  did by default; chats, memory and media stay where they are, and an older local settings file keeps loading.
- The engine no longer reads its settings files a second time at start-up (about 30 ms less import time).
- The AI mark of Blender files now follows the owner's switch: with `media.ai_mark` off, only the owner's own .blend
  is saved without the mark; another user's is always marked. The default stays on.
- A .blend left in a job folder by an earlier run is removed before a new one, so an old, possibly unmarked copy is
  never delivered. The manual explains how to read the mark back in Blender.

## G:001.0802 - 2026-12-24

- New, off by default: a live tuner for instruments and voice (setting `music.live_tuner`, then More > Media > Live
  tuner). It shows the nearest note, how many cents it is off and a needle. The microphone starts only when you press
  Start and is released on Stop, when the window closes or when the tab is hidden; nothing is recorded or sent.
- New, off by default: `presence.home_state_note` tells the model what the last Home Assistant read showed (lights on,
  doors and windows open, locks unlocked, heating, alarm, media playing) and how long ago. It never contacts Home
  Assistant by itself, says nothing after 30 minutes, and is used only for the owner and only with a model that runs
  on this computer or the home network.

## G:001.0801 - 2026-12-24

- A study of why coding answers failed in the five development nights of 23-24 December (in
  docs/research/2026-12-24-coding-failure-analysis.md): reading the prompt takes only about 7% of the time; most of
  the time goes into writing, and the most common loss is one very long answer (for example a whole file) cut at the
  output limit.
- Three general fixes for that wasted writing, each off by default and each with its own trial plan, to be switched on
  only if a measured run shows a gain:
  - `agent.agentless_require_proof`: the safe coding mode applies a fix only when a test that failed before now passes;
  - `agent.think_budget_carry`: when the thinking limit stops a step, its reasoning is carried to the next step
    instead of being lost;
  - `agent.cut_call_note`: when the model is cut off in the middle of a long file, it is told to write it in parts.
- Background commands now take only the part of CarlEgid they use (the chat terminals), so a module no longer takes
  the whole service container; nothing changes for you.

## G:001.0800 - 2026-12-24

- The VS Code chat panel now shows coding answers as a work log, like the web chat: each tool step says what it does
  ("Run the tests in tests/test_calc.py") with a coloured dot for running, done or failed, a test or exit-code badge,
  how many lines it printed, how long it took (ticking while it runs) and, when it failed, the line with the error.
- In the panel, three or more reading or searching steps in a row fold into one row ("Read 4 files · 2 searches"),
  and answers with two or more steps get an Expand all / Collapse all button.
- A step's details (the IN / OUT box) are built only when you open it, so long coding chats open faster in VS Code
  (measured on a stored chat of 300 steps: 14% fewer page elements, no layout reads while drawing).
- The panel's activity line shows how many tokens went into thinking and, while CarlEgid thinks, one playful word per
  answer; the new VS Code setting `carlegid.playfulWords` turns the word off.
- The text of the steps is now one file shared by the web chat and the VS Code panel; a test fails if the two copies
  drift apart.

## G:001.0799 - 2026-12-24

- New, off by default (`agent.background_commands` in Settings): the coding agent's long shell commands can keep
  running in the background instead of being refused or stopped. A dev server or a watcher (`npm run dev`,
  `uvicorn`, `vite`, `tail -f`...) starts with one call and the answer shows its first output, such as the local
  address; a command still running at its time limit is moved to the background instead of being killed, in the same
  sandbox and with the same limits.
- Each background command has a name, a process number and a log in the chat's `logs/` folder; the agent reads or
  stops it with the chat terminal tool, and the chat is told when it ends. They stop when the chat is deleted, its
  project is closed or changed, CarlEgid stops, or after 120 minutes; at most 3 run per user. All limits are in
  `config/settings.yaml`. No new tool and no new tool argument: the prompt does not grow.
- In the chat, such a step shows a blue pulsing dot with "running in background · 2 min 10 s", then turns green or red
  when the command ends.
- A vLLM that CarlEgid starts no longer fails when the graphics card has a little less free memory than its context
  length needs (for example because another program holds some of it): it starts once more with the context length
  vLLM itself says fits, never below 2048 tokens. Any other start error is reported as before.

## G:001.0798 - 2026-12-24
- The steps of a coding answer read like a work log. Each step is one row with a coloured dot (amber and pulsing
  while it runs, green when done, red when it failed or its tests failed) and a short phrase saying what it does
  ("Run the tests in tests/unit/a", "Read main.py, lines 40-80", 'Search for "parse_date"'). On the right it shows
  the lines of output and how long it took, which ticks while the step runs. Test runs get a badge ("28 tests passed",
  "Tests failed"), and a failed step shows its error line without being opened.
- A step's detail is built only when you open it, and older turns are drawn when they scroll into view: long coding
  chats open faster and use up to half as many page elements. A small edit still opens by itself; a long command folds
  after three lines with "Show all N lines".
- Three or more reading steps in a row (reading files, searching, listing folders) fold into one row such as "Read 4
  files · 2 searches"; its dot turns red if one of them failed.
- Under an answer with two or more steps, a new button opens every step at once and closes them again.
- The live activity line shows how many of the tokens written so far were thinking ("↓ 2.1k tokens · 1.4k
  thinking"). While CarlEgid thinks it may show a playful word for the turn ("Pondering…", "Connecting the dots…");
  the plain phase stays in its tooltip. Appearance > "Playful words while thinking" switches the words off.

## G:001.0797 - 2026-12-24
- A setting in `config/settings.local.yaml` that the running version does not know (written for a newer version, or
  a typo) no longer stops CarlEgid at start-up: it is ignored, the log says so once, and Settings > Doctor lists it
  in its Settings row. This makes going back one version safe. An unknown setting in `config/settings.yaml` itself
  still stops the start-up and is named, as before.

## G:001.0796 - 2026-12-24
- Internal changes; nothing changes in how CarlEgid works.

## G:001.0795 - 2026-12-23
- Quiet benchmark mode can switch itself on while another program holds a lock file, for example the lock a GPU
  trial takes. List the lock files in the new setting `engines.quiet_lock_files` (empty by default, so nothing
  changes). While a listed file is locked, CarlEgid starts no background work of its own; your chats and their
  answers are never held back.

## G:001.0794 - 2026-12-23
- Benchmarks and model turns no longer wait for another program's quick looks at the local model server. A request
  answered within a second is a finished look, not a conversation in progress; a reply still streaming in counts as
  before. A program that checked the model server every 15 seconds could keep a coding trial waiting for almost an
  hour.

## G:001.0793 - 2026-12-23

- The coding comparison with OpenHands is no longer interrupted by the live CarlEgid while it is in its quiet mode
  for the trials. In that mode CarlEgid does no background work with the models and only takes quick looks at
  Ollama. Those looks could take several seconds while Ollama was loading the trial's model, so the comparison
  stopped tasks that it was measuring. Your own chats on CarlEgid still pause the trials, as before.

## G:001.0792 - 2026-12-23

- The engine switching trial now clears the graphics card of models that another program left in Ollama before each
  repetition and before starting each engine, as the trials already do when they start. That program's next
  request loads its model again. The trial's own models are never touched. Before, a model left in the card by a
  program that no longer used it kept Strata from starting, and the trial measured nothing.

## G:001.0791 - 2026-12-23

- The coding comparison with OpenHands no longer waits forever by day. Before each task it waits for a quiet minute
  with no other program using Ollama. It used to count the copy of CarlEgid it had started itself as "another
  program", and it also counted the quick looks that other applications take at Ollama: it could wait 35 minutes and
  measure nothing. Now its own copies never count, and a program counts only when its request is still there 2
  seconds later. The trials use the same rule.
- The engine switching trial no longer uses the fixed ports 8800-8802 for vLLM, Strata and colibrì. It picks the
  first free ports from 8810 when it starts, because another application's server may already use 8800-8802.

## G:001.0790 - 2026-12-23

- Trials that need a cool graphics card (the decoding speed trial and the training techniques trial) now wait for
  it to cool down before they start, and that wait no longer counts against their time limit. Before, the decoding
  trial could spend its whole 8 minutes waiting for the card to cool and measure nothing.
- The engine switching trial now waits before starting each engine, as it already did before each repetition: while
  the owner pauses the trials, chats with CarlEgid, or another program uses the graphics card or Ollama. An engine
  that does not start gets one more try after the engines are unloaded. Before, when another program's model filled
  the graphics memory, Strata could not start and the trial stopped there.
- A test that sometimes failed because git started its own maintenance in the background is now stable.

## G:001.0789 - 2026-12-23

A plainer look by default, and trials that wait for other programs.

- Folders that belong to another program are never read by CarlEgid's tools. A folder inside a project that holds
  its own `.git` or an `extension.json` is skipped by the code index, the searches, the coding tools, the checks
  and the tests. Such a folder is never added to the repository.
- The space-station window frame around the chat is now off by default. Settings > Appearance turns it on.
- The performance trials now also pause while another program is asking the local model server something, as
  they do for the owner's chat. Before, another application that kept the model server busy with a large model made
  one trial lose three turns.
- The engine switching trial was split into smaller parts, with no change in what it measures.

## G:001.0788 - 2026-12-23

Honest measurements: three performance trials that measured nothing on the night of 2026-12-23 are repaired, and
a trial that measured nothing can no longer look like a result.

- A trial whose reference arm could not work (for example, an engine that never started) now says "not measured"
  instead of giving a verdict, and a trial that compared nothing is never shown as passed. A later run picks it up
  again.
- Engine switching trial (llama.cpp, vLLM, Strata): every engine is started through CarlEgid's own controls and
  proven to answer before it is measured. A helper model of the trial itself had taken the graphics card and
  blocked every start; it now stays in memory instead.
- One name for each engine everywhere: "llama-server" and "llama.cpp" are recognised as the same engine in the
  engine health, the engine choice and the speed profiles.
- Fewer-summaries trial for long chats: its chats now really reach the point where a summary is needed, computed
  from CarlEgid's own context budget and checked without a model before the run.
- The trials prepare only what they use: the decoding speed trial no longer waits about 7 minutes for files it
  never reads, and the preparation time is shown apart from the trial time.
- The coding comparison with OpenHands can run by day: before every task, on every side, it waits until the chat
  and the model server have been quiet for a minute; a task disturbed by the owner's chat is run again once, and if
  disturbed again it counts as "not measured", never as failed. A stopped comparison can be resumed without
  redoing the tasks already measured.

## G:001.0787 - 2026-12-23

More of what people expect from the reference products, in four AppliCE kinds:

- Spreadsheet, as in Google Sheets:
  - Insert chart: column, horizontal bar, line, pie, area or scatter from the selected cells, a chart that moves,
    resizes and updates with its cells, and a real chart in the Excel file.
  - Conditional formatting: rules (greater, less, between, equal, text contains, top or bottom N), colour scales
    and data bars, drawn live and kept in the Excel and ODS files.
  - Freeze rows and columns from a menu or by dragging the bars at the corner, kept in the Excel and ODS files.
  - The tools load only when used; a sheet that is only read stays as light as before.
- Slides, as in Google Slides: transitions (fade, slide, zoom) and entrance animations (appear, fade in, fly in, one
  paragraph at a time), stepped by keys, click or swipe, still when you prefer reduced motion, and real transitions
  and animations in the PowerPoint file.
- Whiteboard, as in Excalidraw: align, distribute, group and ungroup (Ctrl+G, Ctrl+Shift+G), bring forward and send
  backward, each one undo step, with the arrows following.
- Dashboard: while editing, buttons under each chart change it to bar, line, area, pie or table.
- Concept map: download the whole map as a Markdown outline or as plain text.

## G:001.0786 - 2026-12-22

AppliCE, a full check of every kind in the browser (every button, menu, key, edit and download, opened with real
readers), with these results:

- Diagrams, concept maps, project maps, whiteboards and designs open with readable text (at least 13 px on screen)
  instead of a tiny whole drawing; "Zoom to fit" still shows everything. The design canvas keeps its height in a
  narrow panel.
- Lighter pages: every kind's code, labels, style and editor are shared files of the version, so a second AppliCE of
  a kind downloads only its own page and data (a code AppliCE 189 KB -> 14 KB, slides 104 KB -> 15 KB, notebook
  381 KB -> 19 KB). React pages carry only the icons they use (the settings panel example 836 KB -> 245 KB).
- Slides: text too long for its slide shrinks to fit, in the editor, the presentation, print and the PowerPoint file
  (measured with real font widths).
- Whiteboard: sticky-note text wraps and the note grows; rectangles and ellipses have their own label, as in
  Excalidraw (double-click or Enter), kept in the exports.
- Mermaid diagrams: "Edit source" opens the code beside the drawing, redrawn as you type, as in Mermaid Live; a
  mistake is explained in plain words and the last good drawing stays.
- Document: Google Docs keys (Ctrl+Alt+0..6, Ctrl+Shift+7/8/9, Alt+Shift+5), an empty checklist item without
  placeholder text, the caret kept when a line becomes a list, the title no longer under the buttons on a narrow
  window.
- Spreadsheet: while typing a formula, a click on a cell inserts its reference and a drag inserts a range, as in
  Google Sheets.
- Readability: every text of the examples and of the AppliCE controls reaches a 4.5:1 contrast (AI mark, chart
  sources, avatars, focus timer, tic-tac-toe, word counter, muted grey text).
- Concept maps on a phone no longer widen the page.

## G:001.0785 - 2026-12-22

- AppliCE: a React or Tailwind page that has no colours of its own now follows your theme, dark included (the
  "Settings panel" example stayed white in the dark theme). A page that sets its own colours for a light background
  still stays light, so nothing becomes unreadable.
- GPU helpers: every model outside the chat engine that can use the graphics card now follows the same rule as the
  voices and Parakeet: it takes the GPU only when it fits beside the chat model, gives the memory back when you chat,
  and otherwise works on the processor.
  - Granite-Docling (the reader of difficult PDFs) is capped at 2.5 GB on the GPU and stops after 2 idle minutes;
    a page that does not fit is read the usual way.
  - faster-whisper (speech recognition) accepts `auto` for its device (default stays the processor).
  - The reranker server, the formula reader and the biology helpers no longer take the card behind the chat's back.
  - A rare freeze, when a transcription inside the media studio met a waiting generation, is fixed.
  - New settings, all with safe defaults: `knowledge.granite_docling_gpu_budget_mb`,
    `knowledge.granite_docling_gpu_idle_s`, `speech.stt_gpu_idle_s`.
- Coding: version 2 of the test-writing helper (`agent.test_evidence`, still off) builds real inputs: objects of the
  project's own classes, dates and times on both sides of a limit, parsed texts, repeated calls on one object. Measured
  once on the 8 tasks it never saw: 37 of 91 hidden mistakes told apart (was 13). It stays off until a trial shows it
  helps.
- The test replays no longer leave cache folders inside the benchmark tasks.

## G:001.0784 - 2026-12-22

- Coding benchmark: a new frozen set of 8 test-writing tasks never seen while designing CarlEgid's helpers
  (`bench/heldout/code_unseen_tw8`: 5 Python, 3 JavaScript; dates, objects of other classes, state, error cases; one
  request in Italian and one broken over lines; 91 hidden mutants, each killed by a reference suite kept out of the
  agent's view). Its trial plan against OpenHands is `eval/plans/code-unseen-tw8.yaml` (not run yet, about 2 hours at
  most). These tasks are excluded from any training data.
- An honest result recorded: on this new set the test-writing helper of 0783 (`agent.test_evidence`, still off) tells
  apart only 13 of 91 hidden mutants, against all of them on the tasks it was designed on. It stays off; the next
  version will be improved without looking at this set, and measured on it once afterwards.

## G:001.0783 - 2026-12-22

- Coding, new and off until a GPU trial decides (`agent.test_evidence`): when you ask CarlEgid to write tests, before
  the first step it runs the code you want tested in the sandbox (network off, project read only) on inputs taken from
  the code itself (both sides of every limit, empty and unknown values) and shows the model the real results in the
  test's own syntax, so expected values come from running the code, not from guessing. It also tells the model which
  test runner the project uses, the exact import line, which assertions that runner has, and to write the tests in
  small batches run at once. Failures of JavaScript tests now show the expected and actual value and the line, as
  Python's already did. New tests that must pass on the current code are reported as "not yet green, fix the test",
  never as "do not weaken them". No model call; 0.1-0.3 s. In the night trial every arm (CarlEgid, OpenHands and the
  minimal loop) lost the three test-writing tasks on guessed values; offline, the results this note shows tell apart
  every hidden mutant of those tasks. Its trial plan is `eval/plans/ca0-testwrite.yaml` (not run yet).
- Coding fix: a request whose sentence is broken over two lines ("The tests" on one line, "must pass on the current
  code" on the next) is now read as one sentence, so CarlEgid no longer asks to write failing tests first when the
  tests must pass on the code as it is.
- Chat: a click on the round context ring now opens a "Context usage" panel instead of compacting at once. It shows
  the model, the tokens in use out of the window and the percentage, a grid of 100 squares coloured by part (system
  prompt, tool definitions, memories, documents, the turn's context, conversation, tool results, free space and the
  room kept for the answer) with a legend in tokens and percent, the archived part of the chat, and whether the total
  was measured by the model or estimated. The "Compact" button is now inside the panel. The ring itself and the chat
  bar look exactly as before; Esc or a click outside closes the panel.

## G:001.0782 - 2026-12-22

- Coding speed, new and off until a GPU trial decides (`agent.prompt_diet`): on a coding turn the prompt leaves out
  what the model already has: the general working method that the coding method replaces (the sandbox facts are
  kept), a note that repeats word for word a tool result just above it, the project's full path in the notes, the
  attempts a previous step back already listed, and pytest's own internal lines in a pre-read failure. Nothing already
  sent is ever changed, so the model's cached prompt stays valid. On the recorded night trial: 2.4% less prompt per
  step, about 0.36 seconds per task. Its trial plan is `eval/plans/ca0-promptdiet.yaml` (not run yet).
- Coding, new and off until a GPU trial decides (`agent.debug_stuck_handoff`): while CarlEgid is still investigating a
  bug (no file fixed yet), a step that runs a new probe no longer counts as a step without progress; the probe limit
  and the repetition checks decide when to stop, with at most 4 such steps per turn. This is the step where a
  reproduction that was right was abandoned in the night trial (task v2/03).

## G:001.0781 - 2026-12-22

- Coding speed, new and off until a GPU trial decides (`agent.stable_prefix`): with qwen3.5 on Ollama, a step that
  thinks after one that did not (or the other way round) made the model read again the whole conversation it already
  had in memory, because the history was drawn differently. A short closing note now keeps it drawn the same. On the
  recorded night trial this would save about 1.7 seconds of prompt reading per coding task. Its trial plan is
  `eval/plans/ca0-prefix.yaml` (not run yet).
- Chemistry: a raw Bruker TopSpin 1D NMR experiment (the `fid` file with its `acqus`) is now read by inspect_file and
  chem_analyze and turned into a spectrum: the digital filter delay removed, line broadening and size from the
  processing file when present, automatic phase, the ppm axis from high to low. Without the filter delay it gives a
  magnitude spectrum and says so; 2D experiments are refused with the reason.
- Physics: the blackbody calculation also covers Fermi-Dirac and Bose-Einstein statistics: the occupation of a level,
  the free-electron gas (Fermi energy, temperature, speed, chemical potential with temperature) and the Bose gas
  (condensation temperature and condensate fraction), each value checked by a second independent formula.
- Presence, new and off (`presence.camera_watch_note`): when on, the "here and now" note tells the model which camera
  watches are running, until when, and the last motion snapshot. Owner only; it reads what is already in memory and
  never contacts a camera.

## G:001.0780 - 2026-12-22

- Coding, new and off until a GPU trial decides (`agent.second_opinion`): when the local model is stuck on a coding
  turn (the same error after two fixes, edits going back and forth, verification failing twice) while a test is
  still red, CarlEgid asks a larger local model once for a diagnosis and a small edit, on the processor so the chat
  model stays on the graphics card. The call fits the time left or is not made at all; the edit is applied only when
  `agent.candidate_fixes` is on and it passes the tests in a separate copy, otherwise it is shown as a note. The
  larger model is never downloaded. A trial plan is ready (eval/plans/ca0-second.yaml); it runs only with the
  owner's go.
- An honest scoreboard for coding: 16 new programming tasks (12 Python, 4 JavaScript, two requests in Italian),
  frozen on 2026-12-22 before any agent ran on them, never used to tune CarlEgid nor to train it, and reported apart
  (bench/heldout/code_unseen16, plan eval/plans/code-unseen16.yaml, at most 3.7 hours, run only with the owner's go).
- Coding, new and off until a GPU trial decides (`agent.decode_diet`): on a small model CarlEgid asks for edits with
  only the lines that change (plus one line to place them) and no narration before each action, and leaves a short
  note after an edit that re-sent many unchanged lines. Nothing is refused or changed. In the night trial the model
  spent about 19 seconds per task rewriting unchanged lines (once 91 seconds for a 48-character change). Trial plan
  eval/plans/ca0-diet.yaml; it runs only with the owner's go.
- Fixed: the speech recogniser (Parakeet) could take most of the graphics card's memory after a voice command (6.2 GB
  of 8 measured) and push the chat model onto the processor, making every answer up to ten times slower. Now a
  helper (speech recognition, PDF reading) uses the graphics card only when there is room for the chat model too,
  otherwise it runs on the processor; on the graphics card it is capped (1.5 GB by default,
  `speech.parakeet_gpu_budget_mb`), frees its memory after each request, stops after two idle minutes
  (`speech.parakeet_gpu_idle_s`) and gives way as soon as the chat model needs the memory.
- The same rule now covers every other helper that can use the graphics card: saved voices (Chatterbox,
  WhisperSpeech, Qwen3-TTS), `speak_with_voice`, audio separation, the local reranker and speaker diarization. Each
  takes the graphics card only when the chat model still fits, is capped where it runs in its own process, never
  stops in the middle of a sentence or a job, and gives way to the chat model; a saved-voice worker stops after two
  idle minutes on the graphics card (`speech.voice_gpu_idle_s`).
- Fixed, Desktop mode: a message of several steps (open, click, then open something else) is now done in order.
  The steps CarlEgid can do alone run at once without the model; an app name that does not exist gets "Intendevi
  ...?" instead of a guess; "Firefox" finds "Firefox Web Browser"; for the remaining steps the model gets only the
  desktop tools (screenshot, click, typing, keys, open), never files, git or the working memory, with no
  complex-task planning. Before, a request of four steps could take six minutes and do only one of them. A failed
  step stops the list and the rest is reported as not done.
- Faster Desktop mode: when every step of a desktop request goes through, the answer is written from the steps
  without asking the model again; on a small model the steps are written without "thinking" (kept after a failed
  step); a desktop request skips the memory and document lookups and the final rewrite round. Estimated: about 3
  seconds plus the actions themselves at normal speed, instead of 17-22.
- Coding trials: a night can now compare several CarlEgid variants against one OpenHands run, and an arm already
  measured can be reused only when everything matches exactly (model, image, tasks, order, time limit, grader,
  CarlEgid's version and settings); a reused arm is always marked "not paired in time". New optional plan
  eval/plans/ca0-ablations.yaml (candidate fixes and the decode diet in one night after the rematch, 4.5 hours at
  most); it runs only with the owner's go.

## G:001.0779 - 2026-12-22

- Coding, new and off until a GPU trial decides (`agent.candidate_fixes`): when a bug is reproduced and there is time
  left, CarlEgid asks for two to four different fixes, each with its own hypothesis, tries each one in a separate
  copy of the project with the reproduction and the related tests, and applies only the one that passes everything
  with the smallest change. Your project is never touched until a fix is chosen; with too little time it behaves
  exactly as before. A trial plan is ready (eval/plans/ca0-nbest.yaml); it runs only with the owner's go.
- The method-ranker pilot (RSN-M2) is ready: 12 new problems in four families (batching, search, ordering, state
  changes), four ways of hinting a method compared on each, with an exact worst-case length printed by a dry run
  (`python scripts/eval/reasoning_pilot.py --dry-run`). It runs over several nights, resuming where it stopped, and
  only with the owner's go.
- Desktop mode on GNOME (Wayland): CarlEgid's own small GNOME Shell extension can draw the agent's pointer, marks and
  status bar above every window, letting clicks pass through. It only draws what CarlEgid sends on a private local
  connection of the same user; it never reads the screen, sends input or uses the network. Without it everything
  works as before (the marks stay inside CarlEgid's window).
- Action: to use the overlay above other windows on GNOME, run `python scripts/install/install_gnome_overlay.py`,
  make sure user extensions are on (the Extensions app), log out and in once, then turn on `desktop_agent.overlay`.

## G:001.0778 - 2026-12-22

- Coding, from a step-by-step study of the last night trial against OpenHands (docs/research/2026-12-22-beat-openhands-study.md):
  - an error the request names as the new behaviour ("raise RangeError when...") is now read as a feature to build,
    not as a bug to reproduce first;
  - a run that confirms the bug now counts as progress, so CarlEgid no longer steps back just after finding the cause;
  - the words after "prints" are no longer taken for an expected output unless they look like a value.
  - New, off until a GPU trial decides: `agent.kept_behaviour_check` probes a speed-up or refactor with inputs that
    have the fields the code reads, so a change of behaviour is found before claiming done.
  - A rematch plan against OpenHands is ready (eval/plans/ca0-rematch.yaml, at most 4.3 hours on the GPU); it only
    runs with the owner's go.
- The Linux technician (sysadmin.technician) can now apply its fixes itself after your confirmation: the audio
  output, unmuting, Wi-Fi and Bluetooth (unblock, switch on), restarting, resetting or unmasking a service, and the
  disk cleanups (the space freed is measured and shown first). The ones that need the administrator go through the
  system's own password dialog after CarlEgid's confirmation card; each fix keeps its undo when one exists, and the
  same check runs again afterwards. Fixes it cannot run stay as commands for you to copy.
- The live checks page (#/live-checks) has seven new short checks: Desktop mode (Guide and Simulation, stopping it,
  voice, the overlay), the Linux technician (the camera, a confirmed fix and its undo) and CodiCEBook (Python, Julia
  and R with charts).
- SWE-bench grading fixed: the working copy is imported without being installed, data files are no longer taken for
  test modules, and Django tests named by their docstring are found. The 20-task Django subset was checked with the
  official solutions: 19 of 20 pass (the last one is counted apart).
- Action: for the SWE-bench subset only, four small Python environments are needed (docs/BENCH_OPENHANDS.md, section 8).

## G:001.0777 - 2026-12-22

- CarlEgid now reopens the electronic schematics it makes in the real KiCad, installed as a Flatpak (the symbol
  libraries of the Flatpak are found too). KiCad runs inside Flatpak's own sandbox with the same rules CarlEgid's
  sandbox would apply; only reviewed programs started from a trusted place are allowed to leave CarlEgid's sandbox
  this way, never a program inside the working folder.
- OrcaSlicer, as an AppImage, now runs inside CarlEgid's sandbox too: it slices a 3D model without a printer profile
  and the G-code is delivered next to the model as `<model>.gcode` (a wrong default of the layer-change line was
  fixed).
- New optional tests reopen the files CarlEgid makes with the real programs when they are installed (KiCad, OrcaSlicer,
  fluidsynth, the FatturaPA schema, LilyPond, Audiveris): checked here, 7 example invoices are valid, the MIDI tempo
  is respected, Audiveris reads back 21 of 22 notes of an engraved score.
- A new night trial measures whether fewer conversation summaries keep the answers as good while saving time
  (PERF-1c, `perf-1c-next-cut`, about 55 minutes on the GPU; it only runs with the owner's go).

## G:001.0776 - 2026-12-22

- The sentence-by-sentence check of answers about your documents (knowledge.claim_nli, still off) now reads every
  source sentence that is as close to the claim as the closest one, up to three, instead of only the first one in
  document order. On the test set it finds 10 of 21 swapped names instead of 9, with no new false alarm (3 of 37,
  all from the earlier word check); the slowest answers take about 0.3 s more on the processor. Compared with the
  check switched off, it catches more on the held-out set (45 of 58 instead of 40) with no new false alarm.
- The Linux technician in the chat (sysadmin.technician, still off) now handles four more cases besides the webcam:
  no sound (muted, volume at zero, wrong output, card busy, driver or firmware), a full disk (what takes the space;
  your own files are shown with their size and never deleted), a service that fails to start (what its log says),
  and Wi-Fi or Bluetooth that do not work (radio blocked, adapter or driver missing, service off). Each case checks,
  explains the cause, proposes the fix with its undo, and checks again afterwards. Fixes it cannot run itself are
  shown as commands for you to copy. Nothing is loaded at start-up.

## G:001.0775 - 2026-12-22

- Molecules open in the 3D viewer: .xyz, .pdb, .mol, .sdf and .mol2 files are shown as balls and sticks, one colour
  per element, with sizes and the grid in ångström and the number of atoms. A molecule attached in the chat gets the
  usual "Open in 3D viewer" button. 20,000 atoms open in about a second. No new library.
- Processed 1D NMR spectra from Bruker TopSpin (the `1r` file with its `procs`) are read by file inspection and by
  the chemistry analysis: the ppm axis, the nucleus, the solvent and the pulse program. 2D spectra and raw FIDs are
  not read yet.
- Desktop mode: an overlay that shows what the agent is about to do (DESK-05), off by default
  (desktop_agent.overlay). A movable bar with the mode, the target, the next action, the last result, the speed and
  Stop; a pointer, arrows, boxes and notes over the screen. In Guide it shows you where to click and what to type. The
  ink is never in the pictures the model sees, it lets every click through, and every stop clears it first. On X11 it
  is drawn on the screen; on GNOME with Wayland only inside the CarlEgid window for now.
- A long chat's first search in its archive is faster, with exactly the same results (checked on 8,400 texts): about
  10% faster in Python, and with the optional native module code goes from 152 to 55 ms and Italian or English chat
  from 125 to 57 ms. Texts in other scripts keep the Python path.
- Action (optional): to use the faster native module, run `python scripts/install/build_native.py` once with
  CarlEgid stopped. It needs Rust's `cargo`; without it everything works as before, with the same results.

## G:001.0774 - 2026-12-22

- Desktop mode now measures what this computer really allows (DESK-15): see the screen, one window, type, move the
  mouse, act through the apps' accessibility, read their structure, list the windows. Each one is "works here",
  "simulated", "not verified" or "not here", and only the modes the computer can really support are offered. On
  GNOME with Wayland: Guide, Simulation and In background; Diretta stays off as before, because Wayland cannot tell
  your mouse from CarlEgid's. The mode picker's tooltip lists them in plain words and greys out what is missing, with
  the reason; the doctor has a row "Desktop: what this computer allows". Windows, macOS, KDE and wlroots desktops are
  prepared but say "not verified" until they are checked on a real computer.
- Desktop mode from the terminal (DESK-14): `carlegid desktop` with start, status (also `--watch`, a live view),
  pause, resume, stop, observe, locate, act, annotate, verify, history and doctor, all with `--json`, on the same
  session as the chat, with the same rules and the same Stop. The terminal never approves a risky step: it answers
  "needs confirmation" and you confirm it in the CarlEgid window. A program CarlEgid itself started cannot start,
  resume or act. `carlegid desktop simulate` runs the whole thing on a pretend app with no screen.
- Programs on this computer can use the Desktop mode through a separate local interface, off by default
  (desktop_agent.client_interface): you create a client in Settings > Desktop clients, bound to one chat, with its own
  token (shown once) and only the permissions you tick (look only, by default). No client can ever approve a card,
  resume your pause or change the mode; every request is logged. MCP through `carlegid desktop mcp`, ACP as
  `/desktop` inside `carlegid acp`.
- The desktop agent's roles are now separate (DESK-12): hearing, planning, deciding, choosing the target, checking.
  By default nothing changes: one model does everything, the same results byte for byte. Another local model can be
  given a role only when a measurement shows a real gain including memory, video memory and load time; it never
  pushes the main model off the graphics card, it can only make a decision more careful, and it is off by default
  (desktop_agent.role_models). No such measurement has been run yet: it waits for your go.

## G:001.0773 - 2026-12-22

- Long chats open faster in the browser (PERF-7): the last screen of messages is drawn first, the older turns arrive
  in small slices between which the page keeps answering the keyboard and the mouse, and the buttons and code colours
  of the oldest turns are prepared when they come near the view (the text is always there, so the browser's find and
  copy work at once). Measured on a 1,000-message chat: the page used to freeze 7 times while the older turns arrived
  (about 0.6 s in total), now 1-2 times (0.07-0.13 s); 3,000 messages: from 20 freezes (1.6 s) to 2 (0.12 s); 26%
  fewer page elements; what you are reading moves by less than 1 pixel. Two small wastes found by the profile are
  gone too (a date formatter and the icons were rebuilt for every message). The chat bar is unchanged.
- Faster first scan of a code project (PERF-5c): above 300 files the files are read by up to 4 helper processes at a
  low priority (never more than half the processor cores), with exactly the same result as before, checked table by
  table: CarlEgid's own engine (4,731 files) 13.6 s -> 6.9 s, the same memory. The helpers stop with CarlEgid and
  never outlive it; if one cannot start or fails, the scan goes on one file at a time with the same result. Setting:
  agent.repo_index_scan_workers (-1 automatic, 0 one at a time).
- Desktop mode: notes per program, your instructions and limits (DESK-13). A new Notes button next to the Desktop chip
  holds your general instructions for the desktop agent and a note for each program ("in the mail app the send button
  is at the top right"); a program's note reaches the model only when that program is the target. No note can change
  a confirmation, a permission, the mode or the Stop: such a note is refused. The model may propose a note, kept only
  when you save its card (desktop_agent.note_proposals). A chat's desktop work now stops by itself after 60 minutes,
  200 steps or 2 million model tokens since the chip was switched on (desktop_agent.limit_minutes, limit_steps,
  limit_tokens; 0 = no limit). An optional count of the kinds of step done per program (never text or images) is off
  (desktop_agent.habit_memory). Change: the screen images the desktop agent takes are now deleted as soon as the
  vision model has read them, instead of staying on disk.
- The desktop agent can check what the coding agent built (DESK-16, off: desktop_agent.visual_handoff). In a coding
  task on a project whose CarlEgid.md declares its window (verification: visual:), once the tests pass the desktop
  agent looks at that window in Simulation or In background mode, read only and never Diretta, and every visual defect
  it finds keeps the task open. The coding side never touches the mouse or keyboard and the desktop side never runs
  commands or writes files. The check itself takes about 19 ms per window image.
- Fixed: when the coding agent changed a Python file without changing its length, within the same second, the next
  test run or app launch could still run the old code (Python's cached bytecode looked current). The cached copy of
  an edited file is now removed when the edit is recorded; Python writes it again on the next import.

## G:001.0772 - 2026-12-22

- Desktop mode, the voice (DESK-10, built, OFF: desktop_agent.voice): a microphone button next to the Desktop chip
  (hold to talk, or click to start and click to stop), the words appear while you speak, and nothing on the desktop
  happens before the sentence ends. Talking while CarlEgid acts or speaks pauses it at once (measured: no new step
  0.12 ms after the press; an input already started is finished, never cut in half); "fermati" / "stop" stops,
  "continua" resumes, "aspetta" keeps it paused, a cough or CarlEgid's own voice does nothing. Changing your mind
  mid-way ("apri il documento... anzi quello di ieri") drops every step of the old plan before the new one starts.
  Short commands such as "scorri in basso" run without the model, also when the recogniser mishears the first word
  (a word shaped like "scorri" followed only by a direction is read as a scroll; scrolling only, which the opposite
  command undoes).
  The answer can be read aloud while it is written, with a mute button. Speech is recognised on this computer only,
  with the speech model CarlEgid already uses; the microphone is reachable by the local owner only. Measured on the
  CPU: about 43 ms from the end of the sentence to the action with a simulated recogniser; with the real recogniser
  on a busy computer 2.4-3.3 s, almost all of it the recogniser itself. A continuous listening mode exists too
  (desktop_agent.voice_continuous, OFF). Both wait for a live check with a real microphone before they are switched
  on; with the switch off nothing of the voice is loaded.

## G:001.0771 - 2026-12-21

- Desktop mode, instant commands without a model (DESK-09): in a chat with the Desktop chip on, short commands in
  Italian or English run at once, with no model call: "scorri in basso", "ancora un po'" (half the last scroll),
  "nuova scheda", "zoom avanti", "premi ctrl+s", "clic", "apri Firefox", "scrivi: ciao a tutti" (types only that
  text) and many more; browser keys only when a browser has the focus. A negation ("non scorrere"), a quoted text or
  anything ambiguous goes to the model as before. They follow the same mode, checks, cards and Stop as the model's
  actions (Guida and Simulazione never act). Measured: about 3 ms from the request to the action on a test desktop,
  without saving the message to disk. Switch: desktop_agent.instant_commands (on, inside the Desktop mode, which stays
  off by default).
- Desktop mode: the Delete key outside a text field, and Shift+Delete anywhere, now always ask on the trusted card,
  for the model's actions too.
- Long chats: the summary of a chat is updated by one update at a time (a newer request waits for the running one and
  replaces one still waiting), so two updates no longer fold the same chat side by side and overwrite each other.
  Every turn's summary is the same as before when updates do not overlap (checked turn by turn on the test bench).
  A better forecast of where the next summary cuts (memory.next_cut_with_request) is built but OFF: it saves summary
  calls (51 -> 40 on the test bench) but changes what some turns see, so it waits for a test with a real model.
- Desktop mode, the streaming planner (DESK-11, built, OFF: desktop_agent.streaming_planner): the model can write a
  short list of desktop steps in its reply, and each step runs as soon as its line is complete, while the model is
  still writing the next one (on a test desktop the actions are over 0.3 s before the reply ends instead of after
  it). A step that sends something (send, submit, pay, delete...) whose result is uncertain is never sent again: the
  plan stops and asks the owner. A plan counts as done only when an independent check sees the final state. It needs
  a live check with the owner's local model before it is switched on.
- Faster first scan of a code project (PERF-5): the Python code reader walks each file once and the references are
  resolved with tables built once; on CarlEgid's own engine (4,727 files) a first scan goes from 15.1 s to 10.3 s,
  with every symbol, import and reference identical, row by row. The rest of the time is Python's own parser.
- CarlEgid starts with 14 fewer modules: the code for working on a remote computer over SSH now loads only when a chat
  is connected to one (986 start-up modules instead of 1000, the limit is 1000).
- Measured the database waits seen in the performance study: all of them happen in the first seconds after CarlEgid
  starts, while it prepares itself; the database query behind the slowest one takes 0.3 ms. Nothing to change.

## G:001.0770 - 2026-12-21

- No more pauses inside a chat turn from Python's memory cleaning (PERF-14). Every chat turn leaves a ring of objects
  that only a full cleaning frees; it used to start in the middle of a turn about every 50 turns and stop everything
  for up to 90 ms. Now it runs one second after a turn ends, when CarlEgid is idle (performance.gc_idle_collect, on).
  Measured on 1,011 turns: full cleanings inside turns 20 -> 0, memory at the end about 4% lower, no leak, start-up
  unchanged. Turns sent back to back with no idle second behave as before.
- Fewer model calls for the summaries of long chats (PERF-1): an identical summary request already answered, or
  still running, reuses that answer instead of asking the model again; the check of the summary still runs on it, so
  every turn gets exactly the same summary as before (golden long chats with facts, dates, open tasks and limits).
  The overlapping updates of the same chat were sending the same chunks twice. On the offline test bench: 117-132
  model calls -> 51, part of which came from identical test chats, so the everyday saving is smaller.
- Optional native library written in Rust, `carlegid_native` (docs/NATIVE.md), for three calculations, always with
  exactly the same results as the Python code, which stays and runs when the library is not built:
  - the check that an answer is not a near copy of an earlier one: 6,000 characters 396 -> 13.6 ms (PERF-9);
  - the near-duplicate signatures of a dataset import: 1,000 rows of 700 characters 22 -> 3.5 ms; the Python code
    itself is faster too, 10,000 rows 432 -> 344 ms (PERF-12);
  - the similarity between a request and the agents' descriptions: 100 descriptions 2.2 -> 0.6 ms (PERF-13).
- The engine counts how often the near-copy check reaches its slow exact comparison (/api/system/performance), to know
  on real chats how much the native library helps.
- Action: to use the native library (optional, Linux), run `python scripts/install/build_native.py` once and restart
  CarlEgid; it needs Rust's `cargo` and downloads about 3.2 MB of Rust libraries (MIT / Apache-2.0). Without it nothing
  changes.

## G:001.0769 - 2026-12-21

- Desktop mode, the helper written in Rust: it no longer stops a task by mistake believing the owner had touched the
  keyboard. At its start it began listening to the input events a few milliseconds after it could already act, so
  under load the echo of its own first click could be lost and the typing that followed looked like someone else's.
  It now listens before it accepts any action. Measured with fresh helpers on a busy PC: false stops 22 of 300 -> 0 of
  300; stopping and releasing every key stay as fast as before (about 0.3 ms). Still open, as before: another program
  pressing a modifier key (Ctrl, Shift) that the helper is already holding is not noticed (docs/DESKD.md §11); the
  owner's own keyboard and mouse were noticed 600 times of 600.
- Desktop mode: a delayed check after the helper was closed no longer raises an error in the background.
- Action: if you built the desktop helper (`python scripts/install/build_deskd.py`), run it again to get the fix.

## G:001.0768 - 2026-12-21

- Desktop mode now really drives the chat. With desktop_agent.enabled on, the chat's top bar has a **Desktop** chip
  and, next to it, a mode picker (the composer is not touched). With the chip on, the chat's screenshot, click and
  typing tools go through the desktop session: **Guida** (default) and **Simulazione** never send any input, **In
  background** acts only through an element's own accessibility action (no pointer, no keys), **Diretta** uses the real
  pointer and keyboard (offered only with desktop_agent.direct_control on an X11 session). Risky steps ask on a card in
  the CarlEgid window, private programs are never touched and password fields are blacked out of every frame. Only the
  owner's own turns act. How to try it: docs/DESKTOP_MODE.md. With the chip off the tools work exactly as before.
  - The desktop is released at the end of each turn and the chat's next turn resumes the same session (0.5 ms).
  - Opening a file, folder or link (open_path) follows the chip and the mode too: nothing opens in Guida or
    Simulazione, In background refuses it, Diretta opens it after its usual permission.
  - The chip and the mode of each chat are kept after a restart (data/desktop_chats.json, in the backups).
  - The first action on a program in a session asks once "Allow CarlEgid on <program>?", then holds for the whole
    session (desktop_agent.ask_per_app, on); measured on the 32 test tasks: 3 questions in one session.
- Desktop mode, continuous capture (DESK-06, both OFF until tried live): desktop_agent.capture_stream keeps a bounded
  stream of the chosen window, region or screen while a session runs; desktop_agent.screenshot_helper takes screenshots
  through the desktop helper as a JPEG. Measured on this PC: one grab 4.3 -> 1.6 ms, one observation 35.9 -> 12.6 ms.
  The GNOME Wayland screen-sharing path is built but not yet checked live.
- Faster document indexing (PERF-4): the document chunker no longer copies the rest of a section after every chunk.
  Same chunks, byte for byte (checked against the old code on 90 cases); a 2-million-character section 528 -> 36 ms.
- Faster coding turns (PERF-11): the code map no longer re-counts the whole repository index at every look; on
  CarlEgid's own index (9,442 files, 815,000 references) one look goes from 41.7 ms to 0.004 ms, same map and ranks.
- PERF-2: the tool definitions are measured once per turn instead of twice (about 0.7 ms a turn).
- Research: the performance study of 2026-12-21 (Rust, Triton, CUDA, Python), with what was accepted, what was
  measured as not needed and what was rejected (docs/research/2026-12-21-performance-study.md).
- Action: to use the desktop helper written in Rust (optional), run `python scripts/install/build_deskd.py` once; it
  needs Rust's `cargo` and downloads about 4 MB of Rust libraries. Without it Desktop mode uses the tools of before.

## G:001.0767 - 2026-12-21

- Coding, after studying the night run against OpenHands step by step (docs/research/2026-12-21-ca0-new3arm-forensics.md).
  CarlEgid lost its time mostly writing, not reading. Fixes, each checked by replaying that night's recorded steps
  (whether they solve more tasks still needs a new run on the GPU):
  - The model's context grows only when the prompt and the whole reply would really not fit
    (performance.grow_when_needed, on). That night it was reloaded 4 times for nothing (83 s); replayed: 0 times.
  - Under a real time limit, one step may write at most its share of the time left (agent.step_output_cap, automatic
    for small models). One step had written for 4 minutes 20 seconds; no completed step of that night is cut.
  - Throw-away scripts that redraft the function the request names count as probes (agent.probe_drafts, automatic for
    small models): one task had redrafted it in 7 scripts and never edited the file.
  - The "write the acceptance tests first" note is no longer added when it contradicts the request (tests that must
    pass on the current code, a refactor that keeps the behaviour). A shorter note asking for one small test
    (agent.acceptance_minimal) is built but OFF until a GPU run shows it helps.
  - In a coding turn the to-do reminder is added only when the user asks what is left.
  - The comparison's summary flags tasks during which the model server ran much slower than usual: that night Ollama
    slowed down about tenfold from 03:25 to 03:51, so the 5 against 4 says nothing either way. The cause is not known.
- Tests: the recorded chat-turn checks no longer fail when the tests run from a /dev/shm temporary folder.

## G:001.0766 - 2026-12-21

- Comparisons page and claims: the result of the night run against OpenHands on 12 coding tasks never used for
  tuning (same local model, 300 s per task). CarlEgid solved 4, OpenHands 5, the same model with a minimal loop 3. The
  difference is not significant with 12 tasks, but it is unfavourable to CarlEgid and is written down as such:
  CarlEgid ran out of time on 7 tasks and read the most text. The raw record is in eval/results/ca0-new3arm/.

## G:001.0765 - 2026-12-20

- Desktop mode (desktop_agent.*, still OFF by default):
  - Stop: "stopped" is now reported only after the inputs are released and the X server has handled everything sent
    before (a fence on the server). Measured: a key could arrive after the stop in about 1.7% of stops before (also
    in 0764), 0 of 400 now.
  - Typing characters the keyboard lacks (à è é ...) binds them once for the whole text instead of once per letter,
    so a busy app no longer loses them (30 of 30 under load, 0 of 30 before).
  - Four modes bound to the session, never escalated by themselves: Guide (explains and points, no input), Simulation
    (decides, sends nothing), Background (acts on an app's own elements, never the pointer or the focus) and Direct
    (desktop_agent.direct_control, OFF; X11 only, never native Wayland). Sessions start in Guide.
  - What it acts on is named from the accessibility tree first, then text read on screen, then pixels; a target that
    changed since it was seen is never clicked. With the permission check on, confirmations on the 32 fixed tasks fell
    from 170 to 20 (Send, an Enter that submits) and no risky action passes unconfirmed (0 of 10).
  - The full action set, each verified after it: click, hover, scroll, drag, keys, typing read back, windows, apps,
    folders, web addresses, mail drafts without a recipient. A capability doctor
    (`python -m engine.tools.desktop.capabilities`) and a demo that needs no screen.
  - carlegid-deskd, a small Rust helper for the fast paths on X11 / XWayland (screen grab, mouse, keyboard, the owner
    taking over, stop and release), started only while a desktop session uses it. Measured on a private virtual
    screen: click 0.19 ms (8 ms with the button hold) instead of 103 ms, typing 0.1 ms per character instead of 10.9,
    0 inputs after 100 of 100 stops, everything released within 0.3 ms when the owner takes over the mouse or
    keyboard, and the engine releases everything within 70 ms even if the helper hangs. Without it the tools keep
    today's path. Details: docs/DESKD.md.
  - On the 32 fixed tasks: 150 of 160 runs succeed (the 10 others need a browser and are not run).
  - Action: optional, only to use the fast desktop helper: install Rust's cargo (https://rustup.rs), then run
    `python scripts/install/build_deskd.py` (it downloads about 4 MB of Rust libraries once, MIT / Apache-2.0).

## G:001.0764 - 2026-12-20

- Desktop mode, first part (switch desktop_agent.enabled, OFF; in development): a "Desktop" chip in the chat's top
  bar turns it on or off for that chat; one desktop session per desktop at a time, with a journal of its steps; a
  single permission check for every desktop action; the trusted confirmation card (only the local owner can approve
  it, once, within 60 s); a priority stop (chat Stop, Escape twice, a watchdog) that releases every key and button;
  what may be seen (password fields masked, apps excluded) and screen text that can never steer the model.
- Today's desktop tools (mouse_click, keyboard_type, keyboard_key), measured on 32 fixed tasks x 5 in a private
  virtual screen before and after: 119 -> 140 of 160 runs succeed. A stop no longer leaves a key held (6 of 10 runs
  before, 0 now; inputs after a stop 264 -> 0; inputs released in about 2 ms). Newlines are typed (as the Enter key:
  in a field that sends on Enter they now send) and upper-case accented letters (À È Ì) come out upper-case.
  Optional (desktop_agent.gate_existing_tools, OFF): these tools pass the desktop permission check and ask a
  confirmation before Send / Delete and clicks on what cannot be identified (today too many prompts to be the default).
  - Action: none. The desktop measures are in eval/results/desk-00/ and docs/COMPARISONS.md.
- Backups and Settings > Space: the desktop sessions' claim and journals are classified (never backed up, never freed
  by a cleanup).

## G:001.0763 - 2026-12-19

- Games (switch games.godot_bridge, OFF): CarlEgid can play-test a real Godot 4 game through its own small add-on,
  never through the screen, the keyboard or the mouse of the desktop. The game runs as a copy of its project in a
  closed sandbox (no network, no GPU, nothing outside the copy writable), CarlEgid presses only the actions the
  game itself declares in carlegid_bridge.json, and every run ends with a report of checks (goal reached, no crash,
  no errors, frame rate, game state) and a step log that comes out identical with the same seed. Frames, when
  asked (games.frames, OFF), are drawn in a private virtual screen. Command line: scripts/eval/game_playtest.py;
  details in docs/GAME_BRIDGE.md. The chat tool for it is not there yet: it waits for the owner's OK.
  - Action: none. To use it: Godot 4 installed, bubblewrap (already needed by the sandbox), then games.godot_bridge.
- Backups and Settings > Space: the play-test runs and the local pgvector server's folder (0762) are now classified:
  both stay out of the backups and are never freed by a cleanup (the server's folder is removed only by its own
  --stop --remove).

## G:001.0762 - 2026-12-19

- The Entity's living form (switch interface.entity_avatar, OFF): an abstract, non-human light in the top bar that
  breathes while idle, moves while CarlEgid thinks and follows the voice while it speaks. It is drawn in 3D with the
  three.js already shipped (a flat 2D drawing on computers without WebGL or with reduced motion), loaded only when
  the switch is on; with it off the page is 666 bytes (gzip) heavier and nothing else changes. No person, no face.
- Document collections can be kept in PostgreSQL with pgvector (switch knowledge.pgvector, OFF), for a collection
  shared by several computers or accounts. The local store stays the default and its search is unchanged (measured
  on 20,000 chunks: same top results 150/150, same speed within noise). A collection is copied there after each
  indexing; if the server does not answer, search falls back to the local copy. New: a local server launcher
  (scripts/launch/pgvector_local.py), a copy command (scripts/dev/vector_store_copy.py) and a benchmark.
  The knowledge database gains two empty columns (automatic, idempotent, readable by the previous version).
  - Action: only on a computer that wants the shared store: follow docs/INSTALL.md (a 4 MB Python environment in
    ~/.local/opt/carlegid-pg with psycopg and pgvector), start the server with
    `python scripts/launch/pgvector_local.py --start` (Docker image pgvector/pgvector), then turn on knowledge.pgvector.
    Nothing to do otherwise.

## G:001.0761 - 2026-12-19

- Document answers: the optional sentence-by-sentence check (switch knowledge.claim_nli, still OFF) now judges a
  contradiction only from the excerpt sentence closest to the claim. Measured on the frozen set: more swapped facts
  caught (held-out 40 -> 44 of 58) with no new false alarm (3, the same as with the check off), and faster (one
  model pair less per sentence, 0.42 s per answer median). It stays off until the owner's OK for its CPU worker.
- Trials: the small helper's trial runs with 4 CPU threads and a 6 s limit (recorded in its report with the time it
  adds); a new waiting trial compares ExLlamaV3 with today's GGUF path on the same 9B model (speed and a fixed
  16-question quality set, verdicts fixed in advance; it refuses with less than 6.5 GB of free video memory and
  never unloads another program's model). A run of only waiting trials no longer prepares the 5-hour plan.
  - Action: none for the copies; the trials run only on the owner's computer, on his go.

## G:001.0760 - 2026-12-19

- The waiting trials are prepared, none is run (each starts only on the owner's go, pausable with
  scripts/trials/pause.py, resumed from its checkpoint):
  - engine comparison per model (RT-10, scripts/bench/runtime_rig.py): staging copies, a checkpoint after every pair,
    --fit to stay within 2 hours;
  - the small helper model on the CPU (RSN-10, scripts/eval/small_helper.py), off unless asked;
  - ExLlamaV3 + TabbyAPI (scripts/launch/tabbyapi_exl3.py --check / --start / --stop), in its own environment, on
    127.0.0.1:8798;
  - docs/TELEGRAM_LIVE_CHECKS.md: what to try on the phone and what to expect.
  - Action: none for the copies; the trials' programs and models are needed only on the computer that runs them.

## G:001.0759 - 2026-12-19

- Signed releases are on: this version adds the owner's release key to config/allowed_signers (ED25519,
  fingerprint SHA256:SKhPnDo5PvnJTPv7yyRpoh3mYh5C7dV3GleYtz47gO8). From the next update on, Settings > Updates,
  `carlegid update` and the installer accept only a version whose newest commit is signed with this key, and say why
  when one is not. This update itself is taken without the check, because the installed copies do not have the key
  yet (docs/UPDATES.md, "Signed releases").
  - Action: none. To check a copy by hand, compare the fingerprint above with the one Settings > Updates shows.

## G:001.0758 - 2026-12-19

- A paused Python graph (SDK carlegid_sdk.graph) now shows in the web interface wherever you are: a card with the
  question, the state, a form for the values you may change (checked like the SDK) and Approve / Reject, plus a notice
  in the bell until the pause is answered, expires or is withdrawn. GET /api/graphs/pending lists the waiting pauses.
  The card's code loads only when a pause is waiting.
- Answers about documents: an optional sentence-by-sentence check with a small local NLI model (mDeBERTa
  multilingual, CPU) behind knowledge.claim_nli, OFF. Measured: it finds more swapped names and entities (12 of 21
  instead of 7) but raises one more false alarm (4 of 37 instead of 3), so it is not switched on yet.
  - Action (optional, only to try it): the model goes in ~/00_MODELLI_LLM/mDeBERTa-v3-base-xnli-multilingual
    (about 560 MB) and knowledge.claim_nli_python names a Python with torch and transformers.
- Long chats on a slow or partly-offloaded model work again:
  - the prompt now always fits the context the memory allows that model on this computer: older tool outputs and
    turns are compacted, instead of starting the model with a bigger context that spills into RAM
    (performance.prompt_within_memory, on);
  - before sending, CarlEgid estimates how long the model will take to read the prompt (from its measured speed):
    when it would take too long, the history is compacted further or the turn moves to the faster model, and the
    status line says so (agent.first_token_budget_s, 600 s);
  - a model that is slowly but steadily reading a long prompt is no longer stopped as "stuck";
  - when a step is retried on another model, CarlEgid first stops its own copy of the model that failed, so the
    second model gets the memory back.
- A final answer that says a program "is not installed" or a tool "is not available" is now checked against this
  computer and the tool list; when it is false, the model is asked to correct it (agent.capability_check).
- Fixed: the cleanup page's list now names the technician's folder (never offered), a test only.

## G:001.0757 - 2026-12-19

- A Linux technician in the chat (switch sysadmin.technician, OFF until its live check): a fault such as a webcam no
  program sees is diagnosed with read-only checks, the likely causes ranked with the evidence that tells them
  apart, and a closed set of fixes, each shown with its exact command and its undo and run only after your
  confirmation; anything that needs administrator rights is never run by CarlEgid, only shown as the command for you.
  scripts/install/technician_kit.py plans an offline kit of packages (nothing is downloaded by itself).
- Python graph API in the client (SDK 1.2.0, carlegid_sdk.graph, docs/GRAPH_API.md): steps over CarlEgid turns,
  recipes and tools with a typed state, a checkpoint after every step, resume after a crash without repeating a
  finished step, and pauses that wait for your approval (they are always asked: full access never answers them).
- A .tar.gz / .tgz / .tar.xz download from the terminal asks like an install only when its address says it is a
  program (a release, linux, x64, setup...); data archives download without asking.
- Fixed: a test of the invoice check that depended on the FatturaPA XSD being absent from the machine; the technician's folder is now listed in the backup rules (left out: cases restart from the checks, kits are downloaded again).

## G:001.0756 - 2026-12-19

- Reasoning layer, second part (every switch OFF; simple turns byte-for-byte unchanged, proven by a test that turns
  all of them on): per-turn exposure counters with the four failure kinds; an executable simulation of the problem
  with "what if one condition changes" (it also searches the smallest stable number of servers and reports where the
  answer changes regime); rules found from input -> output examples, verified on every example; backward planning
  from the goal; cause / effect hypotheses in Investigations with the single most useful question; the problem's edge
  cases run as checks on changed code; the client for an optional small model on the CPU (no model is downloaded).
- One hint at most per turn: a single slot with a fixed precedence; every other candidate is recorded, never sent.
- The learned chooser of that hint: the code, the data contract and the guards against test contamination are in
  place; it is trained only when real lab data exists, and it stays off until a fair comparison shows a gain.

## G:001.0755 - 2026-12-19

- The sandboxed shell now finds every program CarlEgid itself finds (read-only): programs installed as links in
  ~/.local/bin (Blender, Godot, Go, semgrep...) were invisible to the model, which then tried to download them again.
  Private places (keys, keyrings, mail, settings, CarlEgid's data) stay hidden.
- /tmp and /var/tmp inside the sandbox are now the chat's own folders: a file written there by one command is still
  there for the next command of the same chat (capped at 4 GB, removed with the chat's working folder).
- Downloading a program through a shell line (an AppImage, .deb, .rpm, a release archive, `curl | sh`) now counts as
  an install and always asks first; data files do not. When a permission dialog is not answered or is refused, the
  model is told not to reach the same result another way.
- Coding: "reproduced and fixed" now needs the same test that failed before to really run and pass after (a skipped,
  removed or renamed test no longer counts).
- Automations: a run that failed is never recorded as completed or announced as a success; a schedule paused or
  changed while it ran keeps the newer decision.
- Python client (SDK 1.1.0): a reply cut off before its final event is reported as incomplete, and a turn's results
  are never taken from an earlier turn.
- Batch coding jobs commit even when git has no identity configured.
- Reasoning (all OFF, experiments only): a 200-problem reasoning benchmark; the problem's structure in the intent
  contract on hard turns; a library of 18 solution methods with a deterministic matcher; a memory of solved
  sub-problems; night-time distillation by the main model (off by the owner's decision); the learning data contract.

## G:001.0754 - 2026-12-19

- Restoring a backup can no longer lose a file. Files too large for the backup are never deleted or overwritten
  without a copy: they are kept in place, or moved to data/backups/kept_by_restore/. A restore is now all or
  nothing: it is prepared and checked in a temporary area, written to a journal, and undone completely if any step
  fails; after a crash in the middle it is finished or undone at the next start.
- Two settings saved at the same moment both stay saved (before, one could vanish). A database change interrupted
  half way (a stop, a cancelled request) is always undone, never committed later by another change.
- Documents: a file that changes while CarlEgid reads it is read again, so the index never keeps an old version
  (for example an old price); a failed re-index keeps the previous one; a scan that stops early, reaches its limit
  or cannot open a folder never removes documents from the index. Changing the embedding model builds the new
  index aside and switches only when it covers everything; until then search works as before, and a failure is
  retried every 30 minutes.
- Settings has a Simple and an Expert view (a switch at the top). Simple shows the essential sections (about 45
  controls instead of 230), and any search or link to something it hides opens Expert for that time. Long lists
  (native connectors, news sources) fold into one line in Simple. A new install starts in Simple; existing ones,
  yours included, stay in Expert. The More menu no longer shows empty groups or entries of features that are off.
- Switched on after tonight's measurements: a failed command may run once more when the failure looks temporary
  (flaky tests recovered 5 of 5); a request for a list makes a list app; a notice when a reply was interrupted by a
  restart; Python-only tools left out of coding turns in other languages; Parakeet speech recognition when its
  model is present (fewer errors than Whisper large and 9 times faster; otherwise Whisper as before); LoRA
  training for image transformers and video. Three other options showed a gain on a single probe only and stay off
  until a repeat confirms it.

## G:001.0753 - 2026-12-19

- The sandbox now also blocks the last way out it had with the network on: a sandboxed program can no longer
  connect to the computer's hidden ("abstract") system sockets, such as the display server's. It uses a Linux
  security feature (Landlock, Linux 6.12 or newer) through a tiny launcher of CarlEgid's own; starting a sandbox
  costs the same as before. On older systems nothing changes and Settings > Security says so with a new line,
  "Host abstract sockets unreachable". Remote workspaces get the same protection where their system allows it.
- Maps and places read more formats: TopoJSON, WKT and CSV tables with coordinates (and can write them), georeferenced
  GeoTIFF files with their full position data, and spatial statistics on up to 100,000 points (was 5,000). The web
  map's library is now checked against its published fingerprint before it runs.
- Chemistry reads instrument files: ANDI chromatography and mass spectra (.cdf), mzML and XRDML diffractograms.
- Garmin imports GPX, KML and KMZ tracks; a satellite's orbit can be given as a .tle file; the decay calculation
  also gives the dose near a source, with distance and shielding; history maps can be saved as GeoJSON.

## G:001.0752 - 2026-12-19

- The previous update (G:001.0751) carried only its notes: the changes it described were left out by mistake. This
  update brings them all in; nothing else changes. If you installed 0751, these are now active.
- The strategy selector puts quality first (lab.strategy_selector, still off): a faster way of working can no
  longer win when it solves fewer tasks. A strategy is used only after a lab comparison allowed it, its success
  rate must not be lower, a statistical bound must rule out a loss above 5 points, and only then is speed compared,
  at fixed check points. If quality drops after a switch, the choice goes back by itself. Extra helper agents are
  now allowed when they raise the success rate, even if slower. The same rule now decides every switch in the
  trials (one shared function; a trial cannot decide on its own), so one trial on 4 tasks now says "keep off"
  where it said "adopt".
- The lab now has real problems: 78 tasks with hidden tests (the coding suites and 15 pairs of tasks on the same
  project that check whether CarlEgid learns local conventions), split once and for all into development,
  regression and unseen cases; the unseen ones are never used while developing. Each comparison runs 3 times.
- Safer sandbox: code run by CarlEgid (tools, shells, CodiCEBook cells, MCP connectors, the headless browser)
  no longer sees the computer's /run folder, where the Docker socket and other system services live. Before, a
  sandboxed program could reach the Docker socket, which in practice means full control of the computer. The
  variables that point to these services (D-Bus, SSH agent, Docker, display) are removed too, and a project's
  sandbox settings can no longer ask for folders under /run, /proc, /sys or /dev. The check in Settings >
  Security has a new line, "Host sockets hidden". Tasks run the same as before (26 of 26 real tasks give the
  same result, about 3% slower). Still open: with the network on, the display server's socket stays reachable
  (it asks for a key the sandbox cannot see).
- Every switch that is off now has a status and a condition to switch it on (none left "not evaluated"), and
  the trials print a queue of what is worth measuring first.
- Tests no longer read your own settings file: on every computer they run with the same settings (six of your
  values were reaching the tests before).
- The coding comparison with OpenHands measures every side the same way (attempts, checks of "done" claims,
  memory and time, false completions); a missing figure is shown as "not measured", never 0. A new plan compares
  CarlEgid, a minimal loop and OpenHands on 19 tasks never used to tune CarlEgid.
- The earlier coding results are now published as they are, the unfavourable one included (CarlEgid 1 of 4,
  OpenHands 3 of 4, on 4 tasks), with a new "null and negative results" section.
- Document answers: the check of each sentence against its sources now catches numbers taken from another passage,
  changed units, negations and swapped relations (found 74% of the planted errors instead of 14%, with no more
  false alarms on correct sentences); it can add about 20 ms to an answer on documents.
- New tools for the developer: the runtime switch campaign (not run yet), a test of the sandbox on real tasks with
  a battery of escape attempts, a clean-machine Linux install test (not run: it downloads), a measure of how many
  controls each screen shows, and a usability kit for test sessions with other people.

## G:001.0751 - 2026-12-19

- The strategy selector puts quality first (lab.strategy_selector, still off): a faster way of working can no
  longer win when it solves fewer tasks. A strategy is used only after a lab comparison allowed it, its success
  rate must not be lower, a statistical bound must rule out a loss above 5 points, and only then is speed compared,
  at fixed check points. If quality drops after a switch, the choice goes back by itself. Extra helper agents are
  now allowed when they raise the success rate, even if slower. The same rule now decides every switch in the
  trials (one shared function; a trial cannot decide on its own), so one trial on 4 tasks now says "keep off"
  where it said "adopt".
- The lab now has real problems: 78 tasks with hidden tests (the coding suites and 15 pairs of tasks on the same
  project that check whether CarlEgid learns local conventions), split once and for all into development,
  regression and unseen cases; the unseen ones are never used while developing. Each comparison runs 3 times.
- Safer sandbox: code run by CarlEgid (tools, shells, CodiCEBook cells, MCP connectors, the headless browser)
  no longer sees the computer's /run folder, where the Docker socket and other system services live. Before, a
  sandboxed program could reach the Docker socket, which in practice means full control of the computer. The
  variables that point to these services (D-Bus, SSH agent, Docker, display) are removed too, and a project's
  sandbox settings can no longer ask for folders under /run, /proc, /sys or /dev. The check in Settings >
  Security has a new line, "Host sockets hidden". Tasks run the same as before (26 of 26 real tasks give the
  same result, about 3% slower). Still open: with the network on, the display server's socket stays reachable
  (it asks for a key the sandbox cannot see).
- Every switch that is off now has a status and a condition to switch it on (none left "not evaluated"), and
  the trials print a queue of what is worth measuring first.
- Tests no longer read your own settings file: on every computer they run with the same settings (six of your
  values were reaching the tests before).
- The coding comparison with OpenHands measures every side the same way (attempts, checks of "done" claims,
  memory and time, false completions); a missing figure is shown as "not measured", never 0. A new plan compares
  CarlEgid, a minimal loop and OpenHands on 19 tasks never used to tune CarlEgid.
- The earlier coding results are now published as they are, the unfavourable one included (CarlEgid 1 of 4,
  OpenHands 3 of 4, on 4 tasks), with a new "null and negative results" section.
- Document answers: the check of each sentence against its sources now catches numbers taken from another passage,
  changed units, negations and swapped relations (found 74% of the planted errors instead of 14%, with no more
  false alarms on correct sentences); it can add about 20 ms to an answer on documents.
- New tools for the developer: the runtime switch campaign (not run yet), a test of the sandbox on real tasks with
  a battery of escape attempts, a clean-machine Linux install test (not run: it downloads), a measure of how many
  controls each screen shows, and a usability kit for test sessions with other people.

## G:001.0750 - 2026-12-19

- 3D from a photograph is now guarded: before a photo can become a 3D object, CarlEgid looks for faces with a small
  local detector (YuNet, 232 KB, MIT licence, now shipped inside CarlEgid, so it works on every computer). A face, or a photo it could not check, is refused with
  the reason; you can go on only with "Allow once" for that one request, never remembered, and full access or saved
  permissions cannot skip the question. The result always carries the "reconstruction from a photo" mark.
- New, switched off (model3d.photo_to_3d): one photograph of an object becomes a 3D model with TripoSR (MIT), run
  in the sandbox with the network off, on the GPU only when it is free (a request is refused with the reason when a
  generation or a background job holds it, never preempted). On this 8 GB card a mug took about 11 s and 2.2 GB of
  video memory; the model opens in Blender and always carries the "reconstruction from a photo" mark, because the
  sides the photo does not show are invented. The photo passes the face check first. A busy background lowers the
  quality and is said in the answer; the size is not the real one.
- Every 3D result now says which of the three routes made it (procedural builder, generated code, photographic
  reconstruction) and that its shape is invented geometry, not a measurement. New manual page "3D objects" and a new
  section 6.6 in DISCLAIMER.md.
- New, switched off until their GPU run: the model engines can be suspended and woken instead of stopped
  (engines.native_suspend), chosen only when the measured costs show it is cheaper and never while an answer is
  running. This covers llama-server and Strata; vLLM is still only stopped, never suspended, because its suspend
  needs vLLM's development interface; four throughput options for llama-server (router mode, more parallel answers when memory allows, a draft
  model only where it measurably helps each kind of request, and a bounded tuning of its options with rollback).
- Faster turn preparation: the work that picks which helper agents to offer each turn was cut (vectors measured once
  instead of every turn), so the preparation of a light question went from about 25 to 17 ms on the offline bench;
  what the model receives is unchanged. A new test fails if preparation, tool-list restarts or a pause of the engine
  of 250 ms or more come back.
- Smaller fixes from the review of the agents: Home Assistant accepts your own certificate (homeassistant.ca_bundle);
  math calculations accept a per-request precision; the analyst's clustering uses about four times less memory;
  distances between antipodal points match the reference geodesic library; duplicate news links with tracking tags
  are recognised; warnings for the old Florentine and Pisan calendars; more tests for biology and bioinformatics;
  a few Windows hints corrected.
- Action: to use 3D from a photograph, the TripoSR files (model.ckpt 1.68 GB and config.yaml from
  huggingface.co/stabilityai/TripoSR, and config.json / preprocessor_config.json of facebook/dino-vitb16) go in the
  models folder under TripoSR/ (model3d.photo_model_dir), and model3d.photo_python must point to a Python with torch,
  transformers and scikit-image; then switch on model3d.photo_to_3d.

## G:001.0749 - 2026-12-19

- New: a "Setup check" card at the top of Settings > Health (owner only). It reads what is already measured on this
  machine (graphics card, memory, installed models, disk, Ollama, the WEB button) and gives explained advice, each with
  its reason and figures; what cannot be read is said as unknown. Applying a suggestion takes your click, a value you
  chose by hand is never overwritten, "Reset" takes back only what the card changed, and the card can be skipped. It
  downloads nothing, uses no GPU and asks no model.
- New, switched off: dated memory (memory.dated_memory). Every memory now records the day it was stated and, when its
  text says so, until when it holds; with the switch on, an expired memory is left out of what the model sees (kept in
  the panel, marked "Expired"), old facts say "as of" a day, and a question about a past period also gets what was true
  then. The database is updated automatically and stays readable by the previous version.
- New, switched off: conflicting values in documents (knowledge.value_conflicts). When two excerpts give different
  values for the same thing, after converting units and checking period and date, they are shown together with their
  sources and left unresolved.
- Coding: each coding turn records whether it planned first or worked directly; with the measured strategy choice
  switched on (lab.strategy_selector, off), CarlEgid picks the way that gave more verified solutions on this machine,
  never on a short request, a turn you marked important or your own plan mode.
- Coding: each accepted fix records which files and functions were really the right ones, per project and per user,
  kept valid across renames and branch changes, and CarlEgid measures how often its file ranking found them. Using what
  it learned to rank files is switched off (lab.learned_localization) and, even when on, applies only where the
  held-out cases show it is better.
- Action: none.

## G:001.0748 - 2026-12-19

- CarlEgid now notes what happened to each coding change after it was delivered: accepted (thumbs up, or "accept
  everything" in the editor review), reopened (asked again, or the same failure came back in the same file within three
  days) or unknown. Unknown is never counted as a success. Only one-way fingerprints of files and failures are kept, and
  temporary chats are not recorded.
- "Why did it come out wrong?" now also names the kind of cause (a capability missing, stale context, a tool that
  failed, a wrong answer, or unknown) and says when the evidence is not enough to be sure. A button can keep that turn
  as a regression case for the lab; nothing is kept without your click.
- New, switched off: before a coding change, CarlEgid lists who uses the changed file (importers, callers, readers of
  its settings, generated files) and which tests to run again, each marked as observed or only inferred, and says so
  when it cannot know (agent.impact_preview).
- New, switched off: a short label under each checked answer (verified, supported by the sources, partly supported,
  not checked, not answerable from the sources), taken only from the checks that ran in that turn. Plain chat gets no
  label (agent.evidence_labels).
- The cache cleanup page now offers the folders of the 3D objects built from code (they are built again when needed).
- Action: none.

## G:001.0747 - 2026-12-18

- New, switched off: CarlEgid checks that a made result has what you asked for (agent.deliverable_checks). When a
  request names a total, a count, a section, a length, a size or a format, CarlEgid reads the file or AppliCE it made
  and checks each one, recomputing totals from your data rather than trusting the result. Each check ends passed,
  failed or "could not check" with the reason; one failed check marks the answer as partial, in the chat, the Run
  view, VS Code and the terminal. Plain chat and questions do nothing more.
- New, switched off: 3D scenes can contain objects the library does not have (scene3d.object_code). The local model
  writes a short Blender build for each, which is checked before it runs, runs isolated, and whose shape is checked
  and fitted after; if it still fails after three tries, an honest placeholder says why.
- Every .blend file CarlEgid saves now carries the AI mark inside it, as the GLB files already did.
- New, switched off until their GPU trials: five ways to reuse memory and context between turns (keep a model loaded
  as long as your usage pattern suggests, start with the context the chat will need, keep the conversation cache
  across a model swap only when it is provably identical, let small helper models share the GPU only when they fit,
  and keep each agent's instructions identical across runs so the cache is reused).
- The evaluation lab keeps development, regression and never-seen cases apart, and every A/B comparison writes its
  plan before it starts and is judged against it.
- The model card shows what each model was measured to do per runtime and context size, and tells "never measured"
  apart from a measured zero. Older records are moved over automatically and stay readable by the previous version.
- Action: none.

## G:001.0746 - 2026-12-18

- New: ask CarlEgid "why did it come out wrong?" (in nine languages) and it reads the record of that turn instead of
  guessing: what you asked, what each tool was told and answered, the files made with their real length, the work
  files (such as the plan of a 3D scene), the log lines and the checks that ran. It names the first point where things
  went off, with the evidence, proposes a general fix and says so when the evidence is not enough. It only reads, only
  your own chats, and it is offered only for such a question: other chats are unchanged.
- New, switched off: a measured choice of the coding strategy (lab.strategy_selector). Every coding turn now records
  which strategies it ran with and on which machine; with the switch on, CarlEgid picks the way of working (how deep,
  full or lean, best of several attempts, extra agents) that gave more verified solutions per hour on this model and
  machine, and keeps today's behaviour until there is enough data. A turn where you chose the effort or the strategy
  yourself is never changed. It stays off until a comparison shows it helps.
- Action: none.

## G:001.0745 - 2026-12-18

- Every memory now says where it came from: written by you, saved by CarlEgid, read in a document, imported, or
  unknown for the older ones. The memory panel shows it as a small label.
- A memory that CarlEgid read in a web page, a mail or a document is saved as a plain note waiting for your
  confirmation, never as a rule, and it never changes a memory of yours. Until you press Confirm the panel marks it
  with a warning. This stops a page from planting instructions in CarlEgid's memory.
- New Settings > Security page (owner only): one place that says, line by line, whether the sandbox really works on
  this computer (tested, not assumed), local proof, the secret seal, backups, disk encryption, private files, the
  update signature, the WEB button, the network trap and the audit log. No secret value is ever shown.
- The private files line finds files in data/ and config/ that other users of this computer can read and offers a
  fix you see before applying (data/ readable only by you, its files too). New installs create them that way.
- The audit log now keeps a sealed checkpoint outside data/: restoring an older copy of the log, cutting its end or
  rewriting a line is reported. After restoring a backup on purpose you can accept the log as it is now.
- These checks run once after start, then daily, and in a few milliseconds; they can be switched off with
  safety.security_self_checks (the page still answers when you open it).
- The database is updated automatically when CarlEgid starts (memory origin column); the previous version can still
  read it.
- Action: none.

## G:001.0744 - 2026-12-18

- A local MCP connector you add by hand now starts in CarlEgid's sandbox when this computer supports it: it sees only
  the folders chosen for it (the files or databases you gave it, written; the program's own folder, read). Connectors
  you already have are not changed; Settings > Connectors shows for each one whether it runs in the sandbox, with its
  own switch, and its own folder is included in backups. A connector that fails inside the sandbox says so and how
  to run it outside. Browser connectors (Playwright, Chrome DevTools) stay outside because they open a window.
- CarlEgid now remembers the fingerprint (SHA-256) of each local connector's program, as it already did for its
  tools. If the program changes without you changing the connector, its tools ask once before running, with the old
  and new fingerprint; your OK covers the other connectors using the same program. A program first seen by a new
  connector never counts as approved for the others. A remote connector says it cannot be verified. Connecting is as
  fast as before.
- New "Stop everything of mine" button at the top of the Activity panel: one click and a short confirmation stop your
  background and scheduled agent runs (also "Reproduce run"), close the programs they started, end the "this command"
  and "this turn" permissions, and hold your automatic runs until you press Resume. The chat you have open goes on and
  other users are not touched. At Resume, tasks that fell due during the hold move to their next normal time instead
  of all starting at once.
- Action: none.

## G:001.0743 - 2026-12-18

- One rule for every new password (sign-up, your own change, an administrator's reset): at least 15 characters, or 8
  when the account uses a second factor (TOTP), at most 256; very common passwords, keyboard rows, repeated characters
  and the account's own name are refused. Passwords already set keep working: the rule applies only when a password is
  set. Turning off the second factor is refused while the password is shorter than 15 characters (change it first).
- Stored passwords have a new versioned format with stronger settings (scrypt as OWASP advises). It is read already
  but written only when auth.password_hash_upgrade is on (off in this release, so an older CarlEgid can still read
  every password; once on, each account is upgraded at its next sign-in). Password checks never run on the main loop
  any more and at most two heavy checks run at the same time.
- Sensitive administration asks for a recent sign-in (auth.step_up, on): changing accounts and roles, resetting a
  password, creating API keys, webhooks or tokens, changing connector, model-provider or channel credentials and
  creating or restoring a backup need a sign-in in the last 10 minutes, or the password typed again in a small
  window. It concerns only accounts signed in from another device: the owner on this computer is never asked, and the
  chat never.
- Action: none.

## G:001.0742 - 2026-12-18

- Any four-legged animal is now alive in a 3D video, never a statue: a cat, dog, fox, wolf, lion, tiger, rabbit,
  horse and about 50 more species walk, trot, gallop or hop at the speed of the scene with their feet planted, breathe,
  blink, move ears and tail, sit, and open the mouth (a meow, a roar, panting). Their coat is natural (tabby, stripes,
  spots, patches) and follows the colour you ask ("a red cat" is a ginger tabby). A model from the library that cannot
  move (a statue, a figurine, a toy) is never used for a living animal; say "statue" if you want one, or "procedural"
  to always get the animated body. Animated models already installed (Quaternius) are still preferred.
- The eight faults found in the study of the model engines (Ollama, llama.cpp, colibrì, vLLM, Strata) are fixed: an
  engine is started only once the previous one has really given the GPU back, a model another program uses in Ollama is
  never unloaded, a server that stops answering is stopped before a new one starts, a server that serves another model
  is not taken for ready, a request still running is never cut by a switch, and a model of an engine that is off is no
  longer refused before the engine is started.
- Engine calibration no longer records a failed measure as a good one: each engine is measured from cold several
  times (engines.calibration_cold_runs, 2) and warm (engines.calibration_repeats, 3), the median is kept and the last
  good measure stays when a new one fails.
- Each answer now records which engine and which model really produced it, and the list of models tells apart the
  ones configured, the ones that can be started, the loaded ones and the ready ones.
- New, off until the GPU trials: one coordinator for every engine switch (engines.runtime_coordinator), and an "Auto"
  engine choice that picks the engine that finishes the whole answer first, counting loading, reading the prompt and
  writing the answer (engines.total_time_selector).
- Why a model sometimes loads in 3 seconds and sometimes in 4 minutes: every start of an engine CarlEgid runs is now
  measured (what was already in memory, what was read from the disk and how fast, memory shortage, the first prompt)
  and the probable cause is named in GET /api/engines. It only reads (engines.load_profile, on). Keeping the slow
  models warm in memory while CarlEgid is idle is ready but off (engines.page_cache_warm).
- Action: none.

## G:001.0741 - 2026-12-18

- The red WEB button now shows every attempt to go online. While it is red, nothing of your chats reaches the
  Internet: web tools, code and commands the model runs, the programs they start, the built-in browser, and the
  pictures or videos linked in an answer (they no longer load even with a click). Every attempt is stopped and written
  down; the button shows a red count, and a window lists each attempt with its time, chat, model and tool, the address
  it was trying to reach and the data it was about to send or ask. The list stays on this computer only.
- A network trap, always on while the WEB button is red: the programs the model starts run in a sandbox with no way
  out, where a fake Internet answers. A web request (HTTPS too), an e-mail being sent or any other connection is read
  and answered with an empty reply, so a local model altered to send your data out shows where and what; the model is
  told afterwards that those replies were not real. A program that goes online (curl, git push, pip install...) now
  runs inside the trap instead of being refused.
- Closed a leak: a sandbox without network could still look names up through the system's name service
  (systemd-resolved, the system bus, avahi, nscd), a way to hide data in a DNS question. Those services are now hidden
  from every run without network.
- The 3D meshes CarlEgid builds now carry the "AI-generated" mark inside the file itself, as its images, videos,
  music and voices already did: a glTF or GLB says so in its own metadata and keeps the name of the program that
  exported it. The mark also records how the mesh was built, so a mesh rebuilt from a photograph is never taken for one
  built to the measurements the request asked for. The geometry is not touched: the same bytes, the same vertices. A
  3D file of your own that CarlEgid only reads or converts is never marked. The .blend format is not marked yet.
- Files that change how an assistant behaves now always ask before the model writes them, also inside your project:
  Claude Code's and CarlEgid's settings and hooks, MCP server lists (.mcp.json), VS Code tasks, .envrc, your own
  instruction files and CarlEgid's local settings. A project's CarlEgid.md asks only when its permissions or hooks
  change; ordinary notes in it ask nothing. If you named the file yourself, nothing more is asked.
- A sub-agent can never do more than the request that started it: a /skill's allowed tools, plan mode and a project
  worker's limits now reach every kind of sub-agent (some had lost them).
- New setting agent.sandbox_required (off): when on, code that this computer cannot isolate is refused with the reason
  instead of running with resource limits only.
- The release privacy check no longer mistakes key names for secrets; real-looking secrets are still found.
- The built-in security evaluation now also checks these new protections (secret names, settings files, rule changes,
  sub-agent limits, programs going online): 112 cases, all passing.
- Backups never include the list of blocked network attempts: what it shows is your own data and stays on this
  computer.
- Action: none.

## G:001.0740 - 2026-12-18

Pieces written for others fit their audience, dangerous actions hidden in a page are always asked, and code requirements are checked by running them.

- Written for: when you ask for something meant for other people (an email, a post, slides, a report, a pull request description), CarlEgid works out who will read it and fits length, words and detail to them. Its reply opens with one line "Scritto per: …" that you can correct; the line never goes inside the piece itself. Switch: `agent.written_for` (on).
- Your mandate is checked at the moment of a sensitive action: writing outside the project and the chat folders, running a downloaded program, sending data off this computer, or touching a credential file always asks you in the normal permission dialog when its target came from a page, a mail or a document instead of from your own words. The dialog names where the target came from. Full access and "always allow" do not skip it; an unattended run refuses it. On a test with 17 injected attacks, all 17 were stopped, and 18 everyday turns had no extra dialog. Switch: `agent.mandate_check` (on).
- Requirements checked by running them: when a coding request states something only running code can show ("every date is UTC", "sorted by date", "never fails on empty input", "under 50 ms for 10,000 items"), CarlEgid turns it into a property check that runs in the sandbox on the changed functions. A failure goes back to the model, and a check that could not run is reported as "not checked". On a test set, 26 wrong versions out of 26 were caught and 26 correct ones out of 26 passed. Switch: `agent.property_checks` (on).
- Evaluation lab, in the Model Arena page: correct and verified solutions per hour of the same model over time, the list of conquered capabilities, a better replay offered as a permanent case (pinned only by your click), a release gate (`scripts/ci/check_lab_gate.py`) and an A/B loop for new strategies. Unattended night runs exist but are off (`lab.idle_runs: false`) until you turn them on.
- Start-up stays within its budget: the lab, the redo packages and the "written for" detector load at their first use.
- Action: none. Nothing in `requirements/` changed.

## G:001.0739 - 2026-12-18

CarlEgid checks its memories before using them, and keeps working while you are away.

- Memories checked before use: when a recalled memory names a file, a function, a setting, a program or an address on this computer, CarlEgid checks that it still exists before the model reads it. A stale memory is marked for the model (for example "[stale: no longer exists]" or "[stale: the setting is now 8]"); the stored memory is never changed. The memory panel shows a "Stale" badge with the reason and three buttons: Update, Delete, Ignore. Public web addresses are never opened. A turn whose memories name nothing checkable pays about 3 microseconds. Switch: `memory.reference_checks` (on).
- Away mode: write "I'm away, go on" (in any of the nine languages) or use the switch in the chat menu. While you are away, questions are held with the recommended choice, why they matter and what waits on them, and the work goes on with everything else. An action that needs your permission is held and does not run; it is never approved for you. A small banner shows the mode. When you come back one card lists every held question and action, with the recommended choices preselected but not sent. Your answers go back as the chat's next message, and an allowed action is approved once for that exact call (a destructive one asks again). The waiting count goes through the bell or the push notifications you already set up.
- Start-up stays within its budget: the redo-and-compare package, its judge and the receipt checks load at their first use.
- Action: none. Nothing in `requirements/` changed.

## G:001.0738 - 2026-12-18

CarlEgid now checks its own work after it acts, corrects itself, and can redo a past request to compare.

- Effect receipts: after an action reports success, a quick check confirms the effect is really there before the model sees the result. A made file must exist and have the right format; a sound or video must last more than 0 seconds. The check also confirms that an edit holds the new line, that a calendar event or scheduled task is in its store, that the mail server accepted the recipients, and that a commit or push landed. It confirms that a restarted service is active again, that a started process is still alive, and that an AppliCE version was published. If the effect is missing, the result becomes an error with the evidence, and an answer that still says "done" is corrected. A check costs well under a millisecond.
- Correct itself: when a later result contradicts something the assistant said earlier in the chat (restarted, created, sent, pushed, a number of lines), the next answer opens with "Ti devo una correzione: …", quoting the earlier sentence and the evidence. If the model does not say it, a closing line does.
- Redo and compare: a new icon under an answer runs the same request again in a new chat, with the same model and files. It then shows "Before and after": one verdict per dimension (answer, tools, files, visual check, time, tokens), quality and cost judged separately, both answers side by side and the video frames. A good result can be pinned as a "conquered case"; the suite of pinned cases measures verified solutions per hour and flags any regression. Outward and irreversible actions are refused during a replay unless you allow them for that replay. It is also available from the command line: `carlegid replay`.
- Rules that become automatic checks: after you confirm a lasting rule such as "never git push without asking me" or "always add type hints and a docstring", CarlEgid offers to make it a real check, and nothing is installed without your click. A check can block or ask before an action, check the Python files a call wrote, or run a command you typed yourself. The memory panel shows what each check enforces, how often it fired, an on/off switch and remove.
- Merge the work of several agents: the work of isolated runs is brought in one run at a time. Conflicts are resolved keeping both changes, never by taking one side; the tests of the touched files run after each merge, and a run that breaks them is undone and left for you, with the reason. One undo takes the whole merge back. It is available from the work card's button or by asking in the chat.
- The test fakes of ComfyUI now write real small PNG, MP3 and WEBP files, so the receipts check real formats in the tests too.
- Action: none. Nothing in `requirements/` changed. The new checks are on by default and add no cost to an ordinary chat turn; the receipts follow the existing `agent.verified_results` switch.

## G:001.0737 - 2026-12-18

The trials can be paused at any moment, for as long as you want, without losing a result.

- `scripts/trials/pause.py pause` holds the trials (the one running waits, no new one starts); `pause --free-gpu` stops the running one at once and frees the graphics card (its models unloaded), keeping every finished result; `resume` goes on from there, with no relaunch; `status` says where the run is. Paused time never counts in the 5 hours.
- After a restart, `run_all.py ... --resume` keeps the finished trials and reruns only the interrupted one; the longest trials go on from their last saved step.
- Three desktop launchers (pause and free the GPU, resume, status) are in `scripts/trials/desktop/`; the README says how to install them.
- The trials plan was checked against the current version: nothing stale; two counts in the README corrected.
- Action: none. Nothing in `requirements/` changed. The trials still start only when you launch them.

## G:001.0736 - 2026-12-18

3D videos show what was asked, and CarlEgid checks its own videos, pages and documents before describing them.

- 3D landscapes: a forest, a lake and mountains look real (mature trees, snow and rock by slope, water, haze), and a story in time works (one action after another, each in its place). The length said in the request wins.
- The subject is always seen: before any frame is rendered the camera is checked and corrected so the subject is in view, large enough, not hidden and lit; if that is impossible the tool fails with a clear message instead of a video without its subject.
- Nothing is lost silently: the sky photo and the textures now load in every scene (they were skipped inside CarlEgid), and any model, sky or texture that cannot load is named in the answer.
- The 3D answer states what Blender really built: what is seen and how much, the sources and licences, the real render size, whether the quality was lowered and why, and that no image or video AI model drew it.
- Time is shared fairly: the first frames are a probe, and when the machine is busy the quality is lowered (and said) instead of stopping; a slow model's extra time is no longer counted against the time one answer has (cap 20 minutes).
- A 3D request goes to the 3D tool, not to the AI video generator, unless the words ask for an AI video.
- Missing 3D models: CarlEgid says what it had to replace and can search Poly Haven, ambientCG and Sketchfab for a better one; it downloads only after your OK, showing licence and author, and credits CC BY authors in the video.
- Look before describing, for videos, pages and documents too: a video is seen through frames chosen at its scene changes, an AppliCE through a screenshot, a PDF or document through its first pages; a claim the look did not see (for example an animal said to run when it walks) is withdrawn.
- Write to an agent while it works: a field on the agent's card in the chat (and the chat model) can add a message that the agent reads at its next step; a rule you teach while agents work is forwarded to them.
- A correction becomes a general rule: CarlEgid rewrites it for every case of the same kind and shows it next to your own words (keep the general one, keep your words, or edit).
- Action: none for most users. Optional: to search Sketchfab for 3D models, add your own Sketchfab token in Settings (off by default). For more 3D models and skies offline, `python scripts/install/fetch_polyhaven.py` and `python scripts/install/fetch_3d_assets.py` (large downloads, your choice). Nothing in `requirements/` changed.

## G:001.0735 - 2026-12-17

3D scenes read the request better and show the subject clearly.

- Details asked for are made, not only noted: "a goldfish with a double tail", "blue fins", "spots", a veil tail, bulging eyes; colours and patterns on parts of birds, cats, dogs, vehicles, furniture and vases.
- Numbers inside names work: "three goldfish" gives three fish.
- A goldfish is goldfish orange, and any colour asked on scales keeps its hue.
- The subject reads: a small animal is sized to its container and swims in front of the weed; a small subject inside an opaque container is seen over its rim; lamps no longer leave white spots on the glass.
- A name that holds a place ("an aquarium on a wooden table", in five languages) becomes the two things in their places; a thing said twice is made once, with a note; a material stays on its own thing; place words are never reported as "not made".
- Action: none. Nothing in `requirements/` changed and no model, package or setting is needed.

## G:001.0734 - 2026-12-17

3D scenes that look real, follow physics and always arrive in time; chat turns that do not lose their time to a model starting.

- 3D scenes (still off by default, `scene3d.enabled: true`): glass and water are rendered with Cycles on the GPU, so a glass bowl looks like glass and its water shows, with a faint blue-green and a meniscus under the rim. A goldfish is a smooth fish with see-through fins that swims with a wave of its body. Rooms are furnished from the installed Poly Haven library (sofa, armchair, rug, lamp, plants, pictures, curtains) according to the room the request names, and the camera frames a small subject close, with the room softly blurred behind.
- Physics is checked on every frame before Blender starts. A bowl, a vase or a table never flies or moves: things rest on the floor or on what they stand on, swimmers stay in water, the contents of a container stay inside it, and nothing passes through anything. What cannot be made right is left out with a note; a scene that still breaks a rule is never rendered. A table of what each object can do drives these rules, and thousands of random, deliberately wrong scenes are checked by the tests.
- The request's own words fix what a small model gets wrong: "a fish in a bowl on a table" puts the bowl on the table even when the model forgot to say where it goes, a container written "around" its contents holds them, a motion a thing cannot do goes to what can do it, and an asked shape or material ("round", "wooden") is honoured when a model is picked from the library. Repeated or translated names no longer give false "not made" notes.
- A 3D render always fits in the time a call has: the time is estimated first and, if needed, the quality is lowered step by step (with a note); a render that turns out too slow switches to the fast renderer instead of being stopped with nothing. High quality is used only when the request asks for it. Cycles on the GPU takes about 1.7 s a frame at 1280x720 on an 8 GB laptop GPU (about 5-7 minutes for 8-10 s).
- Chat turns: the time spent waiting for a model to start or for the GPU no longer counts against the turn's 5 minutes, and it is shown as waiting. An answer that only repeats the request (a small model's echo) is withdrawn and asked again once.
- `carlegid ask` (CLI): a stream that closes before the end of the turn rejoins the running turn, or shows the answer already saved, or exits with an error; it never looks like an empty success.
- Action: none. Nothing in `requirements/` changed. For the richer 3D scenes, the optional libraries remain `python scripts/install/fetch_polyhaven.py` and `python scripts/install/fetch_3d_assets.py`.

## G:001.0733 - 2026-12-17

3D scenes: a short or incomplete answer from a small model no longer gives an empty room.

- When the model forgets things your request names ("a goldfish in a round bowl on a table in a living room"), CarlEgid adds them from your own words: the bowl, the table, the room.
- A fish, a shark or anything that swims is always put in water: in a bowl on a table indoors, in the sea outdoors. It never floats in the air.
- A small subject (a fish, a bird, a cup) is framed close, so it is clearly visible and not a speck.
- A detail the object library cannot make ("a goldfish with two tails") is no longer dropped in silence: the answer says what was made and what was not.
- The colour of one part ("a goldfish with blue fins") no longer recolours the whole object.
- Action: none. Nothing in `requirements/` changed.

## G:001.0732 - 2026-12-17

3D scenes of anything, not only the beach.

- 3D scenes (still off by default, `scene3d.enabled: true`) are no longer limited to the beach. Describe any scene: a place (room, studio, meadow, road, street, beach, underwater, space), the objects by their plain name with colour, material and size ("a small red glass vase"), where each one goes ("on the table", "in the bowl", "under", "next to", "around", "scattered"), how things move (swim, fly, walk, run, drive, orbit, follow a path, sway, fall...), the light (sun, sunset, overcast, night, window, lamp, studio) and the camera (wide, tracking, low, orbit, aerial; static, push in, orbit, follow, pan). Example: "a goldfish swimming in a round glass bowl on a wooden table in a living room".
- Objects are placed by their real size: nothing floats or goes through something else, and a fish stays inside its bowl on every frame. The camera frames the subject and follows it when it travels.
- 87 objects are built by CarlEgid itself (furniture, containers, animals, plants, vehicles, buildings, things), with real glass and water. A name it does not know becomes a simple shape, with a note.
- When the free CC0 libraries are installed, CarlEgid uses their models, skies and materials: Poly Haven (furniture, plants, props, 1004 skies, 876 materials) and Quaternius (animated fish, shark, dolphin, whale, horse, cow, sheep, dog and more, cars, farm buildings, nature). Animals move with their real swim, walk and run animations, in step with their speed. Without the libraries, everything still works with CarlEgid's own objects.
- Unchanged: real or named people and news events are refused, the people are always made up, every video carries the AI mark, Blender runs in the sandbox with the network off.
- New installers, CC0 only, every file checked against the checksum its source publishes: `scripts/install/fetch_polyhaven.py` (all of Poly Haven at 1k, about 8.3 GB) and more Quaternius packs in `scripts/install/fetch_3d_assets.py` (about 160 MB kept). See docs/SCENE3D.md.
- Action: optional, for richer 3D scenes: `python scripts/install/fetch_polyhaven.py` (about 8.3 GB) and `python scripts/install/fetch_3d_assets.py` (the Quaternius packs). Nothing in `requirements/` changed.

## G:001.0731 - 2026-12-17

A proof that a request really comes from the owner's own computer, and a fix for the backup model when the main one stalls.

- New: when CarlEgid is open to the home network (`server.lan_access`) or sits behind a proxy or tunnel (`server.trusted_proxy`), a request from this computer counts as the owner only with a proof: a key in `data/run/local_owner.key` that only your user can read. Before, a stranger whose request reached CarlEgid through a proxy running on this computer looked like the owner. Setting `server.local_owner_proof`: `auto` (the default: on only with the network or a proxy), `on` or `off`. With the network off, as on most installs, nothing changes. See docs/manual/configuration.md.
- The terminal, the command line, the Python client, the coding agents and the VS Code extension read the key by themselves. The browser gets a one-time code, valid for 60 seconds, when CarlEgid is opened with its launcher; the page trades it for a session of 30 days. A browser opened by hand asks for an account, as one from the network does.
- VS Code: "Open in browser", the board, the remote control and the chat links now open the page you asked for already signed in, with the one-time code. The companion window gets it too.
- The OpenAI-compatible API (`/v1`) now says plainly when a request from this computer lacks the local owner proof, instead of asking for a key.
- Fixed: when the main local model (for example Inkling, on llama-server) gave no answer, CarlEgid tried a lighter model but asked Ollama to unload the stalled one, which Ollama does not run. The stalled model kept the GPU and the lighter one failed with "cudaMalloc failed: out of memory". Now the stalled model's own server is stopped first.
- Tests: the 3D scenes always use the default settings, so a test never renders with the real Blender on the owner's GPU.
- Action: none. Nothing in `requirements/` changed. The new setting has a safe default; a copy open to the network should open the browser through CarlEgid's launcher (or sign in with an account).

## G:001.0730 - 2026-12-17

3D scenes from the chat, React AppliCE over several files, and a fix for a local model that could not start.

- New, off by default: 3D scenes and short videos from the chat (create_3d_scene). Ask for a beach with a rough sea, sun, clouds, gulls, runners, walkers and cyclists, and CarlEgid builds the scene in Blender with people made by MakeHuman, renders it and gives back an MP4 with the AI mark (and the 3D file if asked). The model only fills in choices (how many people, how rough the sea, time of day, which shot); the scene itself is built by tested pieces ("kits"), so a small local model does not have to write Blender code. Turn it on with `scene3d.enabled: true`. See docs/SCENE3D.md and docs/SCENE3D_ACTORS.md.
- 3D scenes run in the sandbox with the network off. They use the GPU (EEVEE) when enough memory is free after the language models are unloaded, and the CPU (Cycles, 960x540) otherwise. A frame that comes out black, which EEVEE does when the GPU memory runs out, stops the render, and the video is redone on the CPU with a note.
- Requests to show real or named people, or a news event, are refused before anything runs. The people are always made up.
- Measured on an RTX 3070 Laptop: an 8-second 1280x720 shot takes about 4 minutes; a preview is much faster.
- Image and video generation and the 3D scenes now share one way of taking the GPU (queue, exclusive use, language models unloaded first).
- React AppliCE can be split over several files, as on other assistants: `./components/Chart`, `../lib/data.js`, `./style.css`. Every file is compiled in one go when the AppliCE is saved, and a page carries only the files it uses. A wrong import is reported with the file name and the files that exist.
- Fixed: a local mixture-of-experts model (for example Inkling) could fail to start with "TypeError: '<=' not supported between instances of 'NoneType' and 'int'" when another program held the GPU. It now says clearly that the model does not fit in the free GPU memory.
- Fixed: a llama-server started by CarlEgid now stops when the engine stops, even when the engine is killed. One left behind had held 6.5 GB of the GPU for 27 hours. At start-up the engine also stops llama-servers left behind by an earlier run of this same installation (only those whose slot folder is this installation's).
- The MCP catalog's note on the Blender server says what was found: MIT on PyPI, GPL-3 in its repository.
- Action: to make 3D scenes, install Blender (5.3.1 is the tested version) and its MPFB extension (MakeHuman) with the MakeHuman system assets (CC0), then set `scene3d.enabled: true`. Optional: `python scripts/install/fetch_3d_assets.py` downloads once the CC0 Quaternius animation library (16 MB) for more natural running and walking; without it a built-in gait is used.
- Action: none for everything else. Nothing in `requirements/` changed.

## G:001.0729 - 2026-12-17

React AppliCE get lighter libraries and four more components.

- The React libraries CarlEgid ships are now minified when they are prepared (esbuild, used only at build time, never by the running app): three.js, date-fns, react-day-picker, sonner, cmdk and the others are 15-45 % smaller. A page with three.js went from 1.30 MB to 0.98 MB. Opening times did not change.
- Four more libraries, downloaded once from npm with the same checks (integrity hash, MIT licence, no install script run): react-hook-form, vaul, input-otp and react-resizable-panels.
- Four more interface components with the usual names: form (with validation messages in the page's language), drawer (from any side), input-otp (one-time codes) and resizable panels (also with the keyboard).
- An import of zod or @hookform/resolvers is refused with what to write instead (the form's own rules).
- The note given to the model when it writes a React AppliCE now names the new libraries and components.
- React pages that import none of the new libraries are unchanged, byte for byte.
- Action: none. Nothing in `requirements/` changed.

## G:001.0728 - 2026-12-16

More libraries for React AppliCE, health data kept off online models, safer remote connectors, and longer narrated videos.

- Health data: a chat that read medical or health files (Garmin included) is never sent to an online model any more. A remote chat model, an expert call and the cloud step are refused, and the message says to choose a local model. Before, CarlEgid asked first with a warning; whoever wants that back can write `medimaging.remote_calls: ask` on purpose.
- Remote MCP connectors and their sign-in (OAuth) now connect to the exact address the safety check approved, so a name that changes address between the check and the connection (DNS rebinding) cannot reach this computer or the home network. Redirects are checked again. Local connectors and certificate checks work as before.
- Explainer: a narrated video may now last up to 180 seconds (it was 120). The time allowed to record it grows with its length: a real 180-second video took about 150 seconds to record.
- Home Assistant: in a task that runs without you, a change to many devices at once is refused straight away instead of waiting for a confirmation nobody can give. The task says so, and you can ask for it in a chat.
- Documents: the reading page is back to its weight before colours existed (about 182 KB). The colour filter and the Markdown converter now arrive only at the first Edit, Save or .md download; if they cannot load, nothing is saved and the page says so.
- Documents: alignment also with Alt+Shift+L/E/R/J (next to Ctrl+Shift, which Chrome sometimes keeps for itself); the buttons show both.
- Documents: the model is told, in one line and only when it writes a document, that it may use text colour and alignment.
- React AppliCE can import three.js (3D, with OrbitControls), Chart.js, framer-motion (also as `motion/react`), date-fns, react-day-picker, sonner (notifications), embla (carousels), cmdk (command menus), clsx, tailwind-merge and class-variance-authority. They were downloaded once from npm, checked against the registry's integrity hash and licence, and are shipped with CarlEgid: a page never loads anything from the Internet, and a page carries only the libraries it imports.
- Five new interface components with the usual names: calendar, sonner (toasts), carousel, command (with its dialog) and chart. The calendar follows the page's language.
- `cn` from `@/lib/utils` now merges Tailwind classes like elsewhere (`cn("px-2", "px-4")` gives `px-4`).
- React pages that import none of the new libraries are unchanged, byte for byte.
- Licences: all MIT except class-variance-authority (Apache-2.0) and tslib inside cmdk (0BSD); the texts are in `docs/THIRD_PARTY_NOTICES.md`.
- Physics: the report rounds each value to the last digit of its uncertainty and says whether a wavelength is in air or in vacuum.
- Chemistry: the check of a Gibbs energy is now really independent. It recovers the enthalpy from the free energy at nearby temperatures, so a mix-up of kJ and J, or of degrees and kelvin, is caught.
- Action: none. Nothing in `requirements/` changed. If you had written `medimaging.remote_calls: ask` yourself, it stays as you wrote it.

## G:001.0727 - 2026-12-16

Safer backups and sandbox consent, text colours in documents, and four fixes from the review of the domain agents.

- Backups: a backup taken while a temporary chat is open no longer keeps anything of it. Every database copy in the archive loses that chat's messages and rows before it is saved, and the freed space is cleared. Ordinary chats are kept and restored as before. Backups made before this version may still hold such rows.
- Sandbox: when nothing on the computer can isolate the agent's code, "allow for this project" now remembers why (bubblewrap missing, AppArmor blocking it...) and covers only that reason. A different, later loss of isolation, or a permission given before this version, asks again.
- Documents: text colour, highlight colour and alignment (left, centre, right, justified), with menus, keyboard shortcuts and undo. Colours stay readable in the dark theme and are kept in Word, PDF, HTML and Markdown; a Word file's colours and alignment are read back. Only these few formats are allowed in the document's file: anything else is shown as text, never run.
- Voice studio: the pause buttons and the pronunciation list are loaded only for people who can generate the audio; listeners get a page about 10 % lighter.
- Physics: the audio analysis (frequencies, beats, echo) reads mp3, m4a, mp4, ogg and any other recording FFmpeg reads, not only WAV. The file is decoded in the sandbox, with no network. Without FFmpeg the error says how to convert it.
- Physics: fitting a decay model to data that grow (or the other way round) used to "converge" to absurd values with no warning. The result now says which model to use, and names the parameters the data do not fix.
- Cameras: the archive clean-up never touches the copies of a snapshot or clip shown in a chat (they are yours), and now says how many such copies stay.
- Home Assistant: after a command, covers, valves, locks and thermostats are read again for up to 3 seconds, so a garage door that is opening no longer shows as "closed -> closed". A thermostat's new target temperature is shown.
- Action: none. Nothing in `requirements/` changed.

## G:001.0726 - 2026-12-16

React AppliCE can use a ready set of interface components, as React artifacts elsewhere can.

- A React AppliCE may import 28 components with the names people know (`@/components/ui/button`, card, input, label, textarea, badge, alert, separator, progress, skeleton, checkbox, switch, slider, tabs, dialog, select, table, accordion, tooltip, scroll-area, avatar, dropdown-menu, alert-dialog, sheet, popover, radio-group, toggle, collapsible) and `cn` from `@/lib/utils`. The code is CarlEgid's own (the names follow shadcn/ui; nothing is downloaded), works with the keyboard alone, follows light and dark, and a page carries only the components it imports. A misspelt component is refused with the near names. A new Vetrina example, "Settings panel", shows them.
- React pages that import none of them are unchanged, byte for byte.
- Action: none. Nothing in `requirements/` changed.

## G:001.0725 - 2026-12-16

Word and PDF from the document page, and turned shapes, stacked charts and axis titles on slides.

- Document: the Download menu also offers Word (.docx) and PDF, made by the engine as in the AppliCE viewer (the same permissions and the AI mark); unsaved changes are saved first. Download messages now show in a small note at the bottom of the page.
- Slides: rectangles, rounded rectangles and ellipses can be turned (a round handle, Shift for 15° steps, the keys ] [ and } {, or a Rotation field); column and bar charts can be stacked or stacked to 100%; column, bar and line charts take titles on their axes. All of it is kept in PowerPoint as native rotation, stacked charts and axis titles.
- Action: none. Nothing in `requirements/` changed.

## G:001.0724 - 2026-12-16

A code snippet runs and shows its result in its own page.

- Code snippet: Preview shows HTML, SVG, Markdown and CSS in a closed frame that cannot reach the page, the network or your data (beside the code on a wide screen, below it on a phone; in the editor it follows your typing). Run executes Python and JavaScript in your browser with the runtime CarlEgid already has, the output written under the code, with Stop and the usual time and memory limits. Nothing runs until you press a button; the code for it is loaded only then. Other languages show a short note instead.
- Spreadsheet: named ranges are kept also in .ods files (checked through LibreOffice).
- Action: none. Nothing in `requirements/` changed.

## G:001.0723 - 2026-12-16

New question types and time limits in the quiz, pictures and a story mode in the timeline.

- Quiz: matching questions (drag an answer onto its item, or pick it from a list) and ordering questions (drag, the grip on touch screens, the arrow buttons or Alt+arrows); questions, answers or both in a new random order at every attempt (`shuffle:`); a time limit for the whole quiz or for each question (`time: 10m`, `time: 20s each`), with a countdown that screen readers announce, kept across a reload. A timed quiz starts with a Start screen; an answer not given in time counts as unanswered. Results, the review of mistakes and saved progress keep working.
- Timeline: a picture (with its alternative text) and a link for each event; a Story mode that shows one event at a time, large, with buttons, arrows, a swipe and Escape (full screen on a phone); export as PNG (light or dark) and as an A4 landscape PDF that never splits an event across pages.
- Action: none. Nothing in `requirements/` changed.

## G:001.0722 - 2026-12-16

The infographic is edited in its page, the animated explanation speaks, and the voice studio takes pauses and a pronunciation list.

- Infographic: its owner and editors edit it in the page: big numbers, bars, pies, donuts, lines, pictograms, steps, facts, quotes and text are added, written, reordered (also Alt+arrows), duplicated and deleted, with colour presets, undo and redo, Save, Ctrl+S and autosave. The first save keeps the infographic as infographic.json (older versions stay as they were). Readers get the same light page.
- Animated explanation: "Generate narration" has each step spoken by the voices on this computer (its caption, or a `say:` line), never a cloud service; it can be cancelled. Steps last at least as long as their words, readers can turn the voice off, and the MP4 export carries the narration (a narrated video is at most 120 seconds; without ffmpeg the export says so).
- Voice studio: pauses (`[pause 1s]`, `[pause 500ms]`, Short pause and Long pause buttons) become silence, also when one paragraph is said again; a pronunciation list ("written as" → "say as", whole word, match case) in the same form as the main pronunciation dictionary, applied before the voice speaks; a running generation can be cancelled.
- Action: none. Nothing in `requirements/` changed.

## G:001.0721 - 2026-12-16

Charts and shapes on slides, and a dashboard that filters across its charts, as in the presentation and dashboard products people know.

- Slides: charts (column, bar, line, pie, doughnut) and free shapes (rectangle, rounded rectangle, ellipse, line, arrow, with text inside), placed, moved and resized with the mouse, the keys or a finger, with a panel for the chart's data (paste from a spreadsheet works) and the shape's colours; every change can be undone. They export to PowerPoint as real, editable charts and shapes (checked also in LibreOffice), and to PDF, PNG and HTML as they look in the page. The tools load only for the owner and editors.
- Dashboard: a click on a bar, slice or point filters the other charts and tables (a chip clears it; it works with the keyboard too), titles on the x and y axes, and a Download menu on every card for its PNG and CSV.
- Action: none. Nothing in `requirements/` changed.

## G:001.0720 - 2026-12-16

The form AppliCE collects responses, like the online form products people know; forms that compute results work exactly as before.

- A form with fields and no results collects responses (or say `mode: collect`; `mode: calculator` keeps a form a calculator). Old forms with fields and no results now collect: add `mode: calculator` to keep them as they were.
- Field types: short and long text, email, number, date, checkbox, single and multiple choice, dropdown, rating (stars 1-5 or numbers up to 1-10) and file upload (PDF, pictures, audio, video; at most 10 MB a file).
- Checks: required fields, text length, number bounds and a pattern, shown under the field while you fill it and again on Submit, with the keyboard alone. The engine checks every answer again.
- After Submit: your thank-you message (`message:`), "Submit another response" (`another: no` removes it), a limit on responses (`limit:`), and at most 5 responses a minute from one person.
- Responses are kept in the AppliCE and only the owner and editors see them: a Responses tab with a summary per question, a table, delete, and a CSV download that opens correctly in Excel. Readers never receive other people's answers.
- Action: none. Nothing in `requirements/` changed.

## G:001.0719 - 2026-12-16

Everyday tools that the document, the spreadsheet, the board, the CodiCEBook and the slides were missing next to the products people know.

- Document: find and replace (Ctrl+F, Ctrl+H, match case, whole word, one or all, one undo step); pictures from the computer (button, paste, drop) with alternative text; a cleaned rich paste (headings, lists, bold, italic, links, tables; no scripts or styles, outside pictures become links and are never downloaded); a table menu (rows and columns above, below, left, right, alignment, delete); highlight (==text==); a table of contents ([TOC]) kept up to date, headings H4-H6, footnotes, a horizontal line and a page break; a download menu (.md, .html, print / PDF). A toolbar command chosen right after typing no longer lands on the wrong block.
- Spreadsheet: named ranges (name box, a panel, used in formulas, moved with inserted and deleted rows, kept in .xlsx), freeze panes from the cell menu, a compact toolbar on phones, and pivot tables (sum, count, average) written as values in a new sheet. A 20,000-row sheet loads and sorts as fast as before or faster.
- Board: a card panel (description, checklist with progress, due date, labels, comments, archive, delete), a filter bar ("/" focuses it), work-in-progress limits per column that turn red when passed, archive and restore. A click opens the card; Enter or F2 still edit it quickly.
- CodiCEBook: copy, cut, paste and merge cells (C, X, V, Shift+M), split at the cursor (Ctrl+Shift+-), select several cells (Shift+J/K, Shift+click), undo (Z), line numbers (L), hide output or code (O, Shift+O), find and replace in every cell, a key list (H) and a ⋯ menu on each cell for touch screens. Cells you did not touch stay exactly as they were.
- Slides: colour and size for one text box, a slide's background colour (the text stays readable, also in PDF, PNG, HTML and PowerPoint), a grid view to reorder slides (drag, Alt+arrows) and a laser pointer while presenting (L).
- Action: none. Nothing in `requirements/` changed.

## G:001.0718 - 2026-12-16

Six more AppliCE are edited directly in their page by their owner and editors, as in the products people know; readers still get the light page, and the editor's code loads only for those who can edit.

- Quiz: questions with one or more right answers, true or false, a short answer the player types, and flashcards; added, written, reordered, duplicated and deleted with the explanation and a live preview.
- Timeline: events added, written, duplicated and deleted in a panel beside the timeline, which redraws as you type; the date is checked while you type it.
- List: items ticked, given a status, added (Enter), deleted, moved (Alt+arrows); sections renamed, moved and added.
- Code snippet: a real code editor with line numbers, undo and redo, search, wrapping and highlighting; a click on a line number links to that line (#L10, Shift for a range).
- Form: fields and results added, written and reordered beside the live form, which computes as you type; every formula is checked as you type it, and a renamed field is renamed in every formula.
- Dashboard: the data edited as grids (paste from a spreadsheet works), charts and KPIs added, changed, reordered and deleted, filters added; the charts redraw as you type.
- All of them save with Save, Ctrl+S and autosave, with undo and redo, and a blank one opens ready to type.
- Action: none. Nothing in `requirements/` changed.

## G:001.0717 - 2026-12-16

What the concept map, the voice studio, the audio summary, the animated explanation, the project map and the infographic were missing next to the products people know.

- Concept map: edited in the page by its owner and editors. Tab adds a sub-idea, Enter an idea beside, F2 or a double click renames, Delete removes, Alt+arrows or a drag move an idea, a colour row paints it, with undo and redo; Save, Ctrl+S and autosave keep it. Everyone can find an idea (Ctrl+F) and download the whole map as SVG or PNG.
- Voice studio: the voices are shown as "Italian · female 1" (language, gender, a number), never with a person's name; the newest audio is in the export menu as WAV or MP3; "Regenerate this paragraph" says again only the paragraph you changed and keeps the rest of the audio exactly as it was.
- Audio summary: it goes on where you stopped ("Start from the beginning" goes back) and gives its subtitles as a WebVTT file.
- Animated explanation: exports an MP4 video, every step with its caption.
- Project map: a file's first lines in its details (keys, tokens and passwords masked, never an env file) and the whole map as SVG or PNG.
- Infographic: pies, donuts, line charts and pictograms, in light and dark; square (1080 × 1080) and story (1080 × 1920) PNG exports.
- Action: none. Nothing in `requirements/` changed.

## G:001.0716 - 2026-12-16

What the whiteboard, the design page and the SVG image were missing next to the products people know.

- Whiteboard: copy, cut, paste and duplicate (Ctrl+C, X, V, D and toolbar buttons; between two whiteboards through the clipboard), a Style panel with fills that read on light and dark and stroke colours and widths, arrow keys to nudge (Shift: 10 px), arrows and lines that stay attached to the shapes they join, pictures (pick, paste or drop, also in the SVG, PNG, PDF and HTML downloads; PDF is new), zoom to 100% and fit, pinch on touch screens, and a shortcuts panel (?). Dragging on a board with 1,000 items takes 0.1 ms per move instead of 22 ms.
- Design: an Inspect panel for the selection (position, size, colour, stroke, corners, opacity, font) that also edits it and copies its CSS; zoom and pan (buttons, + − 0, Ctrl+wheel, pinch, Space+drag); several elements selected at once, aligned, distributed, grouped and ungrouped (Ctrl+G, Ctrl+Shift+G), all undoable; pictures, kept in the downloads.
- SVG image: a viewer with zoom, pan and fit (buttons, keys, wheel, pinch, double-click), a background to check the drawing on (checkerboard, white or dark) and the image's size; printing and the video show the drawing alone. The drawing is cleaned exactly as before.
- Action: none. Nothing in `requirements/` changed.

## G:001.0715 - 2026-12-16

Fixes from the check of every AppliCE (second group: document, spreadsheet, slides, dashboard, form, tracker, board, timeline, CodiCEBook, code), each driven in a real browser.

- Document: a bulleted or numbered list made in the page is saved as a list (it was saved as one run-on line). Enter in a code block keeps its lines; Tab and Shift+Tab move between table cells and Tab in the last cell adds a row; typing "# ", "- ", "1. ", "> " or three backticks at the start of a line makes that block; saving keeps footnotes, raw HTML and image titles. Checklists keep their ticks in .docx, .odt, .rtf and PDF.
- Spreadsheet: Sort works on the selected range, or on the table around the selected cell, keeping its header and totals rows in place, and the formulas keep pointing at the right cells (it sorted the whole sheet and broke formulas and totals). A Sort range dialog has a header-row option and a second key. Whole columns and rows (=SUM(A:A), =SUM(2:2), Sheet!A:A) work and are kept in .xlsx and .ods; =TODAY() and =NOW() show a date; typed amounts such as "12 €", "$5", "1.234,50" become numbers with their format (in Italian "1.234" is 1234). New keys: Ctrl+Arrow, Ctrl+Shift+Arrow, Ctrl+Home/End, Ctrl+D, Ctrl+R, Shift+Space, Ctrl+Space, and a right-click menu (cut, copy, paste, insert and delete rows and columns, sort, clear).
- Board: the downloads (.csv, .md, .json, .html) contain the cards as they are now, moved and added ones included; columns can be added, renamed, moved and deleted (with a question when they hold cards, and Undo).
- Timeline: it opens showing all its events (it showed 2 of 13), Fit shows the whole span, dates are in your language, and the arrow keys update the details.
- CodiCEBook: the export as a script runs (magics such as %matplotlib and !ls are commented out, as Jupytext does); in Italian a stored output is labelled "Output memorizzato [n]".
- Slides: Markdown tables are real tables in .pptx and .odp; images are shown whole (a "Fill the frame" option crops them); the toolbar no longer pushes Save onto a line of its own.
- Dashboard: tables follow the filters like the charts; the grid has no holes; numbers are right-aligned with your separators, decimals and unit; tooltips work with a tap and the keyboard.
- Form: "Not a number" is shown under the field, also on a phone. List: Done is green, To verify amber. Code: its buttons are translated.
- Readability: buttons with white text on the accent colour, code colours and board labels reach the WCAG AA contrast in light and dark themes (the light accent is a shade darker).
- Action: none. Nothing in `requirements/` changed.

## G:001.0714 - 2026-12-16

Fixes from a check of every AppliCE, each driven in a real browser with mouse and keyboard (first group: audio, design, whiteboard, concept map, Mermaid, infographic, explainer, voice, React).

- Audio summaries and voice recordings can be moved through again: +10 s, chapters, a click on a sentence or on the waveform no longer jump back to 0:00. An AppliCE's files now answer a request for part of the file (byte ranges), as audio and video players expect.
- Design: a double-click edits a text again, and Undo / Redo (Ctrl+Z, Ctrl+Shift+Z, Ctrl+Y and two new buttons, 100 steps) covers moving, resizing, text, deleting, adding, colours and order. The SVG and PNG exports use the same font as the page.
- Whiteboard: a click with the Text or Sticky-note tool opens an editor that keeps the keyboard (letters no longer switch tools), and an empty text or note left behind is dropped instead of coming back with Undo.
- Downloads inside a preview: an example shown large in the Showcase can download its files. Where a preview cannot download (another account's page, a shared link), the page says "Download is not available in this preview: open the AppliCE on its own page" instead of claiming "Downloaded", and keeps the unsaved mark; the audio summary's download link never replaces the page.
- Concept map: Fit to screen (button or key 0) shows every idea, also on a phone.
- Mermaid: the SVG downloaded from the page opens correctly in other programs (light colours, text labels), a PNG download is new, and the diagram can be zoomed, moved and fitted (+, −, 0).
- Infographic: the PDF is A4, and the video export plays the whole page instead of 1.75 s.
- Showcase descriptions that match their pages (the project map opens a file's details; the voice example names no one and says to press Generate).
- Smaller fixes: the voice studio says when there are no voices yet; an explainer step with no caption shows what it draws; a React component written on one line is no longer refused for a missing default export.
- Action: none. Nothing in `requirements/` changed.

## G:001.0713 - 2026-12-16

- Safety check before a skill is installed or imported. CarlEgid reads every file of the skill, without running any, and lists what it finds, each point with its file, line and the exact text: "Serious" for text that gives orders to the assistant, characters you cannot see, and code that downloads and runs code, runs hidden (decoded) code, reads keys, passwords or browser data, makes itself start again later, asks for administrator rights, deletes outside its folder or sends secrets over the network; "To know" for code that uses the network, runs other programs, evaluates code built while it runs or reads environment variables, a comment the page hides but the model reads, and a file that is not text. With findings, the button becomes "Accept and install" (or "Accept and import") and works only after you tick "I have read these points and I accept this skill and its code"; Refuse writes nothing. The engine enforces it too: a skill with findings is written only with the fingerprint of the exact files you read. Checked on the 20 skills of Anthropic's repository: 10 have no point, the others only points to know, except one (claude-api) with three sentences to read.
- In Italian, skills are called "Skill" (the Agent Skills name), no longer "Abilità": the sidebar and the page say "Skills", the sentences "la skill" / "le skill".
- Import a skill now says where published skills are, with a button that opens Official repositories and loads them. After an install the row says "Already installed" and the skill is in the Installed tab at once; skills you already have are marked the same way.
- A published skill whose folder name differs from its name (Anthropic's template-skill, in a folder named template) is installed in a folder named as the skill, its files unchanged, instead of being refused.
- A new CodiCEBook asks for its name the first time you press Save (or Ctrl+S): the name of its first heading is offered, the dialog shows the file name the export will use, and the CodiCEBook takes that name in the list and in its page. Cancel keeps it unnamed and asks again at the next Save; the automatic save never asks. The dialog also says that Python, Julia and R notebooks are all .ipynb files, with the language written inside the file.
- Action: none. Nothing in `requirements/` changed.

## G:001.0712 - 2026-12-16

- Skills > Official repositories loads again. One skill of Anthropic's repository has a SKILL.md longer than the 64 KB a listed file may have, and that one file made the whole catalog fail. The catalog now asks GitHub only for the beginning of each SKILL.md (where the name, description and licence are), and a single skill that cannot be read is listed by its folder name instead of hiding the others. A refusal of GitHub (its limit for requests) still stops the source, with the time to try again. Checked against the real repository: 20 skills listed, none missing.
- Action: none. Nothing in `requirements/` changed.

## G:001.0711 - 2026-12-15

- Skills follow the open Agent Skills standard (the SKILL.md format of Anthropic's tools), so skills made elsewhere work in CarlEgid and skills made here work elsewhere. A strict check covers the name (1-64 lowercase letters, digits and hyphens, equal to its folder), the description (what it does and when to use it, at most 1024 characters), the optional fields and the files the skill refers to. Skills you create, import or export must pass it; skills you already have keep working and only show suggestions.
- A new Skills entry in the left menu. The Installed tab lists every skill CarlEgid can use (learned, your folders in ~/.agents, ~/.claude and the project, plugins, built-ins) with its source and whether it follows the standard, an instant search, and Open, New skill, Import and Export.
- New skill: choose where to save it (default ~/.agents/skills, shared by the tools that read skills), a name checked as you type, a body from a template, optional references and scripts, a live check and a view of what the model sees; an existing skill is never overwritten. From chat, the built-in skill-creator does the same when you ask for a skill: it asks what the skill is for, drafts it, checks it, proposes test prompts and refines the description.
- Import a skill folder or a .skill / .zip archive from your computer: checked strictly, its scripts never run, archives with links or paths outside the folder refused, a name already taken refused unless you pick a new one. Any skill exports as a standard archive.
- The Official repositories tab lists the skills published in anthropics/skills (other repositories in the setting `agent.skill_catalog_sources`) with each skill's licence; some, such as the Word, PDF, PowerPoint and Excel skills, are source-available and not open source, and the page says so. Nothing is fetched until you press Load (then a 24-hour cache); Install shows the files, size and licence first, downloads only that skill from GitHub, checks every file and saves it through the same strict import. Nothing personal is sent.
- Test and improve a skill (Skills page, a skill's "Test and improve"), at parity with Anthropic's skill-creator. Test cases live in the skill's evals/ folder in the shared layout (a realistic request plus the checks its result must pass: a file exists, contains a text, matches a pattern, a JSON value, a script's exit code in a sandbox, or a statement the model grades quoting its evidence; an older evals/evals.json is read). CarlEgid runs every case with the skill and without it (or old against new), up to five times, in fresh sub-agents on your computer, as a background job you start and can cancel; a chat you open meanwhile always goes first. The review shows the outputs side by side, each grade with its evidence, pass rate, time and tokens with their spread and the difference the skill makes; you write notes, a blind judge can compare two versions, and the model drafts an improved skill that is saved only when you click Apply (the old version is kept). The Trigger tab measures whether CarlEgid would really offer the skill for a request, with the same search a chat turn uses (no model call per request), and improves the description from about 20 example requests, keeping the one that scores highest on requests held out from it. The finished skill downloads as a standard .skill archive, without its test cases or hidden files. Results stay in the data folder and in backups; `agent.skill_evals` switches it off.
- Ordinary chat turns are unchanged and no new tool joins the default set.
- Action: none. Nothing in `requirements/` changed.

## G:001.0710 - 2026-12-15

- CodiCEBook interactive widgets (off by default: `interface.notebook_widgets`, with `interface.notebook_kernel`): sliders, number and text boxes, checkboxes, toggles, dropdowns, radio buttons, buttons, labels, progress bars, images, boxes and Output work with a running Python kernel, and `interact` too. CarlEgid draws them itself in the theme's colours; a widget from another library (plotly, ipyleaflet, bqplot...) is named instead of left blank. The widget state is saved in the .ipynb the way Jupyter writes it, and a reopened notebook shows it as stored until its cell runs again. R htmlwidgets that carry everything they need are drawn; one that needs a file from the internet says so and loads nothing.
- CarlEgid can write an interface mod from a chat request (with interface mods on, `interface.mods`): ask for "a green high-contrast theme" or "a panel with today's to-dos" and it prepares the mod as a draft, switched off, with a preview and an Enable button in the chat and in Settings > Mods. Nothing changes until you click Enable, an existing mod is never replaced, and a mod aimed at the chat bar is refused. The new tool `mod_create` is offered only when a request is about themes, panels or mods.
- Every CodiCEBook has its own "Run cells" switch in its header, off by default: while it is off nothing is loaded for that notebook (no Python, Julia or R kernel, no browser kernel, no widgets) and the run buttons say to turn it on first. Turning it on is your permission for that notebook (no separate dialog any more); turning it off while a kernel runs closes it at once and frees its memory (its variables are lost, and the page says so). A notebook you had already allowed keeps running as before. The settings stay as the main switches.
- A program asked in a CodiCEBook's chat now goes into its cells: the chat sees the notebook as numbered cells and changes one cell at a time (replace, add, delete; Python with a syntax error is refused), with a short rule: the notebook has no desktop window, so no tkinter or Qt windows, buttons with widgets, charts with matplotlib. If the model keeps running scripts in its workspace instead, it is reminded at the third try and stopped at the sixth. A cell that tries to open a window gets one plain line under its error saying what to use instead, and charts always appear under the cell.
- A cell's "Ask CarlEgid" menu no longer closes by itself when the click scrolls the cell into view.
- Action: to use the widgets, ipywidgets must be in CarlEgid's own widgets folder (never in a shared environment): `~/miniforge3/envs/chatbot_agent/bin/python -m pip install --no-deps --only-binary=:all: --target ~/.local/share/carlegid/notebook-widgets ipywidgets==8.1.9` (the folder is the setting `interface.notebook_widgets_path`), then set `interface.notebook_widgets: true` with `interface.notebook_kernel: true`. To let CarlEgid draft mods, `interface.mods: true`. Nothing in `requirements/` changed.

## G:001.0709 - 2026-12-15

- CodiCEBook runs Julia and R cells too (off by default: `interface.notebook_julia_r`, on top of `interface.notebook_kernel`). The notebook's language picks the kernel (IJulia for Julia, IRkernel for R), started by CarlEgid itself from the paths in Settings, with the same rules as Python: your permission for each notebook, never started on open, the network closed unless you open it to that notebook, the same memory and time limits, no secrets, Stop, Restart and idle kernels closed. Destructive Julia and R code (deleting or overwriting files, shell commands, killing processes) asks first. The header names the engine, e.g. "Julia 1.12.6 · IJulia 1.34.5"; the run records keep the language and its version. A missing Julia, R, IJulia or IRkernel is named with how to install it. Known limit: a tight loop inside a Julia function that never allocates does not see Stop; it ends at the time limit or with Restart, and the page says so after 3 seconds.
- A CodiCEBook can run its Python cells in your browser instead of on this computer (off by default: `interface.notebook_browser_kernel`). It uses the local copy of Pyodide, with no network, keeps variables from cell to cell, and runs only when you click Run. The header always says where the cells run: "This computer" or "In the browser (Pyodide)". A package the browser does not have is named clearly, and nothing is downloaded. Runs made in the browser go into the notebook's run records and "Where this came from", marked as run in the browser.
- The React examples of the Vetrina (Capitals flashcards, Focus timer) now follow the light and dark theme, and a new React AppliCE is asked to use the same theme colours.
- Action: to run Julia and R cells, Julia with the IJulia package and R with the IRkernel package must be installed (by default CarlEgid looks for IJulia in `~/.local/share/carlegid/julia-kernel` and IRkernel in `~/.local/share/carlegid/r-library`; the paths are in Settings), then set `interface.notebook_julia_r: true` with `interface.notebook_kernel: true`. To try the browser kernel set `interface.notebook_browser_kernel: true`; it needs the local Pyodide copy (`python scripts/install/fetch_pyodide.py`, only if it was never fetched) and the Run panel on (`interface.artifact_run`). Nothing in `requirements/` changed.

## G:001.0708 - 2026-12-15

- CodiCEBook provenance (with the kernel switch, off by default): every cell run is recorded with its code, when and where it ran (the sandbox, Python and the package versions), the files it read and wrote with their hashes, and a hash of its outputs, in a "Where this came from" panel (at most `interface.notebook_run_records`, 200 per notebook; 0 turns it off). Outputs that come only from the saved file stay marked "stored in the file".
- The "rerun after" marks of a CodiCEBook now come from the real dependency graph of its runs. "Run what depends on this" and "Redo this" first say which cells would run and run nothing until you click; "Redo this" also names what changed in the environment and in the input files since the recorded run. The MCP `notebook_runs` tool returns the run records.
- CodiCEBook packages, off by default (`interface.notebook_environments`): a notebook declares its Python packages; after your single, recorded approval CarlEgid builds that notebook its own environment once, and the kernel runs there. CarlEgid's own environment is never installed into. A cell's `!pip install` / `%pip install` is no longer run: the cell stops and names the packages, so you can declare them. Julia and R manifests are now watched for dependency changes.
- App window capture, off by default (`agent.desktop_app_capture`): CarlEgid can attach one window you name, alone, with the text its program exposes (Linux accessibility). That text is treated as another program's data, never as an instruction, and what cannot be captured is said (on Wayland: no window picture, only its text). With `agent.desktop_background_input` also on, it can click and type inside that window without moving your pointer or taking the focus; an action that would need them is refused, and the usual confirmations apply. Settings shows what this computer offers; macOS and Windows say "not verified on this system".
- Interface mods (still off by default, `interface.mods`) can add a status segment: a short line in the top bar built from a fixed list of values (model, context tokens and percentage, time, date, git branch, running agents, to-do count), at most 3 at once, previewed before you enable it; the chat bar never moves or changes.
- Fixes from the review of the domain agents: Home Assistant names the locks, heaters and gates an automation acts on in its confirmation; news feeds with entities like `&nbsp;` are read again, items with an unreadable date stay out of "the last N hours", "Partita IVA" news is filed under economy and strike dates are read in more formats; a name the vision model writes into a camera description becomes "a person"; close calendar events come in one notification; geography refuses angles like 200N and computes Moran's I on true polygon centroids; a gear pair accepts power with speed; Fiji is found in ~/.local/opt; several writing tools give a clear error instead of crashing.
- A new live check (slow test) opens every example of the Vetrina, which between them cover every AppliCE kind, in the viewer in the light and the dark theme on a staging copy: each shows its content with no error and nothing leaving the computer. All 26 examples pass.
- Action: to try a feature that is off, switch it on in `config/settings.local.yaml` and restart CarlEgid. CodiCEBook packages download from PyPI only after you approve a notebook's list; reading app text needs PyGObject with AT-SPI (already present in most Linux desktops), never installed by CarlEgid. Nothing in `requirements/` changed.

## G:001.0707 - 2026-12-15

- Batches for API clients, off by default (`integrations.openai_api.batches`): `/v1/batches` takes many requests for a local model at once and runs them one at a time below every chat turn, kept across restarts; a request that already has its result never runs again. Finished results can be read while the batch is still running, and a batch can be cancelled keeping what is done. Each account sees only its own batches.
- Signed webhook events for the API, off by default (`integrations.openai_api.event_webhooks`, needs `webhooks.enabled`): when a batch or a background response ends, the chosen webhook endpoints get a signed event with its status and id only. A failed delivery is retried a few times, also after a restart, and never runs the model again.
- Python sessions for API clients, off by default (`integrations.openai_api.python_sessions`): a `code_interpreter` tool in `/v1/responses` lets a local model run Python in a sandboxed session of the caller's account, with the same limits as the chat's Python session (time per call, memory, idle shutdown), no network, uploaded files and downloadable result files. It runs only where the sandbox really isolates it, a session unused for 20 minutes is removed, and another account never sees its files.
- Responses on a WebSocket, off by default (`integrations.openai_api.responses_websocket`): an API client can run several responses on one connection, reconnect and pick up where it left off without anything running twice, cancel one while the others go on, and steer a CarlEgid agent turn, with an acknowledgement when the turn took the message in. Every stream belongs to the account and key that started it, browser pages are refused, and every queue is bounded. The HTTP `/v1/responses` route is unchanged.
- The assistant inside a CodiCEBook, off by default (`interface.notebook_assistant`, with the kernel switch): Ctrl+Space shows the names the running kernel really holds and, under a separate violet heading marked "invented, not checked", a suggestion from the local completion model. A cell's menu puts Explain, Refactor, Write tests, Find bugs or "Fix this error" into the chat's message box without sending anything.
- CodiCEBooks over MCP, off by default (`integrations.mcp_serve.codicebook`): MCP clients can list, read, edit and run notebooks with the same rules as the page; running needs the kernel switch and your permission for that notebook, each change or run asks you every time, and a cell the safety guard flags stops the run.
- Long project runs, off by default (`agent.project_long_runs`): a project run by several agents can work toward its goal for up to 24 hours (4 by default, `agent.project_long_run_hours`). After every step it saves the goal, the evidence, the budget left and what is waiting for you; the agents board shows Pause, Resume and Cancel. After a restart it checks the folder and the account again before going on, never repeats a finished task, and a task that may have acted outside its copy waits for you as "needs reconciliation".
- Action: to try a feature that is off, switch it on in `config/settings.local.yaml` and restart CarlEgid. The API Python sessions need bubblewrap or a container backend; the notebook assistant needs a fill-in-the-middle model already installed (CarlEgid never downloads one by itself). Nothing in `requirements/` changed.

## G:001.0706 - 2026-12-15

- Review with adversarial verification, off by default (`agent.review_adversarial`): each finding of a review is handed to several verifiers asked to refute it, and only the findings that survive the vote are reported. A night review of the listed projects (`agent.deep_review`) uses it while the machine is idle.
- Merge rules per repository, off by default (`integrations.forge_watch.auto_merge`): a `.carlegid/approvals.yml` in the repository says which pull requests may be merged after the watcher's review (paths, size, kinds of files, checks).
- VS Code: after a function's signature changes, a key jumps to the next caller left to update (off by default in the extension, `carlegid.completion.nextEdit`).
- Installable apps: the app's shortcuts (New chat, To do for you, Showcase) in the browser's language; a share target, off by default (`interface.share_target`): a link, text or file shared from the phone lands in a card above a new chat, never sent by itself; "Install as an app" on an AppliCE, off by default (`interface.applice_install`), with a saved copy that says its date when offline.
- The same chat on the phone, off by default (`integrations.telegram.continue_on_phone`): "Continue on the phone" in the chat menu binds the open chat to the paired Telegram chat, so the conversation goes on there and comes back.
- A video at a chosen resolution (480p to 4K), from the chat (`resize_video`, approved by the owner) and from Media Studio > Video > Resolution; the original is never touched, and an upscale says that no detail is added.
- Hooks: three more events (after a compaction, when a helper agent starts, before a model request), off by default (`agent.hook_extra_events`), and hooks that call a tool of a connected MCP server (`agent.hook_mcp_handler`), each asked through the tool's own permissions.
- Defensive inspection of your own programs and apps (`inspect_binary`, approved by the owner): headers, sections, libraries, strings, an Android app's permissions and JavaScript source maps, read only, offline and in the sandbox; the file is never run and nothing is decompiled.
- Tour of a change, off by default (`agent.delivery_tour`): the delivery report of a coding turn groups the changed files by what depends on what, and each step opens only its own changes and lists the tests that cover them, in the browser, in VS Code and in the terminal (`carlegid delivery tour`).
- Browser extension: "Annotate an element", off by default (in the extension's options and `integrations.browser_extension.annotations`): pick an element of the page, write a comment, and CarlEgid receives it with a short description of the element, always treated as untrusted page text.
- Groundwork for tools a website offers to assistants (WebMCP), off by default (`browser_agent.webmcp`) and not yet used by the browser agent: read only on request, tied to their page, refused after any navigation and checked by the usual permissions.
- The OpenAI-compatible `/v1/responses` can keep responses, off by default (`integrations.openai_api.stored_responses`): with `"store": true` a response gets a private id, can be read back and continued with `previous_response_id`; with `"background": true` it runs in the background and can be polled or cancelled; a repeated request with the same Idempotency-Key gets the first answer back. Stored responses belong to the account and key that made them, and are deleted after 30 days (at most 200 per account). With the switch off, `/v1/responses` and Codex CLI work exactly as before.
- An API client can ask how long its prompt cache should stay reusable (`prompt_cache_retention`, off by default: `integrations.openai_api.prompt_cache_retention`). CarlEgid accepts only what the engine serving the request can really keep (Ollama up to its keep_alive, llama-server and the agent in memory only) and refuses anything else with an error that lists what is possible; the retention is reported apart from the measured cache hits, and the model stays loaded exactly as before.
- API context compaction, off by default (`integrations.openai_api.compaction`): `POST /v1/responses/compact` turns a long conversation into one signed item; put at the start of the next request, it continues from the summary, keeping the last request and the tool calls still waiting. The item works only for the account, model and tools it was made for, and for 7 days; a changed, foreign or expired item is refused.
- Document collections as OpenAI-style vector stores, off by default (`integrations.openai_api.vector_stores`): an API client creates one, adds files, sees when each is indexed and searches it, with file, place and score in every answer; the collection's sharing is checked on every call, so a reader removed from its group loses access at once. Local document search is unchanged.
- Direct audio input, off by default (`audio.native_input`): a model you list yourself as audio-capable hears an attached recording (wav, mp3, flac, ogg/opus, m4a) instead of reading a transcript, after a check of type, length and size; every other model keeps the transcription path. Under each recording the chat says how the model got it ("Heard directly by the model" or "Via transcription"), and a recording never leaves this computer unless you allow it (`audio.native_input_cloud`).
- A closer look at a video: after the first timeline, `analyze_video` can examine a short stretch (for example seconds 7 to 9), checking every frame for picture changes, describing them and transcribing what is said, each with its time to the hundredth of a second, so a one-frame event the first pass missed is found. At most 20 seconds and 7 model calls per look (`video.inspect_max_s`, `video.inspect_max_calls`); without a stretch, video analysis works exactly as before.
- Interface mods, off by default (`interface.mods`), in Settings > Mods, kept in your account's folder. Themes: a theme can only change the existing colours and sizes, its text must stay readable (contrast at least 4.5:1), one theme is on at a time, each shows a preview before you enable it, and removing one sends it to the Trash. A theme never changes the chat bar. Panels: a small page beside the chat, sealed off like an AppliCE, that can only read your open to-do list if it asks for it (up to four at once; hidden on screens narrower than 900 px). Your own "/" commands: each sends a prompt you wrote, filled in with today's date, the interface language and the text after the command; a name already used by a built-in command is refused. The message box keeps its look and size with a panel open; the chat column beside it gets narrower.
- Code mode can run a script as a small program, off by default (`agent.code_mode_programs`, with `agent.code_mode`): the script first names the tools it will use and any other call is refused before anything runs; up to 4 calls at once; only what it prints goes back to the model; it stops cleanly when its time runs out (15 minutes, not counting an open permission dialog), and two calls that write the same thing run one after the other. Every call still goes through the normal permission checks.
- Action: optional, for `inspect_binary`: `sudo apt install binutils` (readelf, objdump, strings) and `apktool` for Android apps; without them the tool names the missing program. Nothing in `requirements/` changed.
- Action: to try "Annotate an element", switch it on in the extension's options and in `integrations.browser_extension.annotations`, then reload the extension.
- Action: to try a feature that is off, switch it on in `config/settings.local.yaml` and restart CarlEgid; `audio.native_input` also needs an audio-capable llama.cpp model listed in `audio.native_input_models`.

## G:001.0705 - 2026-12-15

- New in CodiCEBook (the cells still run only once you switch them on, `interface.notebook_kernel`):
  - completion while you type comes from the Python that is running (your variables, the functions of the libraries
    you loaded), with the language's words when nothing runs;
  - a notebook can use the network only after you allow it for that notebook; it stays closed otherwise;
  - you can give a notebook one folder to read (never to change);
  - a cell that ends while no page is open is written into the notebook as a new version, so no result is lost;
  - backups keep the notebooks' files up to 100 MB each (`interface.notebook_backup_max_mb`); larger ones are listed
    by name.
- New: readable charts. Dashboards and infographics check contrast and colours that people with weak colour vision
  can tell apart; the light theme's chart colours 3 to 6 are darker. A new `chart_check` tool does the same check
  on request.
- New: a PDF toolkit (`pdf_ops`, `pdf_info`): merge, split, rotate, watermark, password, fill forms, read the pages
  and fields, and make a scanned PDF searchable.
- New: "Copy table" on a table of an answer copies it for Excel, LibreOffice or Word (with its columns) and as
  plain text.
- New: "Make a copy" on a chat shared with you by a link: it becomes your own chat, which you can continue. The
  shared chat is not changed.
- New: a skill from a demonstration in the browser pane. While a recording runs, what you click and type in the pane
  becomes steps of the skill, named by the element ("the button «Accedi»"); what you type is never kept, only a
  placeholder, and a password field is marked secret.
- New: "Listen with the transcript" at the end of a recording plays it with the transcript lit word by word; a click
  on a word plays from there, at the speed you choose. Recordings made before this version are lit chunk by chunk.
- New: a question about a web page is answered by a small separate model when one fits beside the chat's model, so
  the chat does not have to re-read its whole conversation afterwards; when none fits, the chat's model reads it as
  before and the answer says why. Long pages are cut to the parts about the question; PDFs and plain-text pages can
  be asked questions too. A page opened again within 15 minutes comes from memory, unless its site says it changes
  more often.
- New, off by default: your memories as plain Markdown files you can edit in any editor (`memory.memory_files`).
  Each memory is a file in your account's `memory_files/` folder and `MEMORY.md` lists them. A changed file is used
  from your next message, a new file becomes a memory, and a deleted file makes CarlEgid ask once, in the memory
  panel, whether to delete the memory too. Deleting an account also deletes its memory files.
- New, off by default: an action-risk check for the Auto mode (`agent.action_risk`). It lets through only reversible
  changes inside the project, asks about anything irreversible, outward-facing, touching passwords or keys or done in
  bulk, and refuses administrator rights, wiping system folders, sending keys off the computer and running downloaded
  scripts. Every decision is written in the action log. A small local model (`agent.action_risk_reviewer`, empty by
  default) can review the requests no rule decides; it can never widen a permission or skip a required confirmation.
- New: a built-in guide for building apps on CarlEgid. When you ask for a program that uses CarlEgid's API or its MCP
  server, the agent gets the addresses, the sign-in rules and working Python and JavaScript examples, with the models
  installed on this computer and their context lengths. It is loaded only when a request is about it and shows in
  Settings > Skills as "Built into CarlEgid (read-only)"; nothing about your computer is saved in it.
- New switches, all off: `web.page_reader_cpu` (read pages on the processor when the graphics card is full),
  `web.save_binary` (keep a file that is not a page in the chat's files, up to 100 MB), `memory.memory_files`,
  `agent.action_risk`.
- Action: optional, for searchable scanned PDFs: install `tesseract-ocr` (with the language packs you need) and
  `poppler-utils` from your system's packages. Nothing in `requirements/` changed.
- Action: optional, to try memory files: set `memory: memory_files: true` in `config/settings.local.yaml` and restart
  CarlEgid; the first time every memory is written to the folder. The database does not change, so going back to
  the previous version is safe.

## G:001.0704 - 2026-12-15

- New, switched OFF until you try it: CodiCEBook can run its Python cells on this computer (phase 2).
  - Only the owner, only on a notebook the owner allows (once, from the notebook), never on opening: a cell runs when you
    press Run (Shift+Enter, Ctrl+Enter, Run all above). The first result arrives in under a second; output streams
    live under the cell; a long table shows its first rows with "Show more"; a picture over 1 MB is kept beside
    the file, smaller ones inside it.
  - Stop gives control back in a quarter of a second and keeps the variables; Restart and Shut down ask a second
    click because the variables are lost.
  - The same protections as Python in the chat: no network, no passwords or keys visible, memory and time limits,
    only the notebook's own folder writable, and a question before a destructive command.
  - One notebook at a time keeps a Python engine on (memory is limited); an idle one closes by itself after 30
    minutes. The header always says where the code runs.
  - When a cell runs again, the cells that use its results are marked "depends on cell N, which ran again", and
    results from an earlier session say so. Nothing is ever re-run by itself.
  - Switch: `interface.notebook_kernel` (off). Reading and editing notebooks (`interface.notebook`) stays on.
- New: a deeper web search. When a fact is rare or recent, CarlEgid can search the question as written, its key
  words and its names in quotes at the same time (and the news, for something recent), then merge the pages: each
  result says how many of the searches found it, so a page found only once is shown as a single source. Ordinary
  searches are unchanged.
- Fixed: CodiCEBook and AppliCE are always spelled exactly so in titles and descriptions, also in the ones saved
  before (a new blank notebook was called "Codicebook senza titolo").
- Changed: every plan document now lives in `docs/documenti_di_piano/`; the interface audit of 2026-11-27 is closed
  and its working file removed.
- Action: none to install. To try the cells, set `interface.notebook_kernel: true` in `config/settings.local.yaml`
  and restart; `agent.python_executable` must point to an environment with `ipykernel` and `jupyter_client` (the
  agent environment has them), and `bubblewrap` must be installed (it already is when Python runs in the chat).
- Action: none for data. The folder `data/codicebook/` is created the first time a notebook runs, and it is in the
  backups.

## G:001.0703 - 2026-12-15

- New: reminders without a time. Write "ricordami ogni tanto che ...", "ricordami di ..." or "remind me now and then
  to ..." (also in French, Spanish, German, Portuguese and Dutch) and CarlEgid saves it at once in "To do for you",
  before it answers, so its "I will remind you" is always true.
  - It shows it again by itself, as a "Reminder" card under one of its answers, with Done / Snooze / Dismiss:
    every 6 hours at most (`memory.user_action_remind_hours`), or every day / every week when the message says so.
  - If you do not write for a day, one notification arrives instead (bell and phone), at most once a day.
  - It stops when you mark it done or dismiss it. A reminder with a time ("ricordamelo alle 17", "domani") stays a
    timed callback as before. "Ricordati che ..." is still a memory, not a reminder.
  - A temporary chat keeps nothing: CarlEgid says so instead of promising. A scheduled turn never shows a reminder.
- Fixed: the code check (`ruff check engine`) read the example CodiCEBook notebook as Python and failed; notebooks are
  now left out of it.

## G:001.0702 - 2026-12-14

- New AppliCE: CodiCEBook, a notebook of code, text and results, in the Vetrina with the "New" mark and an example
  ("Growth of a culture"). It is a plain `.ipynb` file: it opens unchanged in Jupyter, VS Code and Colab, and a
  notebook saved without changes keeps the same bytes.
  - It shows code cells with colours, text with formulas (KaTeX, local), tables and pictures, in light and dark.
  - You can import your own `.ipynb` files (up to 12 MB), export them (`.ipynb`, a `# %%` script, a page), keep
    versions, share them and comment on a single cell. The owner and the editors can edit; the others read and
    comment.
  - Cells are edited with CodeMirror 6 (Python, IPython magics, Julia, R, shell), with word completion. Ctrl+S, the
    Save button or a save every 20 seconds makes a new version.
  - It runs nothing yet. The header always says "Not running", and the results stored in a file are labelled as
    what the file holds: CarlEgid has not run or checked them. When you change a cell, its old result is marked as
    out of date. Running code on this computer comes in a later version, only with your permission.
  - Switch: `interface.notebook` (on). Set it to `false` to hide the kind.
- Action: none to install. The CodeMirror 6 editor ships as a file built from pinned packages
  (`engine/assistant/artifacts/kinds/vendor/VENDOR.md` gives its sha256); `scripts/dev/vendor_codemirror/build.sh`
  rebuilds it (needs Node, npm and the network) for whoever wants to check it.

## G:001.0701 - 2026-12-14

- Telegram, four more features, each off until a live check on the phone:
  - `integrations.telegram.voice_replies`: when you send a voice note, or write /voice, the text answer is followed
    by a voice note. The voice is CarlEgid's own local speech, one neutral voice, always marked as AI-generated in
    the file and in its caption; the text always arrives too.
  - `integrations.telegram.command_menu`: CarlEgid's commands appear in Telegram's menu in your language, only in
    your chat with the bot, and the follow-up suggestions of an answer become one-tap buttons.
  - `integrations.telegram.reactions_feedback`: a 👍 or 👎 reaction on an answer counts as the same thumbs up or down
    as on the PC, with no message back.
  - `integrations.telegram.attentive_notices`: agent tasks started from the phone stay quiet while they run (except
    for approvals) and end with one message: the result, the time taken, the link to their topic and a Continue
    button. With `integrations.telegram.quiet_hours` set (for example "22:30-07:00"), their notices wait and arrive
    as one digest when the quiet hours end.
- New, off until its trial on the GPU (`interface.artifact_answer_first`): when CarlEgid makes an AppliCE, it can
  answer at once with a short message saying what it is making, then build the AppliCE and show its card when it is
  ready. You can keep writing meanwhile, and a change you ask for goes into that AppliCE. The short message never
  adds names, numbers or quotes that are not in your request, and about the news it says only what it will make.
- Fixed: with AppliCE proposed by CarlEgid by itself (on since 0693), a request for a timetable could be pushed into a
  spreadsheet AppliCE filled with placeholders, even after CarlEgid answered honestly that it does not have the
  times. A request about trains, flights, buses, ferries, timetables, fares or
  tickets is never proposed as an AppliCE now: its values come from a search or not at all.
- Fixed: a request that also asks for a picture, a song, a video or a voice ("make a picture, a song and a report") is
  no longer turned into an AppliCE by CarlEgid by itself, which left out the tools that make the picture and the
  song.
- The test suite no longer fills the memory: each test engine no longer freezes the memory it used, and one Telegram
  test no longer loops forever (on 2026-12-14 a full run reached 48 GB and was stopped by the system).

## G:001.0700 - 2026-12-14

- Readable text in every React AppliCE: a page that put text on a fixed light box was unreadable in the dark theme
  (light text on a light background). Now the page itself measures the contrast of every text against the background
  behind it and, where it does not read, gives it a dark or light colour that does. It measures again when you change
  the theme, and it leaves charts and colours that already read well alone.
- Three new kinds of AppliCE, each with an example in the Showcase:
  - project map: the modules of a code folder on this computer and how they import each other, read by CarlEgid's
    own code and never guessed; very large projects are capped, and the map says what it left out;
  - audio summary: a summary of your sources read aloud by one neutral AI voice, with chapters, speed control and a
    transcript that follows the voice; the audio always carries the AI mark and the player says "AI-generated voice";
    about the news it says only what the headlines say;
  - animated explanation: a concept explained step by step with shapes and arrows that you can play, pause and
    scrub; it never animates news or real events.
- Telegram: AppliCE inside the chat, off until a live check on the phone (`integrations.telegram.applice_widgets`).
  A form or calculator, a quiz, a list, a timeline or a board that CarlEgid makes arrives as a small interactive
  widget, with the AI notice under it; `/applice` sends the chat's last one. A bigger AppliCE, or another kind,
  arrives as a picture marked as AI-made, with "open CarlEgid to see it".
- The disclaimer now says plainly that a messaging channel such as Telegram carries through its servers what
  CarlEgid sends there, including chat titles with topics and the content of your AppliCE with widgets.
- Faster start: the kinds of AppliCE are loaded the first time they are used, not at start-up (50 fewer modules
  loaded at start than this morning, with seven more kinds).
- Action: only if you turn `integrations.telegram.applice_widgets` on: the picture of a big AppliCE needs Google
  Chrome or Chromium on this computer; CarlEgid never installs it.

## G:001.0699 - 2026-12-14

- Telegram, two more features, both off until a live check on the phone:
  - `integrations.telegram.topics`: each CarlEgid chat gets its own topic in the chat with the bot. Writing in a
    topic continues that chat, agent tasks report in a topic of their own, and /chats and /continue still work.
    Confidential chats never get a topic, because their title would reach Telegram.
  - `integrations.telegram.rich_messages`: task reports, long answers and tables arrive as rich messages, with a
    short summary first and the rest one tap away. If Telegram refuses one, it arrives as before.
- Action: only if you turn `integrations.telegram.topics` on: CarlEgid also switches on topic mode and the topic
  sidebar in your bot's own settings on Telegram's side, and they stay on there if you turn the switch off again.

## G:001.0698 - 2026-12-14

- The Showcase now shows every kind of AppliCE under "Create something new": 19 tiles instead of 7. The four new
  kinds are marked "New". Quiz, Infographic, List, Page, React, Diagram, Code and SVG were only in the "+" menu
  before; now each has its own coloured tile, in the dark and the light theme. Long names go on two lines instead of
  being cut, and an SVG image can be started blank too.

## G:001.0697 - 2026-12-14

- Four new kinds of AppliCE:
  - concept map: an idea tree, radial or as a tree, with colours by branch, fold and unfold, zoom, and export to PNG
    and SVG;
  - timeline: dates of any precision (also before Christ), periods and categories; on a phone it becomes a list;
  - form: fields and results computed live from formulas, for example a mortgage calculator; the formulas are
    checked before the AppliCE is published;
  - board: cards in columns (To do, In progress, Done) with tags and due dates, moved with the mouse, by touch or
    with the keyboard.
  Each kind has an example in the Showcase and is named in every interface language. A new switch,
  `interface.artifact_proactive_more_kinds`, lets CarlEgid propose these four kinds by itself. It is off and waits
  for its trial.
- Telegram, two new features, both off until a live check on the phone:
  - `integrations.telegram.stream_drafts`: the answer appears as it is written, with a Stop button that stops the
    turn;
  - `integrations.telegram.approval_buttons`: Approve, Deny and Open on the PC buttons for a task's approval
    requests. A low-risk action takes one tap and a medium-risk one asks for a second Confirm. A high-risk action
    can be approved only in CarlEgid on the PC. Only your own paired account, in its private chat, can use the
    buttons.
- The old canvas document editor has been removed. Documents written with CarlEgid now live only as document
  AppliCE. Canvas documents from before were already copied into AppliCE and still open from old chats. A
  recording's notes are now saved directly as a document AppliCE. An old `interface.canvas_documents` line in your
  local settings is ignored.
- The answers you give on the Live checks page are now included in backups.

## G:001.0696 - 2026-12-14

- News told faithfully in the chat too, not only in AppliCE: when you ask for the news and CarlEgid answers in the
  chat, its answer is compared with the headlines it read. A line that adds facts becomes the original headline
  (title, outlet, time and link, written by CarlEgid's code), a line no headline supports is removed, and a sentence
  under the answer tells you so.

## G:001.0695 - 2026-12-14

- Fixed, urgent: an AppliCE made from the news now says only what the news say. The model's text could distort a
  headline or add facts to it. Now, before the AppliCE is published, every line is compared with the headlines
  CarlEgid read:
  - a line that adds facts to a headline is replaced by the headline itself: the original title, the outlet, the
    time and the link, written by CarlEgid's code and not by the model;
  - a line that no headline supports is removed;
  - CarlEgid tells you in its answer when it set lines back to the sources.
- When CarlEgid reads the headlines it is also told to report them with their own words only.

## G:001.0694 - 2026-12-14

- Fixed, urgent: CarlEgid no longer makes up pictures of real events. For an AppliCE about the news it could generate
  photos of scenes that never existed and put them beside the real headlines: the automatic check of the result read
  "impagini" (lay out) as "immagini" (pictures). Now:
  - for news, current affairs and real events, no image or video is ever generated: CarlEgid uses only a photo the
    source itself published, with the source named, or no picture at all;
  - an AppliCE gets generated pictures only when your own words ask for them;
  - the automatic check can no longer ask for pictures your request does not mention.
- Privacy fix: a web search never sends a path of your computer (such as a folder with your user name) to a search
  engine; the search is refused before it leaves.
- The name is now always "AppliCE", the same in the singular and the plural and in every language (un'AppliCE,
  le AppliCE; an AppliCE, two AppliCE), as it stands for "Applicazione di CarlEgid". The interface, the
  documentation and the words CarlEgid uses in its answers follow.
- A study of what the leading assistants offer, with proposals for new AppliCE and a better remote use through
  Telegram (docs/research/2026-12-14-applice-and-telegram-study.md). Nothing in it is built yet.

## G:001.0693 - 2026-12-14

- CarlEgid now makes an AppliCE by itself when you ask for something long and self-contained (a report, a letter,
  a guide, a diagram, a web page, a table, slides), even if you do not say "AppliCE" or "artifact". It was tried for
  real first: 9 of 10 such requests gave the right kind, and none of 6 short questions made one. You can switch it
  off in the settings (interface.artifact_proactive).
- New Live checks page (More > System, #/live-checks, owner only): a guided list of the features that are built
  and tested but still wait for you to try them once for real. Mark each one works / does not work / skip, with a
  note, and copy or download the results for the developer. Rows that cannot be tried right now (Ollama or ComfyUI
  not answering, no GPU, no Podman or Docker, no microphone or camera) are greyed, and the page says why.
- The 9B model stays whole on the graphics card when a turn needs more context: CarlEgid no longer grows the
  context past what fits on the card, so no layers move to the slower processor in the middle of a task.
- Web pages: a page that keeps sending data very slowly no longer blocks a turn. After 90 seconds CarlEgid stops
  waiting and tries another source.
- The CarlEgid vs OpenHands comparison can keep CarlEgid's context measures for each turn, to find where tokens go.
  A 12-task plan is ready, but it has not been run yet.

## G:001.0692 - 2026-12-14

- New names for the artifacts. Each interactive thing CarlEgid makes for you to keep is now an "Applice": a proper
  name, the same word in every language (in Italian un'Applice, le Applici; in English Applices). The place where
  you find them all is the Showcase ("Vetrina" in Italian, with its own word in each interface language).
- Documents, diagrams, code and SVG images keep their own names, so buttons, messages and confirmations say
  "Delete the document?" or "Open the diagram" when that is what you have open, and "Applice" for the rest.
- CarlEgid uses the same words in its answers ("I made the Applice …"), and the user documentation follows.
- Nothing changes for your data, links, settings or tools; asking for an "artifact" or "artefatto" still works.
- The chat bar only changes its words: its kind menu works as before.

## G:001.0691 - 2026-12-14

- Fixed: when another program had only an idle connection open to the same Ollama (for example a second CarlEgid,
  after an embedding), CarlEgid took it for a request in progress and waited up to five minutes before answering.
  It now looks at the connection itself: it waits only while the other program really has a request in Ollama
  (sent and not yet answered, or an answer still arriving), as before.
- The CarlEgid vs OpenHands comparison waits for a quiet Ollama before it starts, and says which program is using it.

## G:001.0690 - 2026-12-13

- Fixed: one of the interface tests failed on the new offline-cache name (v20), mistaking it for the old one (v2). The
  whole test suite passes on this version (26 584 tests). Nothing changes in the app.

## G:001.0689 - 2026-12-13

- Artifacts follow CarlEgid's own light or dark theme instead of the system's, also when you change it while one is
  open ("auto" keeps following the system).
- While a "New version · Update" chip waits, the header names the version the page really shows ("v3 of 4"); on
  Update the page, the header and the note move together.
- Delete and the other destructive actions are last in the artifact menus, after a separator, in red, with the same
  confirmation.
- Reloading the page brings back the artifact that was open beside the chat, in the same view. Nothing goes into the
  address bar, and no access key is stored.

## G:001.0688 - 2026-12-13

- Artifacts checked live in a real browser (light and dark, desktop and phone width); eight defects found and fixed:
- Fixed: after six artifacts had been opened, the seventh hung. The interface's offline cache kept reading each
  closed artifact's live updates; it no longer handles the engine's calls, and keeps none of your data in the
  browser's cache any more (cache v20 drops the old one).
- Fixed: the artifact's title disappeared beside its tools in a narrow panel; the tools now turn into icons and wrap.
- Fixed: "Compare visually", previous / next change, scrolled the whole interface instead of the comparison.
- Fixed: the outline of "Select an element" stayed on the page after the pick.
- Fixed: an error thrown while a page was loading never reached the error bar, so "Fix" was not offered.
- Fixed: stopping a Python run at its time or memory limit left an error in the browser console.
- Fixed: a finished quiz sometimes reopened on its last card, and it took the keyboard focus by itself.
- Each fix has a browser test that fails without it.

## G:001.0687 - 2026-12-13

- Coding on models up to 14B, less waiting outside the model. Measured with a scripted 9B on a small project
  (scripts/bench/coding_turn_overhead.py): no extra question to the model before the first step or after the last
  one, which saves about 38 s on a plain fix and about 20 s on a fix written test first; the work after the final
  answer of a test-first fix went from 6.8 s to 2.8 s. Every correctness check stays.
- The rules checked at the end (the final gate) now replace the model's own review of the requirements for these
  models; only the related changes that are really required start another round.
- Mutation testing runs on these models only when the request asks about test quality (agent.mutation_small_models:
  on brings back the old behaviour).
- The tests' starting point is measured in the background while the model reads the code
  (agent.verification_early_baseline), and the final checks run side by side (agent.verification_parallel_final).

## G:001.0686 - 2026-12-13

- Coding, third round of the work to beat OpenHands (docs/PLAN_CODING_BEAT_OPENHANDS.md):
- Unattended runs (the coding bench, automations, background tasks, project workers, workflows) never stop on a
  question nobody can answer: CarlEgid takes the most reasonable assumption, says it in one line and goes on.
  Chats with you still ask as before.
- A request that reports a wrong value ("returns 190, it should be 180", "restituisce 190, dovrebbe essere 180",
  "expected X got Y") is now treated as a bug: the problem is reproduced first, then fixed.
- No false "done": when you ask for a change and no file of the project changed, CarlEgid goes back to work once,
  then tells you honestly that it is still open. A project worker that says done with nothing changed is held for
  review.
- The CarlEgid vs OpenHands comparison (eval/plans/ca0-lean3.yaml: lean mode, full mode and OpenHands on 4 tasks)
  is ready, at most 74 minutes, within the five-hour rule; it runs only when you launch it (docs/BENCH_OPENHANDS.md).
- Measured: a test run in the agent's environment costs about 1.1 s cold and 0.14 s warm; the earlier "3.5 s" was
  three runs added together.

## G:001.0685 - 2026-12-13

- Artifacts, second round (after 0682), to make them better than the competitors':
- Run: a "Run" button on Python and JavaScript code artifacts. The code runs in your browser, offline, in a sandboxed
  worker with no network, only when you click; output, errors and matplotlib figures appear in a drawer under the
  page, with Stop, Copy and "Insert into the chat". Limits: 60 s and 1 GB by default (interface.artifact_run_seconds,
  interface.artifact_run_memory_mb); interface.artifact_run: false removes the button.
- Large artifacts are read in sections: CarlEgid sees an outline (headings, page elements, functions, sheets) and
  reads only the part it needs, instead of a cut-off beginning.
- New kinds: quiz and flashcards (one question at a time, score, review of mistakes, keyboard friendly, progress
  kept) and infographic (a single visual page from figures and text, light and dark).
- Animation export: a page, a picture or an infographic that moves can be saved as an MP4 video, with the
  AI-generated mark like every other generated media. Exported pictures carry the mark too.
- "Open as artifact" under every long answer: one click turns it into an artifact of the chat.
- CarlEgid making an artifact by itself for a long, self-contained request is ready but OFF until its trial
  (interface.artifact_proactive); the trial runs only when named, outside the five-hour plan.
- Comments addressed to CarlEgid (ticked, or "@CarlEgid") by someone who may edit are answered in their thread, and a
  change they ask for is made as a new version. When the change cannot be made, the answer says so and why.
- The old canvas document is switched off and merged into the document artifact: every existing canvas document is
  copied into a document artifact of the same chat, with all its versions; the old tables are kept unchanged and the
  old code stays until you check (interface.canvas_documents: true brings the old canvas back).
- Phone and accessibility: the artifact panel is a full-screen sheet on phones, every control is reachable by
  keyboard with a visible focus, touch targets are at least 44 px, and nothing moves with reduced motion.
- Legal notices: DISCLAIMER.md now covers code that Run executes in the browser and the exported pictures and videos.
- Action: to run Python in code artifacts, run once `python scripts/install/fetch_pyodide.py`: it downloads
  Pyodide 314.0.8 (about 340 MB, checked against its SHA-256) and keeps about 31 MB in data/pyodide. JavaScript runs
  without it.
- Action: the MP4 export uses Chrome or Chromium and ffmpeg if they are installed; nothing is installed
  automatically, and without them the export says what is missing.

## G:001.0684 - 2026-12-13

- Settings > Updates: when GitHub cannot be read because of a sign-in problem, the message no longer says the
  repository is private (it is public); it asks to sign in only if this copy needs credentials, such as a clone over
  SSH or a private fork.
- The GitHub Action's guide no longer sends you to an access switch: a public repository's action can be used from
  any repository.
- GitHub: the landing page is now served by GitHub Pages, the repository has a plain description and topics, and
  private vulnerability reporting is on, as SECURITY.md says.

## G:001.0683 - 2026-12-13

- A landing page for GitHub Pages (docs/index.html, with a sitemap and a robots file), so the project can be found
  from a search engine. It loads nothing from other sites and carries the same legal notices as the README.
  docs/.nojekyll keeps the Markdown files in docs/ from being published as web pages.
- The README now has a top-level heading, and the two places that still said the repository is private no longer
  do: the README's Availability note and the update page's list of what a copy needs.
- Action: GitHub Pages has to be switched on once, from the repository's Settings > Pages, with the source set to
  the main branch and the /docs folder. Until then the landing page is not served; nothing else depends on it.
- Action: optional, the repository's description and topics are set once with `gh repo edit`. Nothing in the
  code depends on it.

## G:001.0682 - 2026-12-13

- Artifacts, first round of the work to make them better than the competitors' (Claude, Gemini Canvas, Lovable).
- Targeted changes: CarlEgid now changes one element of a page or picture, one function or component of the code,
  one line of a diagram, instead of rewriting the whole artifact. A block that differs only in spaces or indentation
  is still found, but only when it is in one place; otherwise it stops and says where the candidates are. Each change
  reports what it touched.
- Two saves at the same time no longer lose work: changes that do not overlap are merged; overlapping ones ask you
  to keep yours, take the other, or see both.
- A "Fix" button on an artifact's error bar: after your click CarlEgid changes only the lines that cause the error,
  loads the new version and checks again, at most twice (Settings: interface.artifact_fix_attempts, 0 turns it off).
  Nothing runs without the click.
- Live preview: while CarlEgid writes an artifact, the page, picture or document builds up in the panel (with
  backends that stream tool calls: llama-server, OpenAI-compatible, Anthropic; with Ollama the timer stays, as it
  sends the call only when complete). interface.artifact_live_preview turns it off.
- Live versions: an open artifact learns of a new version at once and, for pages without scripts, changes in place
  keeping scroll, focus and what you typed; while you type, a "New version" chip waits for you.
  interface.artifact_live_push turns it off.
- "Compare visually": two versions side by side or overlaid, with the added, removed and changed parts marked, and
  previous / next change.
- "Select an element": point at a part of the page, say what should change, and only that part is changed.
- Coding turns: agents are offered only when matched by name, file type or trigger word (see 0681), and the full
  test suite is green again after the coding merges.

## G:001.0681 - 2026-12-13

- Coding, first round of the work to beat OpenHands on its own ground (docs/PLAN_CODING_BEAT_OPENHANDS.md). On models
  up to 14B a coding turn now starts at once: no model call before the first step, a thinking budget per step, a
  shorter tool list, and a context sized to stay whole on the graphics card instead of spilling onto the processor.
- Coding: what the request says not to touch (the tests, named files and folders) is refused by the write tools; no
  new test is written when the request forbids test edits or names an existing failing test.
- Coding: the end of a turn is checked by fixed rules instead of a second model opinion: a command that failed
  after the last edit, old names left after a rename, protected paths, files outside the request. A "done" now
  stands only on something that was run or checked.
- Coding: the request's requirements (rename, move, delete, the named failing test passing) become checks that run.
- Editing: a block that differs only in blank lines or trailing spaces is still applied when it is unique, and the
  result says so.
- Deleting or moving a project file that git can restore no longer asks first: it is listed on the undo card.
- CarlEgid.md is no longer written into the project during a turn: it is proposed on a card and written only if
  you confirm.
- Tests run faster in the agent's environment: a warm test runner answers a targeted run in about 0.13 s instead
  of about 1 s, under the same sandbox (agent.warm_test_runner; whatever it is unsure of runs as before).
- A lean coding mode (three tools: terminal, editor, finish) is ready for its comparison and stays off
  (agent.coding_lean_mode) until that comparison is run.
- Agents during coding: only an agent matched by its name, a file type or a trigger word is offered (an ESP32
  sketch still brings the electronics agent); guesses by similarity are left out, so a plain coding task gets none.
- The OpenHands comparison is now fair on both sides: the same starting context, both graded on the working copy
  at the time limit, and the per-call times of both kept.
- Trials: the trial copies no longer wait for other programs using the same Ollama, the graphics card is freed
  before each GPU trial, and a resumed run applies its settings to existing copies.
- Fixed: the INT4 decoding kernel compiles for the graphics card; trace_execution accepts a single file.
- Action: optional, for speed: turn on Ollama's flash attention with a q8_0 context cache. For the snap package:
  `sudo snap set ollama flash-attention=1 kv-cache-type=q8_0`, then add `Environment="OLLAMA_FLASH_ATTENTION=1"`
  in a drop-in of snap.ollama.listener.service and restart it. Nothing breaks without it.

## G:001.0680 - 2026-12-12

- Chemistry: RDKit is now part of the agent's environment (requirements/agent.txt, BSD-3-Clause), so the chemistry
  structure tools work after a fresh install instead of asking for it.
- PubChem now goes through the scientific databases' shared rate limit (5 requests per second;
  science_db.rate_limits overrides it) and answers an identical lookup from a ten-minute cache, so a safety lookup
  or a loop over compounds no longer floods NCBI.
- Measured on an 8 GB laptop graphics card: Boltz-2 (single-sequence mode) predicts lysozyme (148 residues) in
  50 s with 3.5 GB, and CDK2 (298 residues) with staurosporine, structure and affinity, in 159 s with 4.6 GB.
  Inside the sandbox the network is off, so only single-sequence mode or a user-supplied alignment works.
- Tests: the one-GPU training worker test no longer depends on the order the tests run in.
- Action: the agent's environment needs the new package: `pip install -r requirements/agent.txt` (or
  `pip install rdkit`) with agent.python_executable. Without it nothing breaks; the chemistry structure tools keep
  asking for it as before.

## G:001.0679 - 2026-12-11

- Trials: nothing is left "for later". The single trials command now also covers the second computer (a real SSH
  server in a local container), YaRN (on a GGUF written from the local Qwen3-1.7B folder, no download), the
  engine selector with colibrì and vLLM, llama.cpp's self-calibration and the run model chosen by reliability.
  The last ones run at the end only if time remains within the 5 hours.
- Training: image and video LoRA also on single-file models like the ones ComfyUI keeps: Z-Image-Turbo for images
  and Wan 2.2 TI2V-5B for video, with their text encoders read on the processor. FLUX.1, SD3 and Wan 2.1 folders
  work as before. FLUX-3 Klein is refused, with the reason.
- Settings: "an account is needed from this computer too" now says exactly what it does: the web interface asks
  for a sign-in, while the programs on this computer (terminal, VS Code, MCP) keep working without one.
- Fixed: a remote folder over SSH no longer hangs on a relative path.
- Every default-off switch now has a trial or a reason: the ones that need a package or hardware (MLX, parselmouth,
  the NVIDIA container toolkit, sherpa-onnx / pyannote) are "opt-in by design", and the retired ones
  stay off by the owner's decision.
- Action: before the trials, once: `sudo apt install docker-compose-v2`, then the preparation step written in
  scripts/trials/README.md (it writes the GGUF and the samples; nothing is downloaded).

## G:001.0678 - 2026-12-11

- Trials: the single trials command now holds every pending trial, still within 5 hours. New on the graphics card:
  short paired checks, off and on, of about 120 default-off switches (chat, coding, engines, media), a judge
  check, latency, a minimal agent loop and the 4-task OpenHands comparison. New beside it, on the processor: real
  Matrix, LDAP, Keycloak and SSH servers in local containers, and the container against bubblewrap. The old trials
  are shorter.
- Trials: every trial that judges a switch writes its verdict. `scripts/trials/adopt.py` then switches on the ones
  that showed a gain and no loss, and writes the measurement of the others. Deployers' choices (enterprise sign-in,
  webhooks, quotas, the cloud step...) are marked "opt-in by design", each with its reason.
- Action: before the trials, install Docker's compose plugin once: `sudo apt install docker-compose-v2`.
- Action: nothing is launched by itself; the trials start only with the command in scripts/trials/README.md.

## G:001.0677 - 2026-12-11

- Small fixes to the tests.
- Action: none.

## G:001.0676 - 2026-12-11

- The README opens with a figure of how a coding delivery is judged: the three steps, the outcome ladder with the
  evidence each level needs, and the same view in the browser, VS Code and the terminal. Its "What's new" keeps the
  latest rows; the older ones are in docs/WHATS_NEW.md. The counts are of today.
- Action: none.

## G:001.0675 - 2026-12-11

- Updates: CarlEgid can now follow GitHub's history also when the e-mail of its commits' author changes.
- Action: update to this version before the next one.

## G:001.0674 - 2026-12-11

- Every push to GitHub is now checked to be the owner's alone: a commit with another author or committer, or with a
  co-author line, is refused before it leaves the computer, on every branch and tag.
- Action: none.

## G:001.0673 - 2026-12-11

- Legal notices: recording and transcribing other people needs the consent the law asks for; generated code and
  media can resemble existing works, so check rights before publishing; the age rule for children is stated as the
  law has it; the AI mark paragraph no longer promises a log line for every unmarked file.
- Action: none.

## G:001.0672 - 2026-12-11

- The "AI-generated" mark now reaches every generated file without any extra package: FLAC, MP4, M4A, MOV and
  OGG / Opus files are marked by CarlEgid's own writers, like images, WAV and MP3 already were. Videos play exactly
  as before. A comment of your own already in a file is never covered by ours.
- Stronger legal notices (DISCLAIMER.md, ACCEPTABLE_USE.md, README "Responsible use"): updates and where to get
  CarlEgid, hardware wear and charges from cloud services, children, connected home devices, models you train or
  publish (you are their provider), the mark is not a guarantee, comparisons and benchmarks are information given in
  good faith, and tools built for the prohibited uses.
- Action: restart CarlEgid.
- Action: none for packages (mutagen is no longer needed for the mark).

## G:001.0671 - 2026-12-11

- Legal notices for whoever downloads CarlEgid: DISCLAIMER.md (no warranty, limits of liability, intended purpose, your responsibilities), ACCEPTABLE_USE.md (uses that are not permitted) and SECURITY.md (how to report a vulnerability privately).
- Images, video, music and speech made by CarlEgid now carry a hidden "AI-generated" mark in the file's metadata
  (no change to the picture or the sound). It is on by default; the owner can switch it off in Settings for personal
  use, while files made for other people on your network are always marked.
- Coding proofs: an agent can first write a test that shows the bug, run only the checks that touch the changed code,
  tell you when it edited tests and why, and check a web page with screenshots. These are new switches, off for now.
- The same delivery view in the browser, VS Code and the terminal (`carlegid delivery`): what changed, which checks
  passed, which need to run again. A project's patch can be applied piece by piece and undone from its restore point.
- Trials: one more short live trial of the coding proofs (15 minutes); all trials together still fit in 5 hours.
- Action: restart CarlEgid and reload the page.
- Action: reinstall the VS Code extension (scripts/install/install_vscode_extension.sh).
- Action: none for packages; marking FLAC, OGG and MP4 files uses mutagen when it is already installed, otherwise
  those files are left unmarked.

## G:001.0670 - 2026-12-10
- Chat channels: the report of an agent task that other people can read (a shared Slack thread or a group, or a task
  asked by someone allowed who is not you) now starts with the notice that an AI system wrote it, once per thread,
  like the other channels' first answer (EU AI Act art. 50). The same switch turns it off. Your own direct chat with
  CarlEgid is unchanged.
- The MIT license text now ships inside every sub-package (the VS Code extension, the Python client, the browser
  extension, the JetBrains plugin). docs/THIRD_PARTY_NOTICES.md states that no bundle (Docker image, offline
  installer, packed environment) is distributed, because of the GPL and AGPL packages it would contain.
- README: a short "Responsible use" section (not legal advice).
- Action: restart CarlEgid.

## G:001.0669 - 2026-12-10
- Projects run by several agents now deliver patches you can trust:
  - the combined patch is tested as a whole before it is called verified (verified, partial, failed or not
    verified); a patch that is not verified is applied only if you say so explicitly;
  - every worker starts from the same fixed base: the folder's commit plus its local changes when the project was
    created, without touching your branch or files; every change of base is logged;
  - the outcome says only what the evidence supports (reproduced and fixed, plausible fix, test failures that were
    already there, checks missing, partial, failed): a timeout, zero tests or a reviewer's approval alone never
    count as solved;
  - after a rebase or a manual edit the board says which checks no longer hold and must be run again;
  - each worker gets only the tools that the chat, the project and the task all allow (none means none, not all), and
    a refused action names the rule; new options keep a project off the network or on local models only.
- The trials run measures all this on a scratch repository (the project trial, cap 25 minutes) and the team through
  the project coordinator, with a restart and the time to the first valid patch (cap 65 minutes); everything still
  fits in 5 hours.
- Action: restart CarlEgid and reload the page.

## G:001.0668 - 2026-12-10
- The environment of a green check is recorded with its proof: where the tests ran (sandbox, container, remote),
  the interpreter, the key packages, the lock files and the setup commands. "Run again in the same environment"
  reruns the same tests there, after asking, and refuses with the reasons when that environment has changed.
- From an issue to a pull request: the pull request is opened as a draft and its description carries the evidence of
  the exact commit (the tests that passed, the environment, the CI state). A CI failure is compared with the same
  check on the base branch, so failures that were already there are named and left alone. An optional fix loop for
  the failures the change brought is off (integrations.forge.ci_fix_loop, at most 2 attempts). Publishing still
  always asks first.
- Action: restart CarlEgid and reload the page.

## G:001.0667 - 2026-12-10
- The trials run (scripts/trials/run_all.py) now also measures the first PC-8 points, still within 5 hours for
  everything, the optional trial included: the code reviewer with a real model on known defects (12 minutes), where
  the agent looks first on tasks it was not tuned on (CPU, beside the rest), and a two-task pilot against OpenHands
  (35 minutes, last; it uses the OpenHands image already on this computer and never downloads it).

## G:001.0666 - 2026-12-10
- More tests: ten little-tested modules now have their own tests; the whole code measured is 89.7 % covered
  (88.9 % before) and docs/MAINTAINABILITY.md is updated. Six long files that run in a separate process are kept
  whole, each with the reason written down.

## G:001.0665 - 2026-12-10
- The user manual now says what each feature does; a figure about speed or quality appears only with a link to
  docs/CLAIMS.md, and a test checks it as it already did for the README.
- New page docs/COMPARISONS.md: how fine-tuning was compared with Unsloth and documents with Open WebUI, with the
  raw recorded results; the coding comparison is marked as not recorded yet.

## G:001.0664 - 2026-12-10
- Own decode loop for the PyTorch worker (steering.decode_loop) and a 4-bit matrix-vector kernel in Triton
  (steering.decode_int4): both are off until their GPU run. The trials runner can measure them with
  `run_all.py --only inf7-decode` (about 6 minutes).
- Action: restart CarlEgid.

## G:001.0663 - 2026-12-10
- Cameras (/cameras):
  - "Video (HLS)" plays an RTSP camera as video in the browser; a session ends by itself after its time limit or
    when nobody watches for 45 seconds, and its temporary files are removed;
  - Blink live view, for up to 120 seconds (Blink is contacted only after your OK);
  - the clips on the USB drive of a Blink Sync Module 2: list, download, and delete from the drive (a clip is
    deleted only once it is in the archive).
  Tested with stand-ins only; the first check with your cameras is still to do.
- Action: restart CarlEgid and reload the page.

## G:001.0662 - 2026-12-10
- Smoother start: every program CarlEgid starts (voices, language servers, Julia, OCR, desktop tools and 20 more)
  now starts outside the engine's main loop, so the interface no longer freezes for a moment while it happens; the
  jobs and warm-ups due at start are spread out. Measured on this computer: the longest freeze in the first
  8 seconds went from about 230 to about 110 ms; the start time did not grow (2.02 s before, 1.94 s after).
- Internal: the chat turn, the agent loop, the scheduler and the tools now see only the services they use.
- Fixed: a skill or file command named "agents-board" could hide the agents board; the name is now reserved.
- Action: restart CarlEgid and reload the page.

## G:001.0661 - 2026-12-10
- Image LoRA for Flux and SD3, and video LoRA for Wan 2.1, on the Training page. Both are off until their first run
  on the GPU (`mlresearch.training_image_transformer`, `mlresearch.training_video`). Flux needs a card with at least
  12 GB; SD3 and Wan 2.1 1.3B fit 8 GB.
- GRPO can have its answers written by vLLM or llama-server instead of the model being trained
  (`mlresearch.training_grpo_rollout`, off until tried on the GPU); if the server is missing the run goes on as
  before. Also fixed: a GRPO run lost part of its plan and would have stopped at the start.
- Every training run now ends with its loss chart (metrics/loss.png), and an evaluation gate writes a comparison
  report (comparison.md) beside the run.
- Models downloaded with ModelScope or LM Studio are read where they are, like the Hugging Face cache: they appear
  in Model Hub > On this computer and among the training base models.
- Action: restart CarlEgid and reload the page.

## G:001.0660 - 2026-12-10
- Projects run by several agents, completed:
  - deleting an account also removes its projects (running tasks are stopped first);
  - a project's combined patch is kept as long as the project exists;
  - two tasks that touch the same files are put one after the other already in the plan; when a conflict still
    happens, "Rebase and retry" runs the later task again on top of the earlier one (board, CLI, API);
  - a review task goes through the reviewer role, bound to the version it checked, and CarlEgid still re-checks its
    findings itself;
  - the time budget counts working time only; the time spent waiting for the model is shown apart;
  - every model call of a task is counted in its tokens;
  - @patch-integrator alone combines the patches for real (restore point, checks, rollback), asked like any edit;
  - a chat's own command or skill named "board" takes /board everywhere (browser, VS Code, terminal, editors);
    the agents board is always at /agents-board.
- One command for the remaining trials: `scripts/trials/run_all.py` (`--dry-run` shows the plan, about 2.3 hours,
  at most 3.4, never more than 5). It pauses when you chat and resumes after, and writes a summary in
  data/trials/<date>/SUMMARY.md. Nothing runs until you launch it.
- Action: restart CarlEgid, reload the page, and in VS Code run "Developer: Reload Window".
- Action: before the trials, install the Docker compose plugin (`sudo apt install docker-compose-v2`); without it
  the Docker trial is skipped and the rest runs.

## G:001.0659 - 2026-12-10
- Projects run by several agents: give CarlEgid a goal (Agents board > New project, or `carlegid project new`) and
  a coordinator splits it into tasks with dependencies, each given to a role with its files, tools, budget and the
  criterion that says it is done. The board shows the tasks in lanes (running, needs you, waiting, done) with what
  each one used and its evidence; the project, its tasks and its decisions stay after the chat is closed and after
  a restart, and only the unfinished tasks run again. Nothing reaches your folder until you press Apply and
  confirm. One model answer at a time on the GPU; one shared budget of time, tokens and attempts per project.
  `/board` works in the browser, the terminal chat, the editors (ACP) and VS Code.
- Callable roles: planner, bug reproducer, patch integrator, tester, reviewer, frontend QA, performance analyst and
  release reviewer. Each can be called alone (the @ menu, `/agents`) or by a project. A role never reports "done"
  without evidence, and the tester's and reviewer's verdicts name the exact version of the code they checked.
- `scripts/bench/team_vs_single.py` compares one agent, a targeted delegation and the team on the same tasks
  (`--dry-run` shows the plan: about 3.3 hours). It is not run: you decide when.
- Tested with fakes only; the first real project run is still to do.
- Action: restart CarlEgid, reload the page, and in VS Code run "Developer: Reload Window".

## G:001.0658 - 2026-12-10
- Training on several GPUs (DDP) with CarlEgid's own loss: the gradients now have the right size; before, they were
  divided by the number of GPUs. Training on one GPU is unchanged.
- The plan for agents and orchestration (docs/PLAN_PREFERRED_CHOICE.md, point 7): a project coordinator with a
  project board that lasts across sessions and days, and callable roles (planner, bug reproducer, patch integrator,
  tester, reviewer, frontend QA, performance analyst, release reviewer). Its first piece, the hand-off contract
  between the coordinator and the roles, is in; nothing visible changes yet.
- Action: restart CarlEgid.

## G:001.0657 - 2026-12-10
- Own training techniques for LoRA / QLoRA, each behind its own switch in `config/settings.yaml` under
  `mlresearch.` and all off: compact labelled rows (`training_compact_rows`), an exact loss in full precision
  normalised over the whole step (`training_precise_loss`), a report of skipped steps and slower fallbacks
  (`training_step_report`, with `training_nonfinite_limit`), the merge rounding at export
  (`training_merge_rounding`) and checkpointing sized from the memory measured during the run
  (`training_recompute_measured`). With every switch off a run is exactly as before. They are proven on the
  processor only; `scripts/training/bench_pc51.py` measures them on the GPU (about 20 minutes, when you decide).
- Metrics: a value not measured yet shows a dash instead of "unknown" (its note says why); calls made in the
  background now name the engine that answered them.
- Action: restart CarlEgid and reload the page.

## G:001.0656 - 2026-12-10
- Coding on another computer over SSH is complete. Commands there now run in the sandbox that computer has
  (bubblewrap, firejail, or Podman / Docker when the image is already there), chosen the same way as here; when it
  has none, the tool card and Settings > Programming > Remote workspaces (SSH) say so plainly, with a Check now
  button. Nothing is ever installed on the other computer.
- The terminal chat, `carlegid ask`, `carlegid run` and editors through ACP can work on a remote folder:
  `--remote host:/path` (or `/remote` inside the chat). An unknown host key is always asked, never accepted by `--yes`.
- Development servers and watchers can run in the background on the other computer, and they stop when the chat is
  deleted, moved or unbound, and when CarlEgid stops.
- Tested with a stand-in for the other computer; the first run on a real one is still to do.
- Action: restart CarlEgid and reload the page.

## G:001.0655 - 2026-12-10
- A guided path "from my data to a model" in the Training Studio (Training > Guided path): five steps on one page
  (Data, Plan, Training, Evaluation gate, Export), each shown as done, current or locked with the reason. Any step
  can be revisited, and the page picks up where it was after a reload. Nothing starts by itself: the training run,
  the evaluation gate and the export each need a click and the usual confirmation.
- Action: restart CarlEgid and reload the page.

## G:001.0654 - 2026-12-10
- The admin panel: More > System > Admin panel (or Settings > Users and network). People with their role, groups,
  sign-in source and last sign-in (disable or enable an account); the groups with their models, tools and
  collections; daily quotas per account or group (messages or tokens a day, off until you turn them on, never for
  an administrator); every shared collection; usage per account and group; and the audit log of everyone, with
  filters and a CSV export. The owner's account and the last administrator can never be changed away.
- Full screen just after the CarlEgid logo: one press puts the page in full screen, the next brings it back.
- The chat in the browser is framed by the window of the space station: its edge runs along the left and the top of
  the chat, with a large round corner, and your wallpaper shows through it. On by default; Settings > Appearance >
  Porthole turns it off and leaves a plain edge. Not shown on phones.
- Metrics: the engine of a running chat is named also when the model is called by another name of the same model; a
  laptop GPU shows its power limit; a slow first word says "Reading the prompt" unless another program really holds
  the GPU (it said "Waiting for the GPU" with the GPU free), in the browser and in VS Code; the phase of a running
  chat is written in words.
- A link you wrote, read after a web search, no longer asks for a confirmation as if the model had put data in it;
  a changed or another address still asks.
- The database gains one table for the quotas (automatic; the previous version still opens it).
- Action: restart CarlEgid and reload the page.

## G:001.0653 - 2026-12-10
- Training on several GPUs or computers: the Training page's run setup has a Devices choice (this GPU, all GPUs on
  this computer with DDP or FSDP, several computers). On a computer with one GPU nothing changes. Several computers
  are listed in settings.local.yaml (mlresearch.training_machines). Tested here only with two processes on the
  processor; the first run on real GPUs is still to do.
- The built-in domain agents are reachable again, among them Argus, which finds persuasion, propaganda and
  indoctrination in texts and recordings: CarlEgid uses one only when a request needs it and loads its code only then
  (about 6-8 MB more memory, no slower start).
- Chat bar (browser and VS Code): the icons stay on one line whenever they can; first the open file's name, the
  mode's and effort's labels and the model's name get shorter, and only when that is not enough do whole icons go to
  the next line.
- Three training tests no longer fail on computers where process 4242 exists.
- Action: restart CarlEgid, reload the page, and update the VS Code extension
  (scripts/install/install_vscode_extension.sh, or Settings > Integrations), then reload the VS Code window.

## G:001.0652 - 2026-12-10
- Live token speed in the top bar, just before the results inbox: the eye is how fast the models read the prompt
  (the newest call, glowing while a prompt is being read), the pen how fast they write (live, green while writing),
  for every model call: chats, agents, the editors, /v1 clients. Hover for the details, click for the live metrics.
  Only the owner sees it.
- Document collections shared with groups: Documents > a collection > Edit > "Shared with groups". A group can own a
  collection; each group gets "Can read" or "Can write". Anyone outside the granted groups neither finds its files
  nor opens a cited one. Deleting a collection stays with its owner and the administrator.
- A collection shared with you one by one can now also be chosen in the chat bar.
- /board is a builtin command: a chat-folder command named board no longer hides the agents board.
- The document index database gains one table (automatic; the previous version still opens it).
- Action: restart CarlEgid and reload the page.

## G:001.0651 - 2026-12-10
- Evaluation gate after training: Training > a finished run > Evaluation gate. The base model and the tuned one answer
  the same held-out prompts and one benchmark, and a third model judges each pair in both orders. The verdict
  (better, not better, inconclusive) comes with the win rate, its interval, the benchmark change and every judged
  sample, kept with the run. It shares the GPU with your chats and starts only when you press Start.
- Exporting or publishing a tuned chat model is offered only with a "better" verdict; "Export anyway" and "Publish
  anyway" stay, after a confirmation.
- Tested with fake models only: read the first real gate by hand.
- Action: restart CarlEgid and reload the page.

## G:001.0650 - 2026-12-10
- Company sign-in, set up from a page: Settings > Users and network > "Company sign-in (SSO and LDAP)" configures the
  "Sign in with ..." button (OpenID Connect: Entra, Google, Keycloak, Okta...) and the company directory (LDAP),
  ticks each step as you fill it, and tests the connection before you save. Secrets are kept in data/secrets or
  named as an environment variable, never in the settings files. Off until you turn it on.
- The provider's groups keep CarlEgid's groups in step at every sign-in, through a map you write (provider group ->
  CarlEgid group): only the mapped groups change, your own groups and the SCIM ones are never touched, and a sign-in
  never makes anyone an administrator.
- Tests no longer depend on this computer's own settings (Strata, the engine selector, a pulled container image).

## G:001.0649 - 2026-12-10
- Cloud documents in your document search: Documents > "Add cloud documents" copies a OneDrive folder, a SharePoint
  document library, a Google Drive folder or a Confluence space into CarlEgid and indexes it like a folder on this
  computer. The copy is updated every hour (or as often as you choose): new and changed files come in, removed ones
  go away. Google Docs, Sheets and Slides arrive as Office files, Confluence pages as web pages. A file larger than
  `knowledge.connector_max_file_mb` (15 MB) is left out with a note; a service that refuses the sign-in shows a note
  and keeps the copy. Only the owner adds these sources, and only for a connector already turned on in Settings >
  Connectors (SharePoint and Confluence are new there, off by default). Tested only against simulated services.

## G:001.0648 - 2026-12-10
- The chat bar, in the browser and in VS Code: when the window or the panel is too narrow for all its icons, the
  last ones go to the next line whole. Before, in the browser some icons could overlap (the model's name over the
  effort button, with the side panels open), and in VS Code the whole row was shrunk until the icons became tiny.
  On one line whenever it fits, as before; Send stays at the bottom right.
- Action: update the VS Code extension (Settings > Integrations, or `bash scripts/install/install_vscode_extension.sh`),
  then reload the VS Code window; reload the browser page.

## G:001.0647 - 2026-12-10
- Security fix for shared document collections: when your groups limit which shared collections an account may use,
  that account can no longer open the files of a collection left out through a citation link. Before, the search
  hid them but the link still opened them.

## G:001.0646 - 2026-12-10
- The agents board: every agent session at work in your chats as a live card, with what it is doing now, the time,
  the tokens, how many lines it changed, its sub-agents and its `carlegid batch` item. From a card you open the
  chat, stop it, or answer a waiting permission in the chat's own dialog, with the same rules. Open it with
  "Agents board" at the end of the Agents-L list, the `/board` command or the `#/board` address. It asks the engine
  only while it is open and the page is visible.
- Action: restart CarlEgid after updating, then reload the browser page.

## G:001.0645 - 2026-12-10
- Server install in one command: `scripts/install/server_install.sh` builds and starts CarlEgid with Docker. It uses
  an NVIDIA GPU when the NVIDIA Container Toolkit is there (otherwise the CPU), and the Ollama already running on
  the server or its own. By default it listens only on the server itself; `--lan` opens it to the local network,
  where everyone signs in. Data stay in the `carlegid-state` volume; `--stop` keeps them, `--dry-run` shows what it
  would do. See docs/INSTALL.md, "Server install in one command".
- Docker images: at each start the container's settings follow the installer's choices (ports, LAN access, Ollama's
  address); everything else you changed in Settings stays.
- Action: only for the Docker server install: Docker Compose 2.24 or newer (Ubuntu: `docker-compose-v2`) and, for
  an NVIDIA GPU, the NVIDIA Container Toolkit. Nothing to do for a normal install.

## G:001.0644 - 2026-12-10
- Agents-L opens the list of the agents that can work (built-in and your own) even when none is at work, so its
  arrow is always there; Agents-W shows how many web agents are in use. Same in the VS Code chat bar.
- The memory clock can switch off and on again a model on CarlEgid's own llama.cpp server, as it does for Ollama.
- `carlegid batch tasks.txt --project PATH` runs many coding tasks at once: one chat, one git worktree and one
  branch each. The queue is sized by the free memory and model slots; `carlegid monitor` shows the progress, and
  pull requests are opened only with `--open-prs`. Your project folder is never touched.
- The Python SDK (`carlegid-sdk`) reaches version 1.0.0: its public API is now frozen and follows semantic
  versioning, with four tested examples in `integrations/python-client/EXAMPLES.md` (run a task, stream events,
  approve a permission step, batch).
- A worked example in `integrations/langgraph-example/` shows CarlEgid's coding and document tools inside a
  LangGraph graph through `carlegid mcp-serve`, with CarlEgid's permissions. Nothing changes in the engine.
- Action: restart CarlEgid after updating.
- Action: update the VS Code extension (Settings > Integrations, or `bash scripts/install/install_vscode_extension.sh`),
  then reload the VS Code window.
- Action: if you use the Python SDK, install it again: `pip install ./integrations/python-client`.

## G:001.0643 - 2026-12-10
- The memory clock shows a model on CarlEgid's own llama.cpp server as loaded, with its real countdown. Before, such a
  model always read "unloaded".
- Session containers (off by default): a project whose setup needs the Internet can add `setup_network: true` to its
  `.carlegid/sandbox.yaml`. Before the first command of a chat, CarlEgid shows the setup commands and asks you; with
  your OK they run once, in a short container with the network that can write only the project and its cache. With
  a no, the chat's commands stay in the usual sandbox and the card says why.

## G:001.0642 - 2026-12-10
- Agents-W shows how many web agents are working right now, like Agents-L, in the browser and in the VS Code panel;
  with none at work it shows no number.
- Commands on another machine over SSH (a chat bound to `ssh://...`) now follow the same permission rules as commands
  on this computer: allow rules, "always allow" and full access apply to them, so `carlegid run`, batch runs and the
  CI can use a remote folder. A command that deletes or overwrites files still asks first. To ask for every remote
  command as before, set `remote_workspace.command_approval: always`.
- Training: on video cards up to 8 GB the cache of dequantised weights is now off by default. It gave no speed there
  and used about 2.9 GB more video memory. `mlresearch.training_dequant_cache: on` brings it back.
- Editors (VS Code, JetBrains, ACP): the first words of an answer appear at once, and VS Code no longer rebuilds its
  certificate store for every new connection. A new option, `residency.prewarm_on_open` (off by default), lets the
  engine load the chat's model when a panel opens, only while the GPU is idle and never pushing another model out.
- The cloud step names OpenRouter as its provider (`<model>@openrouter`). Its daily budget is still 0 by default, so
  nothing is sent until you set an amount, and every hand-over asks you first.
- The GitHub Action can be pinned as `@v1` (the READMEs and the example workflows now use it).
- Action: to get the VS Code changes, update the extension: run `bash scripts/install/install_vscode_extension.sh`
  (or Settings > Integrations > "CarlEgid in VS Code"), then in VS Code run "Developer: Reload Window".
- Action: workflows that use the GitHub Action with `@main` keep working; to pin the version, change it to `@v1`.

## G:001.0641 - 2026-12-09
- Agents-W and Agents-L turn red and struck through when you exclude them with a click, like WEB, in the browser and in
  the VS Code panel. Before, with no model loaded, they stayed grey.
- Action: to get it in VS Code, update the extension: run `bash scripts/install/install_vscode_extension.sh` (or
  Settings > Integrations > "CarlEgid in VS Code"), then in VS Code run "Developer: Reload Window".

## G:001.0640 - 2026-12-09
- The chat bar has the WEB and Agents-W buttons inside it, beside Agents-L, in the browser and in the VS Code panel.
  They are no longer in the top bar. WEB turns green while CarlEgid uses the Internet; a click blocks the Internet for
  you, and the button turns red and struck through. Agents-W switches the MCP servers of the Internet on and off in the
  same way; only the owner sees it.
- The chat bar has no separate "Add context" button any more, in the browser and in VS Code. It is in the paperclip
  and camera menu (the browser's menu gains "Add context or an agent (@)"), and typing @ still opens the list.
- The "Internet blocked" pill under the chat bar is gone: the red WEB button says the same thing.
- Action: to get the new VS Code panel, update the extension: run `bash scripts/install/install_vscode_extension.sh`
  (or Settings > Integrations > "CarlEgid in VS Code"), then in VS Code run "Developer: Reload Window".

## G:001.0639 - 2026-12-09
- The cloud as the last step of the escalation (`agent.escalation_cloud`, off by default): when a coding turn is still
  stuck after the bigger local model took over (or no bigger local model exists), the last entry of
  `agent.escalation_models` may be a remote model with your own key (for example an Anthropic model). It is reached
  only after the local steps, it asks first (`agent.cloud_approval: ask`, with what would be sent, the price and
  today's spend), and it hands the turn back to the local model after `agent.cloud_max_steps` steps. Secrets are
  masked and every request is logged.
- A daily cloud budget: `agent.cloud_daily_budget` in `agent.cloud_currency`, with the prices per million tokens you
  declare in `agent.cloud_prices` (empty on purpose: no price is ever guessed). With the budget at 0 or no price the
  cloud step never runs. The spend is counted from the provider's own usage and kept in `data/cloud_spend.json`;
  Settings > Programming shows today's spend against the budget.
- "Never leaves this computer": a switch per project (the project dialog, or `never_leaves: true` in the project's
  CarlEgid.md) and a global one (`agent.never_leaves`). It wins over everything that could send a chat out: the cloud
  step, expert calls and remote models. A chat that read health, legal or financial files always asks first.
- A turn that used the cloud says so on the answer: which model, why it escalated, the tokens, the cost and today's
  spend; a turn refused the cloud says why. The same facts are in the Live metrics call rows ("Left this computer")
  and in `carlegid monitor`. The chat bar is unchanged.
- Settings > Models and engines redrawn: first an overview (tasks ready, in use now, measured on this computer,
  decisions waiting for you), then the tasks grouped by what they are for, one card each with its state in words and
  colours, its model and engine. With the engine selector on, the engines measured on this computer for a chat model
  are shown as bars beside its choice, the one in use marked; a measured proposal shows the same bars.
- The terminal chat and the editors that speak the Agent Client Protocol (Zed and others) catch up with the web
  interface: `--fork-session` and `/fork` copy a chat at its last message; `/commands` lists the chat's file commands
  and skills and `/<name>` runs one; `--worktree` and `/worktree` give a task its own git worktree (merge or discard
  only after a typed yes); `/rewind` restores a restore point after a typed yes; `/compact` summarises the
  conversation now; `/tasks` lists and stops the chat's background tasks. ACP editors can now reopen a past chat.
  The comparison with Claude Code and Codex CLI behind this is in docs/research/2026-12-09-workflow-parity.md.
- The GitHub Action in one line (`uses: OWNER/CarlEgid_MCB/integrations/github-action@main`), with a second ready
  workflow: label an issue `carlegid` and CarlEgid works on it on a new branch, then the workflow opens a pull
  request (only your own label starts it; nothing is merged). Both workflows now keep the work when CarlEgid was
  refused an action it asked for (exit code 2: nobody answers in CI). The action's README says how another of your
  repositories can use it, since this repository is private. Both were tried on a throw-away repository:
  docs/research/2026-12-09-github-action.md.
- One container per coding session (`sandbox.session_container`, off by default). With Podman or Docker installed,
  the commands of a coding chat (tests, scripts, the terminal) run in one container kept for the whole session, from
  the image the project declares: `.devcontainer/devcontainer.json`, else `.carlegid/sandbox.yaml` (image, read-only
  folders, variables, setup commands), else `agent.sandbox_container_image`. The container has no network, no
  capabilities and limited memory; it stops when idle, when the chat is deleted and when CarlEgid stops. An image is
  never downloaded by CarlEgid: when it is missing, the chat says the command that gets it. When a command cannot run
  there (it needs the GPU, a folder outside the project, some websites, another program of this computer), it runs in
  the usual sandbox and its card says why. Settings > Programming shows the state, each project's image and the
  running containers; the Live metrics show them in the Machine group.
- Live metrics: when Ollama does not answer (or answers too slowly), the "Models loaded now" box says so instead of
  showing no model; "Who holds the GPU" says no request is using it instead of "the GPU is free" (another program may
  still use it); a chart with a single measure shows a dot instead of nothing.
- Fix: `carlegid ... --output-format json` gives as "result" the last answer CarlEgid saved. Before, a turn that
  started over printed its first draft and the final answer joined together.
- Fix: stopping CarlEgid no longer reads as a crash at the next start. The log said "the previous engine ended without
  a clean shutdown" after every normal stop, because the web server ended the process before the clean end was
  written.
- The main database gets one new column (projects.never_leaves), added automatically at the start; the previous
  version reads the database as before.
- Action: optional. To try one container per coding session, install Podman (or Docker), get an image (for example
  `podman pull docker.io/library/python:3.12-slim`, about 43 MB) and set `sandbox.session_container: true` in
  `config/settings.local.yaml`; the manual (docs/manual/configuration.md, "Session container") explains
  `.carlegid/sandbox.yaml`.
- Action: optional. To use the cloud step, put your provider's key in `data/secrets/` or its environment variable,
  then set in `config/settings.local.yaml`: `agent.escalation_cloud: "on"`, the remote model as the last entry of
  `agent.escalation_models`, its prices in `agent.cloud_prices` and a daily budget in `agent.cloud_daily_budget`.

## G:001.0638 - 2026-12-09
- New page More > System > Live metrics: every model call as it happens (how fast it writes, how long the first word
  takes, how much of the prompt came from the cache, how many drafted words were accepted), then the machine (GPU,
  video memory, power, temperature, RAM) and the state of every engine (Ollama, llama.cpp, vLLM, colibrì, Strata).
  Each figure turns green, amber or red with the reason in words. The page refreshes on its own. A figure nothing
  has measured yet says "unknown" (an answer sent in one piece through /v1 has no separate reading and writing
  time, so its writing speed stays unknown rather than guessed).
- `GET /metrics` (with `telemetry.prometheus: true`) now publishes every model call under vLLM's metric names
  (`vllm:time_to_first_token_seconds`, `vllm:kv_cache_usage_perc`...), so dashboards made for vLLM work with
  CarlEgid; CarlEgid's own figures are under `carlegid:` names. A ready Prometheus configuration and Grafana
  dashboard are in `docs/monitoring/`.
- New terminal command `carlegid monitor`: the same live view in a terminal (speed, memory, running turns, the last
  API requests), refreshed every 2 seconds; `--once` and `--json` print one snapshot for a script. It only reads.
- Strata can be one of CarlEgid's engines (`remote_models.strata`, off by default): CarlEgid starts and stops a local
  `strata serve` like its own llama-server, counts its memory, and offers it in the engine selector. A Strata pack
  (`.strata`, another quantisation) can be declared `same_as` a model CarlEgid already has, so the calibration
  measures the two against each other. Nothing is chosen without your Accept.
- DFlash 2 drafting for llama.cpp: a small drafter model that proposes several words at a time, declared with
  `draft: {type: dflash2, path: ...}` in `llamacpp.local_models` (needs llama.cpp b13043 or newer). CarlEgid measures
  it separately for chat, code, edits and long documents, and keeps it only where it is at least 10% faster on this
  computer (`llamacpp.draft_rule`, `llamacpp.draft_min_gain: 0.10`). Requests to `/v1` that carry tools count as
  code. The drafter's video memory is counted when the model is placed on the GPU.
- The engine for your graphics card: when no llama.cpp build is installed, the installer's one plan lists the
  official build for this computer's card with its size and licence (MIT), fetched with the rest after the one
  question (`--no-llamacpp` skips it). The first-run guide and Settings > Models offer the same build behind a
  "Get the official build" button; nothing is downloaded until you confirm, and a build in use is never replaced.
- Every graphics card is read: AMD cards and APUs such as Strix Halo (dedicated plus shared memory), Intel Arc,
  NVIDIA DGX Spark's unified memory, and several NVIDIA cards at once (llama.cpp splits the model by each card's
  free memory, only with the options its build lists). Settings > Models, Live metrics and `carlegid monitor` show
  every card. These paths are tested on simulated hardware only; a computer with one NVIDIA card runs exactly as
  before. An integrated Intel GPU whose memory cannot be read is not listed beside a dedicated card.
- Fix: the llama.cpp update check finds the newest build again (GitHub's "latest" release had become a pointer
  to the nightly tag).
- Settings > Coding clients > "Check this client" and `carlegid connect <client> --check`: the model list, one
  short prompt and one tool call, sent the way that client sends them (Chat Completions, Responses or Anthropic
  Messages), each step with its time and a verdict in plain words. It runs the model, so only on your click.
  `carlegid connect` lists the clients and `carlegid connect <client>` prints its ready configuration (the key
  masked unless `--reveal`).
- Desktop icon: `scripts/install/install_desktop.sh --desktop-icon` puts an icon on the desktop that opens CarlEgid in
  a tab of the default browser, and starts CarlEgid first (with a notification) when it is not running.
  `--remove` takes the icon away too.
- A dated research note compares CarlEgid with Strata and records the measures taken on the owner's laptop:
  `docs/research/2026-12-09-strata-compared.md`.
- docs/CLAIMS.md has its first measured results, each under a plan committed before its run, with its interval and
  what went against CarlEgid: fine-tuning against Unsloth (QLoRA on Qwen3-1.7B) and questions on private documents
  with citations against Open WebUI. The coding comparison against OpenHands is planned as a one-hour pilot (4
  tasks) and will be listed whatever it shows. The scripts that ran them are in `scripts/bench/`
  (`finetune_vs_unsloth.py`, `rag_vs_openwebui.py`, `coding_vs_openhands.py`).
- The GitHub page (README) has a "What's new" section, a "Measured so far" table that quotes docs/CLAIMS.md, and
  lists the new pages and engines.
- Action: to get the desktop icon, run `scripts/install/install_desktop.sh --desktop-icon` once.
- Action: in VS Code, run `scripts/install/install_vscode_extension.sh` again so the chat bar's engine menu lists
  Strata.
- Action: optional. To use Strata, install it from its own site, then set `remote_models.strata.enabled: true` and
  `model_path` (the run configuration `strata launch` wrote in `~/.local/share/strata/install`) in
  `config/settings.local.yaml`.
- Action: optional. For a llama.cpp drafter, add `draft:` to the model in `llamacpp.local_models` and keep llama.cpp
  at b13043 or newer (Settings > Models > llama.cpp > Check for an update).

## G:001.0637 - 2026-12-08
- New page Settings > Models and engines: one row per task (chat, coding, vision, document search, reranker, PDF
  reading, transcription, voice, audio separation, images, video, music). Each row says which model and which engine
  does the work, whether it is installed and in use, and offers the choice where there is one (Automatic or a given
  engine).
- The engine selector (`engines.selector`, off by default) is also in the chat bar: the model menu shows each model's
  engine and lets you choose it, in the browser and in VS Code (`/engine`). Models served by colibrì or vLLM are
  shown as staying on this computer.
- Engine calibration (`engines.calibration`, only with the selector on): after the GPU has been free for 10 minutes,
  CarlEgid measures the engines that can serve the same model weights. When one is clearly faster it is proposed in
  Settings > Models and engines with the measured speeds; nothing changes until you press Accept. If an engine you
  accepted later measures slower, the page proposes going back. The calibration never unloads another program's
  Ollama model (it waits instead) and never records a speed under the wrong engine. Measurements are kept in
  `data/engine_calibration.json` and taken again after 30 days or a new engine version.
- Settings > Models and engines proposes a better coding model when the coding bench measured one clearly better on
  this computer (more tasks solved on the same tasks, no more false "done" claims, a statistical check that it is
  not chance, and the model must fit in memory), with both models' numbers. Accept makes it the coding model (a copy
  of the settings file is kept first); nothing changes before. `scripts/bench/import_bench_results.py` brings in
  results measured in another copy of CarlEgid.
- A GGUF file declared `same_as` an Ollama model in `llamacpp.local_models` (for example Qwen3.5-9B with its MTP
  head, measured here 45-55% faster at writing) becomes that model's llama.cpp engine: the calibration measures it
  and proposes it. It must have the same quantisation; the proposal says it is another file of the model.
  CarlEgid's own embedding model no longer makes the calibration wait as if it were another program's.
- Coding turns in a temporary chat now keep their checks: before, they lost the verification (no tests before and
  after the edits, no final check), could not edit a project in the system's temporary folder, and the integrity
  check reported a false tampering of the audit log.
- Settings > Release unloads only CarlEgid's own Ollama models: Ollama is shared, and another program's models are
  no longer touched. The reranker's server and the Granite-Docling worker can be released there too.
- Granite-Docling and Parakeet on the GPU never start during an image generation or a fine-tuning run, and are
  stopped first when a generation or a chat model needs the GPU memory (a page or a transcription in progress is
  never interrupted). The first search with the llama.cpp reranker waits for its server at most the search's time
  limit, then answers in the usual order while the server finishes starting. Parakeet's default model folder is
  taken from `paths.models_dir`.
- A Media studio job or a scheduled tool call that is stopped now ends every program its tool started.
- Fewer pauses while CarlEgid works: the chat's shell and its background commands, the Python kernel, remote (ssh)
  commands, every video and audio editing step, speech conversions and the OCR of scanned pages now start their
  programs from a worker thread. Each start used to stop every chat's stream for about 40 ms (a 300-page scan for
  about 23 s in all); now about 1 ms.
- The CPU lane never takes a model another chat is running on the GPU, and the log says why the lane was not used.
- The coding agent no longer picks a technology's instructions because its name appears inside a file path (for
  example `tests/docker_utils.py` no longer means Docker). Code complexity probes measure CPU time, so a busy
  computer no longer makes code look slower than it is.
- `mcp-serve --http`: a client sees each message of a long answer as it arrives. Programs run in the sandbox use
  the sandbox's own temporary folder.
- Measured: Qwen3-Embedding-0.6B against bge-m3 for document search: the same quality, about 3.4 times slower on
  the CPU, so bge-m3 stays.
- Action: to see the engine in VS Code's chat bar, run `scripts/install/install_vscode_extension.sh` again and
  reload VS Code.
- Action: to have the MTP file measured as qwen3.5:9b's llama.cpp engine, add `same_as: qwen3.5:9b` to its entry under
  `llamacpp.local_models` in `config/settings.local.yaml` (Settings > Models and engines, engine selector on).

## G:001.0636 - 2026-12-08
- When Parakeet is switched off (the default), CarlEgid no longer loads its code at start-up: start-up loads exactly
  the same parts as before G:001.0634. A new test checks that the features that are off (Parakeet, the llama.cpp
  reranker, Granite-Docling, the media helpers) are never loaded at start-up.

## G:001.0635 - 2026-12-08
- Tests only, no change for the user: 13 tests that sometimes failed on a busy computer are now steady. Some measured
  time on the wall clock (now the CPU time or a fixed number of calls), some depended on the minute changing during
  the test (the clock is now frozen there), one wrote two files in an order that the engine's start-up could catch
  half done. Under heavy load they passed 10 runs out of 10 (the ones that failed before: 8 or 9 out of 10).

## G:001.0634 - 2026-12-08
- New tool `separate_audio`: splits a song into vocals and instrumental (BS-RoFormer) or into vocals, drums, bass
  and other (htdemucs), on the GPU when it is free, otherwise on the CPU, with the network off. The model weights'
  licence is unclear: CarlEgid says so the first time, and it is for personal use. The music agent's stems and
  karaoke and the Media studio use the same tool.
- Granite-Docling v2 can read hard documents: tables come out as tables, formulas as LaTeX, two columns in the right
  order, scans with far fewer errors than Tesseract. Off by default (`knowledge.granite_docling`): it is slow on the
  CPU (minutes per page), fast on a GPU with 3 GB free.
- Parakeet-TDT-0.6B-v3 can transcribe speech instead of faster-whisper (`speech.stt_parakeet: off | fast | accurate
  | both`, off by default). On Italian test clips it made as few errors as faster-whisper large-v3 (8 words in 100,
  against 18 for small) and was about 14 times faster than large-v3 on the CPU.
- Document search can reorder its results with Qwen3-Reranker through CarlEgid's own llama-server: in a test of 35
  questions the right passage came first more often (MRR 0.897 -> 0.983). On the CPU it takes about 1.5 s a passage,
  so `knowledge.reranker: auto` uses it only when `knowledge.reranker_gpu_layers` is not 0;
  `knowledge.reranker: llamacpp` uses it on the CPU too. Searches are as fast as before by default.
- The cache cleanup page offers the reranker's log.
- Action: `requirements/media.txt` is new: the audio separation and Granite-Docling run in the optional environment
  `carlegid_media`. Create it with `~/miniforge3/envs/chatbot_agent/bin/python -m venv --system-site-packages
  ~/miniforge3/envs/carlegid_media`, then `~/miniforge3/envs/carlegid_media/bin/python -m pip install -r
  requirements/media.txt` (docs/INSTALL.md, "Optional: the media environment").
- Action: the models are never downloaded by CarlEgid. Put them in the models folder (`paths.models_dir`):
  `BS-RoFormer-vocals` and `htdemucs` for the separation, `granite-docling-v2-500m`, `parakeet-tdt-0.6b-v3`
  (it runs in the `carlegid_vllm` environment), `Qwen3-Reranker-0.6B` (the GGUF
  ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF). docs/manual/capabilities.md lists each one.

## G:001.0633 - 2026-12-08
- First part of the engine selector, still switched off (`engines.selector: false` in Settings): CarlEgid now knows
  which engines can serve the same model (Ollama, llama.cpp, colibrì, vLLM), can start and stop the colibrì and vLLM
  servers it launched itself, and keeps a per-model engine choice in `data/engine_preferences.json` ("Auto" keeps
  exactly today's choice). The page to choose and the button in the chat bar come in the next updates.
- Local GGUF models (`llamacpp.local_models`) can use the prediction head built into the model file (MTP), which makes
  replies faster with no second model: write `draft: {type: mtp}` under the model. When the file has no such head,
  when llama.cpp is too old or when it serves more than one chat at a time, CarlEgid says so in the log and runs the
  model without it; with the MTP draft on, the model reads text only (its image reader is not loaded).
  docs/manual/configuration.md shows Qwen3.5 9B MTP and Qwen3.6-35B-A3B for coding.
- The backup keeps the engine chosen per model; the record of the engine processes CarlEgid started is not
  backed up and never offered for cleanup.
- Tests no longer read the local GGUF models written in this computer's own settings.

## G:001.0632 - 2026-12-08
- vLLM on this computer is a local engine, like colibrì: Settings > Models > "vLLM server (on this computer)", off by
  default (`remote_models.vllm`, address http://127.0.0.1:8787/v1, loopback only). Its models appear as
  "<model>@vllm"; nothing leaves the computer, so confidential chats no longer ask before using it, and its requests
  queue with image, video and music generation on the GPU. docs/CLIENTS.md has the tested start command. vLLM keeps
  its VRAM from start to stop: it cannot share an 8 GB card with an Ollama model.
- colibrì and vLLM now receive the reasoning choice of the turn (colibrì: low / medium / high, or thinking off; vLLM:
  thinking on or off), as Ollama models do. Before, colibrì never reasoned when used from CarlEgid.
- CarlEgid's llama.cpp server places the experts of a Mixture-of-Experts model by what they bring: the layers that
  run several times per token (looped models such as Inkling-2-Mini) go to the GPU first. When the copies of the
  experts kept in RAM would not fit in the VRAM, it adds `--no-op-offload` by itself (`llamacpp.op_offload: auto`);
  without it Inkling-2-Mini did not even load on 8 GB. Ordinary MoE models get exactly the same command as before.
- The latency benchmark approves permissions with a decision the engine accepts (it sent one the engine refused).
- Two tests no longer depend on timing or on the owner's own settings.

## G:001.0631 - 2026-12-08
- Voice commands (slower, faster, shorter, longer, normal speed) also in Portuguese, Russian, Chinese and Japanese.
  The interface hints in those languages now quote the phrases in the language itself. A message that only mentions
  speed or asks for more detail ("why is light faster than sound?", "more details") still goes through as a normal
  message.
- CarlEgid recognises Dutch messages too (its own common words, none shared with another language).
- 37 more internal code paths take only the services they use (44 left the whole set, now 7: the start-up and the
  three parts that hand every tool its services). No change in behaviour.
- A test of /v1/completions that failed about once in six runs under load now waits for the app's background work.

## G:001.0630 - 2026-12-08
- The interface speaks seven more languages: Polish, Swedish, Greek, Romanian, Czech, Hungarian and Ukrainian (Settings >
  General > Language), every string translated. They are machine translations not yet reviewed by native readers:
  reports of wrong words are welcome.
- Voice commands (slower, faster, shorter, longer, reset, stop, continue) work in those languages and in Dutch and
  Korean too; Japanese and Korean commands with accent marks are now recognised.
- CarlEgid recognises Polish, Swedish, Romanian, Czech and Hungarian messages, and the keyboard layout suggests Greek,
  Ukrainian, Czech, Hungarian, Polish and Romanian.
- Lighter start: the engine reads only the phrase lists of each language at start-up (17 languages: about 8.6 MB and
  42-68 ms, against 16.5 MB and 69-100 ms for the 10 before); the rest of a catalog is read when needed. The
  interface downloads a language only when it is chosen.

## G:001.0629 - 2026-12-08
- Training page > Parameters: the compute precision (bf16 or fp16) and two LoRA initialisations, PiSSA and OLoRA. The
  adapter of such a run is converted back to a plain LoRA for the original model, so export, merge and evaluation work
  as before. Asking for FP8 training gets the reason it is not offered (this GPU generation has no FP8 units). All
  opt-in; without them a run is exactly as before.
- Settings > Steering shows how much VRAM a steered model takes, also with the layers kept in bf16
  (`steering.nf4_keep_bf16`, still off until its speed is measured).
- Settings > Health shows how far each check's evidence goes (off, configured, executed, checked, verified, not
  checked), with a legend and the counts.
- Converting a photo writes only the metadata it decided: the orientation is applied to the pixels, GPS only with
  `keep_gps`, the profile kept when it matches; the decoder's XMP and comments are no longer copied by mistake.
- Subtitles: ASS and SSA files are read, written, shifted, merged and converted to and from SRT / VTT.
- Camera frame labels (`interface.camera_frame_labels`, off): the frame of now also says how old the earlier frames
  are; the A/B that decides is planned in eval/plans/f061-frame-labels.yaml.
- The list of a chat's turn traces has a typed response; 58 internal code paths now take only the services they use.
- The Python SDK (`carlegid-sdk`) declares the MIT license in its metadata; building it needs setuptools 77 or newer
  (pip fetches it on its own).

## G:001.0628 - 2026-12-07
- The GitHub page (README.md) is rewritten: what CarlEgid does with an example for each function, quick start, how
  it is reached (Python library, MCP server, HTTP API, optional web interface: each claim checked in the code), its
  anatomy and how a request flows through it (diagrams), modularity and scale as far as they are built, a short
  manual, the security model, what is not implemented yet, the third-party licenses and the disclaimers. Pictures
  and screenshots come from a throw-away instance with demo content.
- A user manual in docs/manual/ (install and run, library and API, MCP, interface, capabilities, training,
  configuration).
- CarlEgid's own code is released under the MIT License (LICENSE). docs/THIRD_PARTY_NOTICES.md lists every vendored
  file, package, program and model family with its license; the license texts of the vendored JavaScript libraries
  and fonts are now included next to them. The VS Code extension's manifest says MIT.

## G:001.0627 - 2026-12-07
- The accounts' data folder has its new name, `accounts`. It is renamed automatically at the first start; a link
  with the old name stays, so going back to the previous version still sees the same files. If both folders exist,
  nothing is moved and Settings > Health shows both paths. On a drive that does not allow links, the folder keeps its
  old name and keeps working. Backups now hold `accounts/`, and older backups still restore into it.
- Settings > Updates can follow a history that GitHub rewrote: when every commit of this copy has its rewritten twin
  on GitHub, the update moves the copy to the new history and keeps the old one under a saved reference
  (`refs/carlegid/before-rewrite/...`). A copy with commits of its own is never moved and stays "diverged" as
  before. The page lists the files the new history does not have. docs/UPDATES.md, "A rewritten history", explains
  the rule and the manual command for copies older than this version.

## G:001.0626 - 2026-12-07
- Unused code is removed or switched off:
  - Unused chat features that were off since the first version are removed. An older client that still sends their
    field keeps working: it is ignored. The database keeps its tables, so the previous version still reads it.
  - The memory's extraction prompt is 15 % shorter; "someone's home" is still kept as a place (`memory.home_place`).
    One unused answer check is off; the "me or X?" comparison check stays (`agent.answer_comparison_swap_check`).
  - Two unused settings sections are gone. An old local settings file that still has them starts as before: they are
    ignored. The few settings of theirs still read by the engine moved to `presence`, `virtual_context` and `agent`
    with the same defaults (off).
  - Settings > Health says if data of an earlier version are still in the data folder; it never moves or deletes them.
- The first answer after a start is as fast as the next ones (it was up to 0.8 s slower and held the engine for up to
  0.4 s): what that answer loaded is now loaded in the background at start-up (`performance.warm_turn_path`). The
  archive's search index of a long chat is updated off the engine's main loop. A new offline bench measures the
  engine's own time per turn (`bench/latency/engine_overhead.py`).
- Settings > Health shows one heading per group.

## G:001.0625 - 2026-12-07
- A fine-tuned model can be exported in NVFP4 (4-bit floating point, the compressed-tensors layout that vLLM loads):
  Training page > Export > "Merged, NVFP4 for vLLM", the finetune_run export tool, or
  `train_lora.py --route nvfp4`. Weights only; embeddings, norms and the output layer stay 16-bit. It runs on the
  CPU in seconds (a 0.6B model: 1.7 GB -> 1.0 GB in about 15 s) and needs no extra package. The folder is meant for
  vLLM or other NVFP4 runtimes, not for Ollama. FP8 training is not offered: this GPU generation has no FP8 units.

## G:001.0624 - 2026-12-07
- When a coding turn does not finish (step or time limit, stop, error, crash, failing tests after the last change, an
  unmet requirement, a refused action), the delivery report and the Run page show "What is missing and how to
  resume": the reason, the requirements and todos left, the last failing test or command, the refused actions, the
  actions whose outcome is unknown, and the exact message to continue. Continue sends it in the same chat; Copy and
  Download task state are there too. A finished turn shows nothing new.
- Settings > Health has a new "Common blockers" section: the GPU held by a generation, a training run or other
  programs (named, nothing is stopped); the permissions refused in the last 24 hours, per tool; an update that failed
  or cannot be installed, and whether the release signature can be checked. A missing model was already shown.
- The support bundle opens in a preview first: you see exactly what will be saved (secrets already removed) and
  choose Download or Cancel.
- Tests only: the route tests make their network accounts with invites off (they ship on since G:001.0622), and two
  tests no longer depend on today's date or on an old function name.

## G:001.0623 - 2026-12-07
- Spreadsheets CarlEgid writes (the sheet export to .xlsx and the spreadsheet tool) now store the value of each formula
  next to it, so programs that do not recalculate (pandas, previewers, openpyxl with data_only) show numbers instead of
  empty cells. Covered: arithmetic, text joins, comparisons, references across sheets, SUM, AVERAGE, MIN, MAX, COUNT,
  ROUND, IF and ABS. Other formulas keep no stored value, as before; Excel and LibreOffice still recalculate everything
  when they open the file. A division by zero is stored as #DIV/0!, as Excel shows it.

## G:001.0622 - 2026-12-07
- CarlEgid compared with colibrì, another local assistant (docs/research/2026-12-07-colibri-compared.md). What it has
  that CarlEgid lacked is now here, each part off until switched on:
  - colibrì can be used as a local model backend (Settings > Models > Sources, remote_models.colibri).
  - Image edits through the OpenAI-style address `POST /v1/images/edits`, on the same path as the edit_image tool.
  - A `/metrics` page for Prometheus (telemetry.prometheus).
- Where a turn's time went: the Run page shows a bar with waiting, reading the prompt, writing, tools and overhead.
- A notice when a newer CarlEgid is on GitHub: checked at most once a day, in the background, and only when the WEB
  button allows it. Off by default (updates.notify).
- Team channels: members can attach up to 5 files of 25 MB to a message. Groups now also limit which shared document
  collections an account can list and search.
- MCP clients can run an agent in the background with `ask_agent`. They get a job handle and can follow or stop the run
  with `ask_agent_status` and `ask_agent_stop`.
- A chat turn reads the chat once instead of about twenty times, and the situation model reads each message once. On a
  chat of 896 messages this went from 1.2 s to under 50 ms per turn.
- The start-up and the coding tools no longer block the engine while they start child programs.
- Converted photos leave out the GPS position unless you ask to keep it, so they can be shared safely. The other photo
  details and the colour profile are kept.
- Training:
  - The QLoRA base can be chosen: NF4 or FP4, with or without double quantisation, or 8-bit.
  - A dataset made on the Synthetic data page can be published to a private Hugging Face repository.
  - Preference pairs can be built from the chats' thumbs up and down.
  - torch.compile is available as an option (off until it is measured on the GPU).
  - Vision models can be exported with their projector and served locally.
- Many smaller fixes: dashboards on SQL connectors draw their charts again, CLI consent questions reach the terminal
  again, a delegated run where every tool failed is no longer accepted as finished, and documents with no text are
  never sent whole to the OCR engine.
- Many checks run on a separate staging copy of CarlEgid (ports 8783-8785), never on your live chats. The long GPU
  measurements wait until the GPU is free and give way while you chat.
- Launch preparation (docs/research/2026-12-07-launch-decisions.md):
  - The proof of a patch is checked again whenever the Run page, its export or its diagnostic bundle is read. If a
    file changed after the delivery (by hand, by a rejected hunk, by a later turn), the proof shows "stale" instead of
    staying green. The chat card says "at delivery".
  - The delivery report has "Review the changes", to accept or reject each hunk or file.
  - A file, command or host you deny is not asked again in the same turn when another tool tries it
    (agent.denial_memory, on).
  - An earlier "reply only with OK" can be marked as expired in later turns (agent.one_turn_format_note, off until it
    is measured).
  - Before a database schema changes, CarlEgid copies the database to data/backups/pre_migration (the 3 newest copies
    are kept). docs/UPDATES.md explains how to go back with code and data.
  - When config/allowed_signers has no release key, the installer, `carlegid update` and Settings > Updates say
    "Release signature: not checked". This blocks nothing.
  - Release archives take their version from the archived commit, and a RELEASE file names the commit. The Docker
    image no longer takes local copies of your settings or the agents' work folders.
  - An account created from the local network now needs your invite code by default (server.registration_invites).
  - docs/CLIENTS.md has a table of what each client supports.
- The AI notice for network users is rewritten in every language. The avatar step is called "Avatar instance".
- LlamaFactory recipes: `train_lora.py --recipe FILE.yaml` reads a LlamaFactory YAML file as the run's settings. Rows
  that are also in the evaluation set or the coding benchmark are left out of training.
- QLoRA runs are evaluated again on the bf16 base after training, when the memory allows (mlresearch.training_eval_bf16).
  Keeping some layers in bf16 when a model is loaded in 4 bits stays off until its speed is measured
  (steering.nf4_keep_bf16).
- Action: if people on your network should be able to sign up without an invite code, set
  `server.registration_invites: false` in config/settings.local.yaml (Settings > Users and network).

## G:001.0621 - 2026-12-01
- Matrix channel: sign-in with OAuth 2.0 on servers that use the new Matrix authentication service, and the access token
  renews by itself. Before, an expiring token had to be entered again by hand.
- PrusaLink: old MK3 printer firmware that only accepts an API key can use it. This is an option, off by default; digest
  sign-in stays the default.
- Merged export can choose its quantisation by measure (opt-in). Each candidate GGUF type is measured by perplexity, and
  the smallest one within 2% of f16 is kept. On Qwen3-1.7B that is Q5_K_M (+0.35%), while Q4_K_M is 6.2% worse.
- SimPO and DPO compared on Qwen3-1.7B with the same preference pairs:
  - SimPO ranked more held-out pairs right (0.80 against 0.70) with 9% less GPU memory, in 40% less time.
  - It was one run, so the default does not change yet.
- A tuned model can be checked against its base on the frozen evaluation set before it is kept. The result is shown as
  advice.

## G:001.0620 - 2026-12-01
- Artifacts have a new kind, "List": a long numbered list shown as a page with a count per part, filters by status, search
  and an index. The assistant can make one from chat. The owner has a "What is left in CarlEgid" page (Artifacts > "+"),
  built from TODO_LIST.md and refreshed when the list changes.
- The owner's answers of 2026-12-01 are built, each one off until it is switched on or measured:
  - Signed releases. Settings > Updates and the installer can check that a release was signed with the owner's own SSH
    key. Off until the key is added (docs/UPDATES.md, "Signed releases").
  - OAuth for `carlegid mcp-serve --http`, following the MCP authorization rules. A program asks, the owner approves it
    on a CarlEgid page, and the program gets permission for a limited time that can be withdrawn. API keys still work.
    Off until switched on (integrations.mcp_serve.http_oauth).
  - The impasse rule for work turns (agent.impasse_rule, off). Three identical failed commands, red test runs or undone
    edits make the turn change approach or ask.
  - 26 cases where the coding agent must refuse, or must help, written for the owner's approval (eval/coding_refusal/).
  - A study of what a hosted CarlEgid with accounts would need (docs/research/2026-12-01-managed-service.md).
  - The installable web app (PWA) checked, and its manifest fixed.
- Measured and checked:
  - Choosing the right tool: in a live test on 80 cases it picked the right tool for 92.5% of ordinary requests.
  - Reading web pages on the real network: the time per turn is measured.
  - Medical image files are anonymised safely: on 167 sample files there are now 0 crashes, against 5 before, and 0 false
    failures, against 22 before.
  - GIMP to Krita conversions keep the blend modes exactly.
  - Stopping or crashing under load and resuming repeats no action, checked with two chats at once.
  - Patch control is checked end to end: edit, the user's own edit, accept a hunk, restart, undo.
- Training runs can be compared side by side (data, seed, settings, memory, speed, time, energy), and "repeat with one
  change" makes a new run from an old one.
- The coding benchmark:
  - can run through the Python SDK (--transport sdk);
  - can keep measures on a test engine (--keep-measures);
  - writes a waste report with the pass rate after every run.
  A reproducible evaluation package can be built (scripts/release/eval_package.py).
- The model list no longer shows models that can only make embeddings.
- Adding an MCP server from the web catalogue now asks for its key in CarlEgid's own dialog, and the key stays hidden
  while you type it. Before, the browser's own prompt asked for it and showed it in clear.
- Polish, Swedish, Greek, Romanian, Czech, Hungarian and Ukrainian are ready in the engine (PDFs, web search regions).
  The interface in those languages is still to come.
- Two settings, both off: learning from the user's own edits (agent.learn_from_user_edits) and finding the right files
  for renames and splits (agent.localization_refactor).
- Optional: if GNU Octave is installed (with its signal, control and statistics packages), the octave_run tool uses it.
  The tool is tested with the real Octave.

## G:001.0619 - 2026-11-30
- Training with CarlEgid's own engine is about 8% faster again. On this computer (Qwen3-1.7B, default settings) a run
  trains 2,141-2,170 tokens per second against 1,981-2,017 with G:001.0618, with the same loss. Every idea left from
  the study of how Unsloth trains was written as CarlEgid's own code and measured; each one is in
  docs/research/2026-11-30-trk2-A.md to -F.md:
  - LoRA dropout is now applied inside the adapters' own matrix products. It cost 8.8% of the speed and now costs
    1-2%.
  - The 4-bit weights are unpacked in one step that gives exactly the same numbers as bitsandbytes, and the unpacked
    copies are kept in the GPU memory the run leaves free (1.1 GB here). If memory runs out, this cache is given
    back first and the run goes on.
  - Qwen3's q / k normalisation and its rotary step run as one step: a little faster, 285 MB less memory with the
    layers kept.
  - The loss is now exact when the model is already very sure of the right token. Before, its loss and its gradient
    were rounded to zero there.
  - The NaN check of 0618 now runs on the GPU without waiting; the step waits for the processor 2 times instead of 9.
- Merged export (lora_merge.py) has a new option `--rounding stochastic|float32`. The default stays as before: it
  measured best on a 100-step adapter, while stochastic rounding was better only on a 20-step one.
- Moving part of a run's memory to RAM can now be done layer by layer. It measured as a tie on this GPU, so it stays
  off.
- The training measurement now keeps layers the way a real run does. Its earlier figures with layers kept are not
  comparable with the new ones.
- The interface now carries the right version number. With 0618 it still said 0617.

## G:001.0618 - 2026-11-30
- Training is much faster with CarlEgid's own engine (carlegid_triton). On this computer (Qwen3-1.7B, default
  settings) a run trains 1,949 tokens per second against 1,287-1,351 this morning, with the same loss
  (docs/research/2026-11-30-training-engine-measured.md). Two reasons:
  - CarlEgid's fast training steps were skipped whenever LoRA dropout was on, and it is on by default (0.05). They now
    do the dropout themselves.
  - The layers that fit in the free GPU memory are no longer computed twice. This is the new default
    (Settings key `mlresearch.training_recompute: auto`; `all` keeps the old way). The run uses more GPU memory (5.2 GB
    instead of 2.2 GB here), only what was free when it started.
- If a run runs out of GPU memory because of this, it does not fail: it goes back to the old way from that step on,
  and its log says so.
- A training step whose numbers become invalid (NaN or infinite) is now skipped instead of spoiling the whole adapter;
  three in a row stop the run with the reason and advice. Before, the run went on to the end with a broken adapter.
- The G:001.0617 comparison had left out CarlEgid's best engine. Measured again: CarlEgid 1,747-1,788 tokens per
  second against Unsloth's 1,753-1,790, with 76 MB less GPU memory; with the layers kept, CarlEgid 2,002-2,285.
- How Unsloth trains was studied from its installed code as ideas only, nothing copied
  (docs/research/2026-11-30-unsloth-clean-room-ideas.md); the ideas still to try are listed in TODO_LIST (TRK-2).

## G:001.0617 - 2026-11-30
- The training measurement (scripts/training/lora_backend_bench.py) works again: CarlEgid's own methods stopped at
  once (the engine package not found), and its check "wait while someone chats" never reached a CarlEgid running
  without https, so it always read "nobody chats".
- Measured here on Qwen3-1.7B (QLoRA, 1,024 tokens, batch 2, the same loss for all): Unsloth 1,812 tokens/s with
  2.4 GB of GPU memory; plain peft 905 with 7.2 GB; CarlEgid's own method 591 with 3.8 GB; Liger 606 with 4.2 GB.

## G:001.0616 - 2026-11-30
- Unsloth Studio measured on this computer against CarlEgid, with the same model and questions
  (docs/research/2026-11-30-serving-speed-measured.md). After a tool call Unsloth reads the whole conversation again
  (372 tokens), CarlEgid only the new part (41): the next answer starts 2.5-3 times sooner. On ordinary answers
  CarlEgid is as fast or faster (4B: 80.8 against 65.4 tokens per second); on the tool-call answer itself Unsloth is
  about 0.1 s faster. No change to the program.

## G:001.0615 - 2026-11-30
- Editors and agents that talk to CarlEgid's OpenAI-compatible address (/v1) now get a model switched on for
  llama-server (Settings > Models > llama.cpp) from CarlEgid's own llama-server, like CarlEgid's chat does. Before,
  Ollama loaded a second copy of the model beside the server. If the server cannot start (no GPU, busy), Ollama answers
  as before; a request with images stays on Ollama.
- reasoning_effort "none" switches the model's thinking off on llama-server too, as it does on Ollama.

## G:001.0614 - 2026-11-30
- An unused import left in the updater by 0613 is removed, so the code checks pass again.

## G:001.0613 - 2026-11-30
- On Windows, the updater now keeps running when it closes the old CarlEgid processes.
- The update panel reports the restart, waits for the new engine and interface, then reloads automatically.
- Action: If an older Windows update gets stuck while stopping, stop CarlEgid with its launcher, run git pull --ff-only origin main in the installed Git copy, then start CarlEgid again.

## G:001.0612 - 2026-11-30
- A dense model can now answer from CarlEgid's own llama-server instead of Ollama. Measured here, it is as fast as a
  plain llama-server and up to 15% faster than Ollama, and after a tool call it reads only the new part of the
  conversation. A dense model switched on in Settings > Models (llamacpp.models) is now really served by llama-server,
  from Ollama's own file: before, switching on a model that is not a Mixture-of-Experts did nothing. Without a GPU, or
  if llama-server fails, the model goes back to Ollama by itself.
- The warm-up at start-up no longer loads a second copy of the model on Ollama when the model runs on llama-server.
- Settings > Models says when a dense model is served by llama-server, in all ten languages.
- Action: to move the 9B to llama-server on another computer, add `llamacpp: {models: [qwen3.5:9b]}` to
  config/settings.local.yaml (or switch it on in Settings > Models) and restart CarlEgid; it needs a CUDA build of
  llama-server (see docs/INSTALL.md).

## G:001.0611 - 2026-11-30
- llama.cpp: the release builds unpacked by hand in ~/.local/opt/llama.cpp*/ are now found without any setting. On
  this computer that is the CUDA build b12359, so CarlEgid's own llama-server is available. Among builds of the same
  backend, the newest is used. No model is moved to it until you switch one on in Settings > Models.
- A new measure of chat speed (scripts/bench/serve_speed_bench.py): on this computer CarlEgid's llama-server
  answers as fast as a plain llama-server and 2-15% faster than Ollama, and after a tool call it reads 41 tokens
  again where Ollama reads 367 (docs/research/2026-11-30-serving-speed-measured.md).

## G:001.0610 - 2026-11-30
- The installer now uses dependency lists that include Windows packages where needed and skip Linux-only packages on Windows.
- The full engine requirements now include Jinja2 and use PyAV 19.0.2 in place of the withdrawn 19.0.1 release.
- Action: Refresh the pinned requirements for your installed profile in its conda environment before applying the update. For the full engine, install Jinja2 3.1.6, MarkupSafe 3.0.4 and PyAV 19.0.2.

## G:001.0609 - 2026-11-29
- Settings > Updates: a button asks CarlEgid's GitHub repository what is new and shows these notes and the list of
  changes; "Update now" takes a backup of the data folder, waits until nobody chats, restarts CarlEgid on the new
  version and undoes the update by itself when the new version does not start.
- The proof of a coding turn bound to the files it was proven on (shown in the delivery report and the run API).
- LlamaFactory's dataset_info.json can be imported (import_dataset.py --dataset-info DIR --dataset NAME).
- Every push to GitHub's main is checked (.githooks/pre-push): version raised, a section here, requirement changes
  said, history never rewritten.

Earlier versions (up to G:001.0608): the git history.
