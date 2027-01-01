---
name: organise-files
description: "Tidies a folder: looks at the files, proposes a clear structure, moves only after approval, never deletes, writes a list to undo everything. Use when the user wants files, photos, downloads or folders put in order, renamed or freed of duplicates."
when_to_use: "The user wants files, photos, downloads or folders put in order, renamed or freed of duplicates."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    tidy up my downloads folder
    rename and sort these photos
    ho una cartella piena di file sparsi, riordinala
    trova i file doppi e sistemali in cartelle
    In questa cartella c'è di tutto con nomi a caso: crea le sottocartelle giuste, rinomina i file e non cancellare nulla
    Sort the papers, pictures and spreadsheets in this folder by year and subject and give them clear names
---

# Putting files in order

1. Which folder, exactly? Never the whole home, a system folder, a program's folder, a cloud folder being synchronised,
   or a code project (a `.git` inside): leave those out and say it.
2. Look only (`list_directory`, `find_files`, one script): how many files, kinds, sizes, dates, subfolders, names that
   follow a rule. Open some whose name says nothing (`inspect_file`, `analyze_image`): names lie.
3. Propose, as a small tree with the number of files for each folder: at most 7 folders at the first level, two levels
   deep, names in the user's language, one criterion per level (by subject OR by year, not mixed). What is unclear goes to
   a folder "To sort", not to a guess. Files that belong together (a document and its attachments, a RAW and its JPG)
   stay together.
4. New names only if asked or if the present ones say nothing: date first as 2025-04-03, then the subject, the same
   extension. Photos: the date of the shot from the EXIF, not the file's.
5. Show the proposal with ten real examples "from -> to" and WAIT for the yes.
6. Then ONE script does it: writes first `moves.csv` (from, to, size), creates the folders, moves within the same disk,
   never overwrites (a name already there gets " (2)"), stops at the first error. A file in use or changed a minute ago
   is left.
7. Duplicates: same size, then same SHA-256. The copies go to a folder "Duplicates to check": never delete a file, an
   empty folder included, without a clear yes for exactly that.
8. Check by program: files before = files after, total size equal. Give the script that undoes everything from
   `moves.csv`.

Done when: the counts match, and the answer gives the new structure, what stayed in "To sort", and how to undo.

A tool named here that is not in your list: `find_tools` with its name.
