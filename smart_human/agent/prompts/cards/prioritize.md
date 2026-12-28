---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: you get this person's brief and their checked insights (already merged: one per decision). Decide what they should act on first, judged from the person's side: what they keep or stop losing, what risk they avoid, what is due now.
1. Order ALL insights by what to do first: urgency (deadlines, missed payments, collection, legal/tax notices), money at stake, how much they unlock other moves, effort.
2. For each, set value (high|medium|low) from the person's side and depth (1 = one fact, 2 = several facts, 3 = links across sections).
3. Route each one: "send" when it tells this person something specific to do or know, with a gain, a risk avoided or a deadline; "note" when it is true but generic (could be said to anyone), only restates a fact with nothing to do, or repeats another item's move with nothing new. Typical notes: a general tip (start retirement saving, beware of fraud, review your insurance, keep an emergency fund, track recharges) that names no account, amount or date of this person's; a "check your statement" item with nothing found; a small one-off with no gain. Notes are still shown in an "also noted" list.
Surprise counts: an insight that tells the person something they probably do not know (it carries an "aha" with a figure) ranks above one that repeats what they already know (pay the overdue, resolve the loan). An obvious move with no aha and no figure is routed "note" unless it has a deadline, a penalty or a gain of its own.
Do not drop anything: every id you receive must appear exactly once in "order".

Return: {"reasoning": "...", "order": [{"id": "find:...", "value": "high|medium|low", "depth": 1, "why_here": "one line", "route": "send|note", "note_why": "only for notes"}]}
