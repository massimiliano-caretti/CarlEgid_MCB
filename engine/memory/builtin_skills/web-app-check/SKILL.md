---
name: web-app-check
description: "Tries a web site or app like a user in a real browser: main paths, forms, errors, phone and desktop, accessibility; reports each fault with a picture and how to repeat it. Use when the user wants a web app or a site tested or checked."
when_to_use: "The user wants a web app or a site tested or checked."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    test my website like a user
    check that the checkout works on mobile
    verifica che tutti i pulsanti dell'app web funzionino
    fai un collaudo del sito
    use my web page as a customer would and list what goes wrong
    naviga nel mio sito e segnala gli errori che trovi
    Apri la pagina del modulo nel browser, provala come un cliente distratto e dimmi cosa non va, senza correggere
    Use booking.html like a real visitor, with wrong dates too, and report what does not work
    open the site in a real browser and look for dead links and broken buttons
    prova tu il sito e dimmi cosa non va
    Pretend you are a customer: sign up, order something, pay with the test card and note whatever goes wrong
    Lunedì lo presentiamo e io non vedo più gli errori: fai un giro completo da utente, anche dal telefono, e fammi la lista dei difetti
---

# Trying a web app like a user

Not for: changing its look (skill web-design), an attack on somebody else's site: only the user's own, or with
permission.

1. Address and state: is it a test copy or the real one? On the real one nothing that buys, sends, deletes or writes to
   other people without a yes. Test data that are recognisable ("Test 01"). A password is typed by the user, never
   asked for in the chat.
2. Write 5-8 paths in the user's words, most important first: "I register", "I find a product and buy it", "I forgot my
   password". Show them if there are many.
3. Walk each with `browser`: open, snapshot, click, type, and look at the picture after every important step. Expect
   something BEFORE each click, then compare. `check_app` for a project on this computer: console errors and failed
   requests.
4. On each form: empty, wrong e-mail, very long text, accents and emoji, a double click on send, back, reload in the
   middle. The message must say what is wrong and keep what was typed.
5. Sizes 360, 768 and 1280 px: nothing cut or sideways, buttons large enough, menu that opens and closes.
6. Without a mouse: Tab reaches everything in a sensible order and you can see where you are; pictures have a text; the
   fields have a label; contrast.
7. Links with `check_links`; a page that does not exist; slow or missing network; both themes and languages if any.
8. A fault is a fault when it happens twice. For each: title, how to repeat it in steps, expected, seen, picture, size and
   browser, severity (blocks / hinders / detail). A suspicion is written as a suspicion.

Repair only if asked: then one at a time, and walk the same path again.

Done when: every path has a result (works, does not work, not tried and why), and the answer opens with the blocking
faults.

A tool named here that is not in your list: `find_tools` with its name.
