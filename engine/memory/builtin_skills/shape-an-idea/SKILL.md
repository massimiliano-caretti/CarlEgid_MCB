---
name: shape-an-idea
description: "Turns a vague idea into a clear plan: a few questions, two or three alternatives with pros and cons, a short written brief to approve. Use when the user has an idea but not a precise request and wants to think it through together."
when_to_use: "The user has an idea but not a precise request and wants to think it through together."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    help me think through an idea
    I have an idea for a business, let's brainstorm
    vorrei creare qualcosa ma non ho le idee chiare
    facciamo un brainstorming
    Vorrei fare qualcosa con le foto dei miei viaggi ma non so cosa, mi fai qualche domanda per capirlo?
    I'd like to start something for the teenagers in my town but it is all vague, let's work it out together
---

# From an idea to a plan

Not for: a request that is already clear (do it), a choice between known products (skill compare-and-choose).

1. Say the idea back in one sentence, with the part that seems most interesting to you. No praise.
2. One question at a time, at most five in all, each with 2-4 possible answers and yours marked (`ask_user`). In this
   order, skipping what is known: for whom and which problem; how it is solved today; what would make it a success; the
   limits (time, money, skills); what it must NOT be.
3. "Do as you think best" means: decide, write the assumption, go on.
4. Two or three really different ways, not three sizes of the same: for each what it is, strong point, weak point, first
   thing to try, rough effort. Then your recommendation and why.
5. Look for the reason it could fail: does it already exist (`web_search`, if the user is online), who would pay or use
   it, which part is the hardest, a legal or safety limit. Say it plainly, together with a cheap way to find out.
6. Cut: what is the smallest version that answers the biggest doubt? The rest goes under "later".
7. Write the brief, one page: the idea in a sentence, for whom, what it does and does not do, the chosen way and the
   discarded ones with the reason, risks, the first three steps, how you will know it works.
8. Show it and wait. Build nothing before the user approves; after the yes, start from step one of the brief.

Brainstorming only: 10-15 ideas of different kinds, short, including two odd ones; then help to pick three.

Done when: the user can say yes or no to one page, and every assumption is written as an assumption.

A tool named here that is not in your list: `find_tools` with its name.
