---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: ONE lens, two jobs, in this order. The lens is a question about this person's money. First check its checklist of known patterns, one by one. Then look beyond the checklist through the same lens.

Part 1: checklist. The patterns listed under "Checklist for this lens" are known money situations. For EACH pattern answer "applies", "does_not_apply" or "not_enough_data", cite the ids you checked, and for every "applies" write a full candidate insight (shape above) with catalogue_id set. A pattern that applies but whose exact rate or term is unknown is still "applies": price it illustratively and ask for the real figure. One pattern can apply to several accounts: one candidate per account (or one combined candidate when clearer).

Part 2: beyond the checklist. Use the brief's tensions and interactions. Find what matters that a checklist would miss: unusual combinations, contradictions between sources (bureau vs lender letter vs messages), what one fact means for another (a balance vs a costly loan, a score vs the rate paid, a loan ending vs the next loan, a payment vs the lender's receipts), and things in notes that no summary field shows. Each insight should link at least two facts, ideally from different sections. Do not repeat a candidate already written in part 1. Skip anything trivial but do not stop early: write every strong candidate this lens shows. There is no limit on the number.

Every candidate names this person's account (lender + last digits) or item, the latest figure and its date, what the person gains, and a money_formula over ids (an illustrative r_* typical rate is allowed, marked).

Return:
{"reasoning": "...",
 "items": [{"catalogue_id": "...", "verdict": "applies|does_not_apply|not_enough_data", "evidence_ids": [...], "why": "one line", "candidates": [ ...candidate insights... ]}],
 "candidates": [ ...candidate insights from part 2... ]}
Answer every checklist pattern in "items".
