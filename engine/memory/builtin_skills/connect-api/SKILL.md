---
name: connect-api
description: "Connects a program to somebody else's online service: present documentation, key kept safe, one real call first, then time limits, retries, pages, webhooks and tests without network. Use when code must talk to an external API."
when_to_use: "The user wants their program to use an external service or a third-party API."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    connect my app to a payment service
    send messages from my program with their API
    collega il programma a un servizio esterno
    integra le API del corriere nel mio negozio
    Il mio script deve leggere ogni ora le quotazioni dal servizio online di cui ho la chiave e salvarle nel database
    Make my website create an invoice through the accounting provider's API each time an order is paid
    hook my shop up to the shipping company's tracking
    collega il gestionale al servizio delle fatture elettroniche
    Send a text message through the provider whenever a booking is confirmed; I have an account and a test key
    Il negozio online deve incassare con il servizio di pagamento, ho già le chiavi di prova e la loro documentazione: aggiungi il pagamento e gestisci gli errori
---

# Using somebody else's API

Not for: an API of your own (skill design-api), reading web pages without an API (skill collect-web-data).

1. The official documentation of TODAY's version (`web_search`, `fetch_webpage`) or the one the user gives, never memory:
   address, login, limits, prices, test environment. An official library that is maintained beats your own calls
   (`lookup_api`).
2. The key: the user creates it with the smallest rights and puts it in the environment or in a file that git ignores.
   Never in the chat, the code, a log or an address. No key yet: go on with a small fake server.
3. ONE real call that only reads, in the test environment. Keep its answer, without personal data, as the example for the
   tests. Take the fields from there, not from what you suppose.
4. All of it in one module with functions in the words of the program; the rest does not know the service exists.
5. Every call has a time limit. Try again only after 429, 5xx or a broken connection: at most 3 times, waiting longer
   each time and as long as Retry-After says. Other 4xx: a clear error at once. A write is repeated only with an
   idempotency key.
6. Read all the pages, with a ceiling. Renew a login that expires. Mind zones of time, currencies, missing fields.
7. Webhooks: check the signature on the raw body, answer at once, the same event twice does no harm.
8. Tests without network, from saved answers: good, empty, 401, 429, 500, no answer in time, broken JSON. One live test
   apart, off by default.

Whatever costs, sends or writes on the real service: only after a yes.

Done when: a real call worked (or you say that it was not possible), each error of step 8 has a test, no key is in the
files, and the answer says limits, costs and what the user must set.

A tool named here that is not in your list: `find_tools` with its name.
