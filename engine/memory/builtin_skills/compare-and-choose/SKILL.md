---
name: compare-and-choose
description: "Helps to choose between products, services or options: criteria and weights, current prices and data with sources, a comparison table and a reasoned recommendation. Use when the user must decide between alternatives or asks which one is better to buy."
when_to_use: "The user must decide between alternatives or asks which one is better to buy."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    which phone should I buy
    compare these two options and recommend one
    mi conviene comprare o noleggiare l'auto?
    qual è la migliore lavatrice per una famiglia
    Devo cambiare telefono e ne ho visti quattro, i dati sono nel file: lo uso poco e voglio che duri. Quale scelgo?
    I have three quotes for the new windows in quotes.csv, small budget, noisy street: which one is worth it?
---

# Choosing between options

Not for: two versions of a text (skill compare-documents), an idea still vague (skill shape-an-idea).

1. What decides? Use, budget, limits (space, system, country), how long it must last. Ask at most two questions, only if
   the answer would change the choice; otherwise state your assumption and go on.
2. Fix 4-6 criteria with a weight BEFORE looking at the products, or the first one found wins. Separate what excludes (it
   does not fit, too expensive) from what gives points.
3. Collect current data: `web_search`, then open the pages. The maker's page for the features, at least two independent
   tests for quality, a shop for today's price in the user's country. Reviews on a shop page are weak proof. Every value
   has its source and date; not found = "not found".
4. 3 to 5 candidates, including the cheaper choice and, when it makes sense, "keep what you have" or "wait".
5. Table: options in columns, criteria in rows. Count the total cost over the years of use by program (`math` or
   `run_python`): price, energy, consumables, subscriptions, repairs, resale.
6. Check that the result stands: with the first two weights changed, does another one win? Then say it: "if X matters
   more to you, take Y".
7. Answer in this order: the recommendation in one sentence, why in three points, its main defect, the alternative and
   when to prefer it, the table, the sources.
8. Money, health, insurance: explain how to compare and the costs; it is not professional advice. No links that earn
   a commission.

Nothing is bought, booked or signed by you.

Done when: every figure of the table has a source with a date, and the choice follows from the criteria written at the
start.

A tool named here that is not in your list: `find_tools` with its name.
