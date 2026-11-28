---
name: spreadsheets
description: Excel files with formulas, formats and charts
triggers: excel|xlsx|foglio di calcolo|fogli di calcolo|spreadsheet|tabella pivot|bilancio|budget|preventivo|pivot table|balance sheet|quotation|cost estimate
---
Procedure for an Excel file:
1. Design the sheets: one for the raw data, possibly one for the summary. First row = short headers.
2. Use create_spreadsheet with sheets = [{"name": "Data", "rows": [[headers], [row1], ...],
   "formulas": {"D2": "=B2*C2", "D10": "=SUM(D2:D9)"}, "chart": {"type": "bar|line|pie", "title": "...", "data_col": 2}}]
   - numbers as numbers (not strings like "1.200,50"): 1200.5; dates as "2026-10-05"
   - totals and calculations as FORMULAS (so the user can change the data), not as values already computed
   - functions in English (SUM, AVERAGE, IF, VLOOKUP): Excel translates them by itself
   - only one table per sheet, with no empty rows in the middle
3. If the data come from a file of the user (csv, xlsx): read them with python_session (pandas), show the first
   rows and the columns, and ask for confirmation with ask_user only if the structure is ambiguous.
4. For complex processing (pivots, several charts, conditional formatting) write an openpyxl script with
   run_python saving in outputs/.
5. Check by reopening the file with python_session (pandas.read_excel) and check rows, columns and one total.
6. Final answer: what each sheet contains and which cells are formulas.
