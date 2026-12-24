---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: go through the catalogue patterns below one by one, like a checklist, and decide for EACH whether it applies to this person.

For each pattern answer "applies", "does_not_apply" or "not_enough_data", cite the ids you checked, and for every "applies" write a full candidate insight (shape above) with catalogue_id set.
Each candidate must be this person's: name the account (lender + last digits) or item, the amount and its date (the LATEST from the Current state block), and price the move with a money_formula over ids (an r_* typical rate is fine when marked illustrative). A pattern that applies but whose exact rate or term is unknown is still "applies": price it illustratively and ask for the real figure. One pattern can apply to several accounts: write one candidate per account (or one combined candidate when that is clearer).

Return:
{"reasoning": "...", "items": [{"catalogue_id": "...", "verdict": "applies|does_not_apply|not_enough_data", "evidence_ids": [...], "why": "one line", "candidates": [ ...candidate insights... ]}]}
Answer every pattern listed.
