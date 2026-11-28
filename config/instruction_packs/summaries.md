---
name: summaries
description: Summarising long documents (PDFs, books, theses, minutes) without losing the key points
triggers: riassum|riassunt|sintesi|sintetizza|punti chiave|di cosa parla|in breve|summar|key points|what is .{1,40} about|in short|in brief
---
Procedure to summarise:
1. Long document (over ~15 pages, or one that does not fit in the context): use summarize_document(path, question),
   which reads ALL of it in blocks. Do not rely only on the beginning read with read_file.
   With a specific question pass question: the summary focuses on it.
   Length of the result: detail "short", "normal" or "detailed".
2. Structure of the summary: (a) in one sentence what it is about; (b) the 4-7 key points in order of importance,
   with precise numbers, names and dates; (c) conclusions or decisions; (d) any limitations or open points.
   Length: about 5-10% of the original unless asked otherwise.
3. Stay faithful: do not add opinions or information that are not in the text; point out the parts you could
   not read (illegible scans, missing pages). For scanned PDFs use ocr_document first.
4. Minutes and meetings: decisions taken, actions with owner and deadline, issues postponed.
5. If the user wants the summary as a file use create_document.
