---
name: clean-table
description: "Cleans and joins messy tables: wrong headers, duplicates, dates and numbers in mixed formats, missing values; keeps the original and lists every change. Use when the user has an Excel or CSV file with errors, duplicates or mixed formats, or two lists to match."
when_to_use: "The user has an Excel or CSV file with errors, duplicates or mixed formats, or two lists to match."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    clean this messy CSV
    remove duplicates and fix the dates in this spreadsheet
    correggi questo file Excel pieno di errori
    abbina le righe di due tabelle diverse
    Il file fornitori.csv ha doppioni, spazi e date scritte male: correggilo e salva una copia pulita
    members.xlsx has duplicates, empty rows and phone numbers in different formats, fix them in a new file
---

# Cleaning and joining tables

Not for: an analysis or a chart of a clean table (load the data-analysis or spreadsheets instructions), data still
inside PDFs (skill data-from-documents).

1. Work on a copy; the original is never changed. Read everything as TEXT first: codes such as 00123, long numbers and
   phone numbers lose digits when they are read as numbers.
2. Look before cleaning (`python_session`): encoding, separator, header row, rows and columns, and for each column the
   kinds of value, the empties and 5 odd examples. Tell the user the faults found, with counts.
3. Clean in this order, each step counting what it changed:
   headers -> spaces and invisible characters -> empty rows, repeated headers and total rows -> dates -> numbers ->
   categories written in several ways -> duplicates.
4. Dates: 03/04/2025 is ambiguous. Decide from the whole column (a day above 12) or from the country, and say so.
   Numbers: 1.234,56 and 1,234.56 are the same number; decide for the column, not cell by cell.
5. Duplicates: equal rows can go. Nearly equal ones (same name, another address) are listed for the user to decide.
6. Joining two lists: exact key first (code, tax number, e-mail), then the name without case, accents and company form.
   A similar name is a PROPOSAL in its own column with its similarity, never joined silently. Count: matched, only in
   the first, only in the second; the rows must not multiply.
7. Missing values stay empty: never filled with a mean or a guess unless asked.
8. Save a new file with three sheets: clean data, changes (row, column, before, after, why), to decide. Many changes of
   the same kind: one line with the count.

Done when: rows in = rows out + rows removed (listed), the sums of the amount columns are explained, and the answer says
what was changed and what the user must decide.

A tool named here that is not in your list: `find_tools` with its name.
