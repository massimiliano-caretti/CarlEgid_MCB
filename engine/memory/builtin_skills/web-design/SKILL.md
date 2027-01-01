---
name: web-design
description: "Gives a web page or app a distinctive, professional look: palette, type, spacing, states, light and dark, phone and desktop, contrast checked in a real browser. Use when the user wants a nicer, modern or more professional design of a website, landing page or interface."
when_to_use: "The user wants a nicer, modern or more professional design of a website, landing page or interface."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    make this website look professional
    design a landing page
    migliora la grafica del mio sito
    voglio un'interfaccia più curata
    La pagina contatti.html è vecchia e illeggibile sul telefono: rifai lo stile e lascia testi e link come sono
    Give about.html a modern look with better colours and spacing, without touching the words
---

# Web design

Not for: a new tool where the function matters most (skill web-mini-app), a logo or drawing (create_svg).

1. Look before touching: open the page with `browser` (preview) or `view_webpage`, at desktop and phone width. Name the
   three things that hurt most: hierarchy, crowding, colours, type, alignment, or no clear action.
2. Decide a direction in four lines and keep it: the feeling (two adjectives that fit THIS subject), the palette (a
   neutral, a dark, one accent, one support), the type (a pair, or one family with two weights), the shape (corners,
   lines or shadows: one of them, not all).
3. Avoid the look of every generated page: purple gradients, cards inside cards, an emoji as an icon, everything
   centred, three identical boxes, vague slogans.
4. Put the choices in CSS variables first (colours, sizes on one scale such as 4-8-16-24-40-64, radius), then use only
   those. Body text 16 px or more, lines of 45-75 characters, one main action per screen.
5. Write every state: hover, focus visible, disabled, loading, empty, error. Light and dark. Movement short, and off
   with `prefers-reduced-motion`.
6. Keep the content, the links, the ids and the behaviour as they are, unless the user asked to change them. Real text,
   never invented numbers, customers or reviews.
7. Check in the browser at 360 and 1280 px: nothing scrolls sideways, no overlap, contrast at least 4.5:1 for text
   (`chart_check` for the colours of a chart). Compare with the first picture: is it really better, or only different?

Done when: both widths and both themes were seen after the last change, and the answer explains the direction in two
sentences and lists what was changed.

A tool named here that is not in your list: `find_tools` with its name.
