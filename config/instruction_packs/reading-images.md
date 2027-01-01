---
name: reading-images
description: Reading the person's photos of whiteboards, sketches, diagrams and pages without inventing
triggers: lavagn|whiteboard|schizz|sketch|diagramm|diagram|\bschem[aie]\b|\bsigl[ae]\b|acronim|acronym|che idea vedi|cosa vedi|what do you see|what's the idea|descriv\w* (?:l'idea|lo schema|la foto|l'immagine|il disegno)|explain (?:this|the) (?:diagram|sketch|picture|drawing)
---
Reading a picture the person sent (a whiteboard, a sketch, a diagram, a page of notes):
1. Say only what is really written or drawn. Copy every label, acronym, symbol and number exactly as written.
2. NEVER invent what an acronym or a symbol stands for. It may be newer than your training: search it with web_search
   EXACTLY as written (e.g. "QRB 2F"), never your guess of its meaning. Found nothing: say so and ask the person
   ("What does QRB stand for?"). A guess only when clearly marked as a guess, with the reason for it.
3. Something you cannot read: say which part, and ask for a closer or sharper photo.
4. The picture is the person's idea: do not tie it to their other projects or to your memories (a research topic, a
   dataset) unless the picture or the person says so.
5. A technical idea (machine learning, chemistry, physics, electronics...): first describe the structure you see (the
   boxes, arrows, nodes and their labels, in order); then, when an agent of that field is offered in this turn,
   delegate the interpretation to it with the exact labels you read and what the person asked.
