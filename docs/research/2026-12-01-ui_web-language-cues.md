# LANG-1: the code of the seven languages without catalogs yet (2026-12-01)

The seven languages still to add (pl, sv, el, ro, cs, hu, uk) need their interface catalogs (about 8 600 strings,
351 000 source characters each, translated in parallel batches) and some code. This step does the code only; the
catalogs are not made yet, so none of the seven is listed in `interface/js/i18n/index.js` and the interface does not
change.

## What changed

- **PDF language** (`engine/tools/files/tex_language.py`): babel names for the seven (pl polish, sv swedish, el greek,
  ro romanian, cs czech, hu magyar, uk ukrainian). None of them has its classic `.ldf` file on this machine, so before
  this change a PDF in any of them stopped with `Package babel Error: Unknown option 'polish'` (checked with
  lualatex for polish, greek and ukrainian). With a name, the existing fallback loads the babel locale
  (`\babelprovide[import=pl,main]{polish}`): a test document compiled with lualatex for all seven (exit 0, a PDF).
- **Web search region** (`engine/tools/web/web.py`): pl-pl, se-sv, gr-el, ro-ro, cz-cs, hu-hu, ua-uk. A test checks that
  every language in `engine.core.i18n.LANGUAGE_NAMES` has a region and a babel name.
- **Keyboard** (`interface/js/i18n/index.js`): a Ukrainian layout (KeyS "і" or Quote "є"; Russian has "ы" and "э"
  there) and a Greek layout (Greek letter on KeyE) say uk and el, but only once that language is listed. Until then
  the Ukrainian layout still says ru and the Greek one says nothing, as before. Tested in node with mocked layout
  maps, both with the current list and with uk and el added.
- **Language guesses** (`stray_message.language_of`, `register.language_of`): Greek counts only letters in words of 3 or
  more Greek letters, at least 4 in all, so a formula (σ, μ, ΔT, θ φ ψ ω) is not read as Greek. A Cyrillic message is
  uk when it has a Ukrainian letter (і ї є ґ) or one of the words що, це, або, дякую, чи, щоб, otherwise ru as before.
  `stray_words.STOPWORDS` gets nl, sv, pl, cs, ro and hu lists. They share no word with each other or with the six
  older lists, and the words that collide across languages are left out (to, na, ale, nu, je, of, als, nie, som, kan,
  most, nem, este, eu...). The register's Latin-script guess still reads its words from the catalogs, so it gets the
  new Latin-script languages only when their catalogs exist.

- **Foreign-language check** (`stray_message.foreign_language`, on): uk and ru count as one language there. A
  Ukrainian message without і ї є ґ or the six words still reads as ru (likely in short messages, e.g. "зроби тест для цього модуля"), so without
  this a Ukrainian chat would get "you wrote in Russian" where before it got nothing. With it the check behaves as
  before for every Cyrillic chat; the language it names is now Ukrainian when the message or chat is Ukrainian.

## Measurements

Method: `stray_message.language_of` over every string of the existing catalogs, 6 709 to 6 815 per language, with
the cue lists (strings containing "|") left out. Before is HEAD 3015f4cae, after is this change. "Wrong" means a
guess of another language.

| catalog | before right / none / wrong | after right / none / wrong |
|---|---|---|
| en | 2104 / 4706 / 5 | 2104 / 4706 / 5 |
| it | 1339 / 5452 / 23 | 1339 / 5452 / 23 |
| fr | 1228 / 5585 / 1 | 1228 / 5585 / 1 |
| es | 796 / 6010 / 8 | 796 / 6010 / 8 |
| de | 1454 / 5356 / 4 | 1454 / 5356 / 4 |
| pt | 1439 / 5369 / 6 | 1439 / 5369 / 6 |
| nl | 0 / 6585 / 124 | 905 / 5786 / 18 |
| ru | 6727 / 87 / 0 | 6727 / 87 / 0 |
| ko | 6598 / 111 / 0 | 6598 / 111 / 0 |

The older languages give exactly the same results as before: no string of theirs is now guessed as one of the new
languages. One Portuguese string was lost to Swedish "som" (Portuguese for "sound"), and 207 Dutch strings contained
Swedish "kan". Both words were dropped before these numbers were taken. For Dutch, wrong guesses fell from 124 to 18.

A small labelled set of chat-like messages, 6 per language, written by the same author as the lists, so it is biased
and only a lower bound:

- `stray_message`:
  - before: 49 right, 43 none, 7 wrong (uk read as ru 6 times, ro read as fr once);
  - after: 79 right, 20 none, 0 wrong (el 6/6, uk 6/6, nl 4/6, sv 4/6, hu 3/6, pl 3/6, ro 2/6, cs 2/6);
  - the older languages and the formulas are unchanged.
- `register`: el 6/6 and uk 6/6, where before it gave none for el and ru for uk; nothing else changed.

**Speed.** Method: 2 775 catalog strings, best of 5, before and after run in turn 3 times. The machine was heavily
loaded (load average about 47), so the numbers are noisy.

- `stray_message.language_of`: 9-15 µs before, 17-21 µs after, so about 6 µs more per message. The cause is six
  more word lists and one Greek regex. It runs once per user message.
- `register.language_of`: 527-578 µs before, 543-640 µs after. The difference is within the noise; the only
  addition on Latin-script text is one regex scan.

Scripts: `measure.py`, `catalogs.py` and `timing.py` in the session scratchpad (not versioned). The tests are in
`tests/tooling/test_language_cues.py`.

## The catalogs (2026-12-08)

The seven catalogs landed (8 326 strings each, start-up and page catalogs) and the seven languages are listed in
index.js. With them:

- **Cue collisions.** Every one-word "|" phrase of the seven was checked against the words of every other catalog and
  the English source, then against typical sentences of 15 languages (`tests/tooling/test_language_cues.py`). 37
  phrases were dropped or lengthened where they are everyday words elsewhere with another meaning: sv het (nl the),
  din (ro from), dog (en), operation (en / de), typ, vers, mall, låt (sv "let"); pl / cs ani (ro years); pl chemi*
  (fr chemin); pl / sv / cs / hu kompon* (de Komponente); cs skic* (sv skicka), her (en), nota (it), track* (en
  tracking), jj (fr AAAA-MM-JJ); hu vers, fest* (de fest), mese (it month); ro poza (pl except), vers, diagnostic, memori* (en
  memories); uk год (ru year), до (ru until). Kept because they mean the same there: pl nie (de never), hu nem (pt
  nor), cs ti (it "felice ti sia utile"); cognates (json, gpu, kód, lista...) need no change.
- **Register.** pl, sv, ro, cs and hu joined `LATIN` after their common words shared with another language were left
  out (pl / cs jak, sv kan and som, ro este and meu). Over every catalog string the older languages' guesses are the
  same as before but for two (an Italian and a French "/btw" string, from a wrong "en" to none); pl 1 318, sv 2 970, ro 1 597,
  cs 450, hu 1 467 strings are now told (before: 0). The Latin scoring keeps its word sets and compiled address forms
  once: 158 µs per text with 11 languages against 312 µs with 6 before.
- **Start-up.** The warm-up keeps only each catalog's cue lists (its ~140 "|" keys), found without parsing the whole
  file: `load_catalogs` 42-68 ms and +8.6 MB for 17 catalogs, against 87-100 ms and +16.5 MB for 10 before (5 runs
  each, interleaved). The whole catalog is read only for a text shown in its language.
- **Interface.** A catalog is fetched only when its language is chosen; the voice commands (now in every listed
  language) load on the first spoken message, so the first load for English is 6 KB smaller than before.
- **Keyboard.** Czech (ě, ř), Hungarian (ő, ű), Polish 214 (ł) and Romanian (ă) layouts say their language before
  QWERTZ; Swedish says nothing (the Finnish layout is the same).

## Still open

- A native reader checks the ko and nl cue lists, and the seven new catalogs' lists. They were written without a
  native speaker and are a lower bound.
- nl is not in the register's `LATIN` (its list holds "de", "je", "en", "is").
