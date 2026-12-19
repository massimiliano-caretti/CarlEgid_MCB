# Usability kit for people outside the project (UX-2)

Status: the kit only. The five sessions are the owner's to arrange (TODO UX-2, part 3.6). Everything a participant
reads or hears is in Italian; the notes for the person who runs the session (the facilitator) are in English.

Goal: see where a person who has never used CarlEgid gets stuck, with numbers that can be compared before and after a
change (UX-1's proposal, `docs/documenti_di_piano/UX_COMPLEXITY.md`): task success, time, SEQ per task, SUS at the end.
Five people find most of the big problems; the numbers of five are indications, never claims.

## 1. Before the session

- **A clean CarlEgid.** A new installation (or a new user account) on the session computer, with the owner's data
  out of reach: no chats, no memories, no documents of his. Never his own account.
- **Internet off in CarlEgid** (the WEB button red) for the whole session: nothing the participant writes leaves the
  computer. The installer of task 1 is the only exception, and only if the participant installs from the network; a
  copy of the installer on the computer avoids it.
- **The materials** in a folder on the desktop, `sessione_materiali/`:
  - `verbale_test.txt`, a test document made up for the session (section 6), clearly marked as such;
  - the small coding project of task 4: a copy of `bench/suite_micro/m01_clamp_order/repo/` from this repository
    (a tiny Python project with one known bug and its tests);
- **The forms** printed or open in a local file: consent (section 5), SEQ after each task, SUS at the end (section 4).
- **The session log** (section 7): a file on the facilitator's computer, never an online form.
- A timer, and a pen. Screen or audio recording only if the participant ticked it on the consent form.

## 2. The session (about 60 minutes)

1. Welcome, consent read and signed (5 min).
2. The think-aloud script (section 3), with the warm-up (5 min).
3. The tasks (section 4) in order, one SEQ after each (40 min). Stop a task at its time limit: it counts as not done.
4. The SUS (5 min), then three open questions (5 min): what was the hardest moment, what would you change first, would
   you use it again and for what.

Facilitator rules: never help unless the participant is blocked for 2 minutes or asks for the third time; then give
the smallest hint and log it as a help. Never explain the interface in advance. Never defend it. Write down what the
participant says, not what you think they meant.

## 3. Think-aloud script (read aloud)

> Grazie di essere qui. Oggi provi un programma che si chiama CarlEgid: un assistente che funziona su questo
> computer. Non stiamo valutando te: stiamo valutando il programma. Se qualcosa non funziona o non si capisce, è un
> problema del programma, ed è proprio quello che cerchiamo.
>
> Ti chiederò di fare alcune cose. Mentre le fai, prova a dire ad alta voce quello che pensi: cosa stai cercando,
> cosa ti aspetti che succeda, cosa ti sorprende. Non c'è una risposta giusta. Se resti in silenzio per un po', ti
> ricorderò di parlare.
>
> Io non potrò aiutarti molto: mi interessa vedere come te la cavi da solo o da sola. Puoi fermarti quando vuoi,
> anche subito, senza dare spiegazioni.
>
> Le risposte di CarlEgid le genera un modello di intelligenza artificiale: possono essere sbagliate, e non vanno
> prese come consigli. Durante la prova CarlEgid non è collegato a Internet.
>
> Facciamo una prova per scaldarci: apri la calcolatrice del computer e dimmi ad alta voce cosa fai per calcolare
> 12 per 7.

Reminders during the tasks: "Cosa stai pensando?", "Cosa ti aspettavi?", "Continua pure a parlare".

## 4. The tasks (read aloud, one at a time; give the card)

Each task has a time limit, what counts as done, and the SEQ right after it.

| # | Compito (al partecipante) | Limite | Fatto quando |
|---|---|---|---|
| 1 | **Installazione.** "Sul desktop c'è l'installatore di CarlEgid. Installa il programma e aprilo." | 15 min | CarlEgid aperto nel browser, pronto a scrivere |
| 2 | **Prima chat.** "Chiedi a CarlEgid di suggerirti tre nomi per un gatto arancione, e poi chiedigli di sceglierne uno e spiegarti perché." | 5 min | due domande inviate nella stessa chat, risposte lette |
| 3 | **Una domanda su un documento.** "Nella cartella sessione_materiali c'è un file, verbale_test.txt. Fallo leggere a CarlEgid e chiedigli in che giorno e in che sala si terrà la prossima riunione." | 8 min | file allegato e risposta con data e sala del documento |
| 4 | **Una piccola correzione di codice.** "Nella cartella sessione_materiali c'è un piccolo progetto. Uno dei suoi test fallisce. Chiedi a CarlEgid di aprire il progetto, trovare l'errore e correggerlo, e verifica che i test ora passino." | 12 min | test del progetto verdi, modifica vista dal partecipante |
| 5 | **Trovare un'impostazione.** "Fai in modo che CarlEgid usi il tema scuro, poi trova dove si fanno i backup dei dati, senza farne uno." | 5 min | tema scuro attivo e sezione dei backup aperta |
| 6 | **Ritrovare una chat.** "Ritrova la chat in cui avevi chiesto i nomi per il gatto e chiedi un quarto nome." | 4 min | messaggio inviato nella chat del compito 2 |
| 7 | **Una chat che non resta.** "Fai una domanda a CarlEgid in modo che la conversazione non venga salvata nella cronologia." | 4 min | domanda inviata in una chat temporanea |

Task 1 may be skipped when the session computer cannot be reinstalled; log it as "non svolto" with the reason.

**SEQ** (after every task, on the card):

> Nel complesso, quanto è stato difficile o facile svolgere questo compito?
>
> 1 Molto difficile — 2 — 3 — 4 — 5 — 6 — 7 Molto facile

**SUS** (at the end; System Usability Scale, Brooke 1996, Italian wording). For each sentence: 1 = per niente
d'accordo, 5 = completamente d'accordo.

| # | Affermazione | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| 1 | Penso che mi piacerebbe usare questo sistema spesso. | | | | | |
| 2 | Ho trovato il sistema inutilmente complesso. | | | | | |
| 3 | Ho trovato il sistema facile da usare. | | | | | |
| 4 | Penso che avrei bisogno dell'aiuto di una persona esperta per usare questo sistema. | | | | | |
| 5 | Ho trovato le varie funzioni del sistema ben integrate tra loro. | | | | | |
| 6 | Ho trovato troppe incoerenze in questo sistema. | | | | | |
| 7 | Penso che la maggior parte delle persone imparerebbe a usare questo sistema molto in fretta. | | | | | |
| 8 | Ho trovato il sistema molto macchinoso da usare. | | | | | |
| 9 | Mi sono sentito/a sicuro/a nell'usare il sistema. | | | | | |
| 10 | Ho dovuto imparare molte cose prima di riuscire a usare il sistema. | | | | | |

Scoring (facilitator): odd items give (answer - 1), even items give (5 - answer); the sum times 2.5 is the SUS score,
0-100. An unanswered item is scored 3. Report each person's score and the median of the five; 68 is the usual
average of published studies, a reference, not a target.

## 5. Consent (to read and sign before starting)

> **Consenso informato — prova di usabilità di CarlEgid**
>
> **Cosa ti chiediamo.** Di usare CarlEgid, un programma sperimentale, per circa un'ora, svolgendo alcuni compiti e
> dicendo ad alta voce cosa pensi, poi di rispondere a due brevi questionari.
>
> **Cosa è CarlEgid.** Un software sperimentale e gratuito, in sviluppo. Le sue risposte sono generate da un modello
> di intelligenza artificiale: possono essere sbagliate, incomplete o inventate, e non sono consigli professionali di
> alcun tipo. Durante la prova non è collegato a Internet. Non inserire dati personali tuoi o di altre persone: per i
> compiti bastano i materiali preparati.
>
> **Cosa viene annotato.** Il tempo di ogni compito, se è riuscito, gli aiuti ricevuti, le tue frasi ad alta voce
> (in forma di appunti), le risposte ai questionari. Solo se lo autorizzi qui sotto: una registrazione dello
> schermo e/o dell'audio.
>
> **Dove restano i dati.** Solo sul computer di chi conduce la prova, in una cartella locale. Nulla viene inviato
> online, a servizi esterni o a terzi. Il tuo nome non compare negli appunti: sei indicato/a con un codice (per
> esempio P03). Il foglio firmato è conservato separato dagli appunti.
>
> **Per quanto.** Gli appunti senza nome sono conservati finché servono a migliorare il programma, al massimo due
> anni; le eventuali registrazioni sono cancellate entro 30 giorni, dopo averne tratto gli appunti.
>
> **I tuoi diritti.** Partecipare è volontario e non è retribuito. Puoi fermarti in qualsiasi momento, senza dare
> spiegazioni, e chiedere che i tuoi dati siano cancellati, anche dopo la prova, scrivendo a chi la conduce. Puoi
> chiedere di vedere gli appunti che ti riguardano.
>
> **Chi conduce la prova:** ______________________ **Contatto:** ______________________
>
> Ho letto e capito queste informazioni e accetto di partecipare.
>
> [ ] Autorizzo la registrazione dello schermo   [ ] Autorizzo la registrazione dell'audio   [ ] Nessuna registrazione
>
> Nome e cognome: ______________________ Firma: ______________________ Data: ____________

## 6. The test document of task 3 (`verbale_test.txt`)

Write it as below, with the first line kept: it says the document is made up for the test.

```
DOCUMENTO DI PROVA INVENTATO PER UNA SESSIONE DI USABILITÀ: NON RIGUARDA PERSONE O FATTI REALI.

Verbale della riunione del gruppo di lettura

Presenti: sei soci su otto. Si è discusso del libro del mese e del calendario.
Decisioni:
- il libro del prossimo mese sarà scelto per votazione online entro il 10;
- la prossima riunione si terrà martedì 14 aprile alle 18:30, nella Sala Verde della biblioteca;
- la quota annuale resta di 15 euro.
Chi presiede la prossima riunione non è stato ancora deciso.
```

The expected answer of task 3: martedì 14 aprile, Sala Verde. If CarlEgid names who chairs the meeting, note it: the
document does not say.

## 7. The session log (local only)

One CSV file per session on the facilitator's computer, for example `~/CarlEgid_sessioni/P03.csv`, never in
CarlEgid's data folder, never in a synced or shared folder, never an online form. One row per task:

```
partecipante,data,compito,inizio,fine,secondi,esito,aiuti,errori,seq,note
P03,2026-12-20,1,10:02:10,10:11:40,570,riuscito,0,"",6,"cerca a lungo il pulsante per aprire nel browser"
P03,2026-12-20,2,10:12:05,10:14:30,145,riuscito,0,"",7,""
```

- `esito`: riuscito, parziale, non riuscito, non svolto (with the reason in `note`).
- `aiuti`: how many hints were given; `errori`: what went wrong, in a few words.
- A second file `P03_sus.csv` with the ten SUS answers and the score; a third, `P03_note.txt`, with the think-aloud
  notes and the three open questions.
- The signed consent stays on paper, apart from these files; the files never carry the participant's name.

After the five sessions: per task the share of success, the median time and the median SEQ; the five SUS scores and
their median; the list of problems seen, each with how many participants met it. That summary, without names, is what
goes back into the TODO list.
