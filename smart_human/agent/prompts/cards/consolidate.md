---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: these insights share one story (one root cause on the same account or problem). Merge them into as FEW insights as the person needs: ONE per distinct decision the person must take. Two insights that ask for the same move are one insight. A question (ask_first) or a check folds into the insight it belongs to as its ask_first or a step.
Keep different decisions apart: "pay the overdue bill now" and "refinance the loan later" are two insights even on the same loan.

For each merged insight:
- keep the strongest "aha" (the hidden figure) and "unpriced_reason" of its members, unchanged;
- keep every distinct fact, figure and date its members had (with the LATEST figures from the Current state block leading; older ones only as history), the best money_formula (copy it exactly; do not do arithmetic), every distinct useful step (in order, no repeats), and the strongest ask_first;
- list in member_ids every input insight it absorbs (each input id goes to exactly one merged insight; an input you do not list stays as it is);
- cite evidence_ids from the members only (f####, d###, r_*), never new ones;
- drop nothing that is true and useful for the person; remove only repetition and anything the Current state block shows is outdated.

Return: {"reasoning": "...", "insights": [{candidate insight fields..., "member_ids": ["find:...", "find:..."], "value": "high|medium|low", "depth": 2}]}
