---
name: performance-tuning
description: "Makes a program faster or lighter: measures first, finds the real bottleneck, changes one thing at a time, proves the same results and the gain; native code (Rust, C++) only when it pays. Use when the user says a program is slow or uses too much memory, or wants it optimised."
when_to_use: "The user says a program is slow or uses too much memory, or wants it optimised."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    make this program faster
    it uses too much memory
    il programma è troppo lento
    riduci i tempi di esecuzione di questo codice
    Lo script importa.py impiega mezz'ora con tanti dati: misura dove perde tempo e rendilo più veloce
    The search in store.py takes twenty seconds on a big list, find the slow part and speed it up, same results
    startup takes a minute, make it snappy
    la pagina ci mette dieci secondi ad aprirsi, sistemala
    The page is heavy and sluggish on phones, cut the weight and tell me how much you gained
    Con pochi dati va bene, con centomila righe lo script gira tutta la notte: trova dove se ne va il tempo e portalo a pochi minuti
---

# Making a program faster

Not for: a program that hangs or freezes sometimes (skill hard-bug), a slow computer (the Linux technician).

1. Which time matters to the user: the total, the start, one screen, the memory? Take a case with real size; data ten
   times smaller hide the problem.
2. Measure before touching: 5 runs, median and spread, on a quiet machine, and the memory peak. Save the OUTPUT of the
   old version: it is the judge of the new one.
3. Profile, never guess: `python_dev` action profile or memory; for other languages their own profiler; for a web page
   the network first. Processor, disk, network, waiting, or memory? They need different cures.
4. How much can be gained? A part that takes 20% of the time gives at most 1.25 times. Say it before a big rewrite.
5. In this order, stop when it is enough:
   a. do not do it: work repeated in a loop, the same query 1,000 times, files read again, unused data;
   b. a better algorithm or structure: set or dict instead of a list search, an index in the database, streaming;
   c. in blocks: vectors (NumPy, SQL) instead of one by one, larger reads;
   d. together: threads for waiting, processes for computing;
   e. native code (Rust with PyO3, C++, Numba) only for a small hot function that is still above half of the time and is
      called with much data per call. Keep the old one as a fallback and as the oracle in the tests.
6. ONE change at a time: measure, compare the output with the saved one, `run_tests`. Less than 3% or inside the spread:
   take it out, simple code is worth more.
7. A cache needs an answer to: when is it wrong, and how large can it become?
8. At the end the same measure as step 2, plus a small and a very large case: it must not have become worse there.

Done when: the output is identical (or the difference is explained and accepted), the tests pass, and the answer has a
table: before, after, times faster, memory, what was changed, what was tried and removed.

A tool named here that is not in your list: `find_tools` with its name.
