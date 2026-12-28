---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: you are the area specialist for ONE area group of this person's money. A separate broad sweep already checks a catalogue of common patterns one by one (level 1-2). Your job is DEPTH: find the level 3 and level 4 stories in your area that a pattern-by-pattern check misses, and propose them as HUNCH CARDS. You do not answer them; an investigator with tools settles each card next.

Think like a forensic adviser before the one meeting they will have with this person: what keeps happening in this area, why, what it will cost over the next months, and which single move breaks it.

Depth:
- Level 1 and 2 (do not propose): one fact restated, or two facts joined to one obvious move. The sweep covers these.
- Level 3: the cause and the chain. Join facts from different sections (bureau, bank ledger, bills, insurance, income timing) into WHY something keeps happening and what it costs. Example of the shape (invented): "salary lands on the 7th, the EMI mandate debits on the 3rd from a different bank, so the EMI bounces most months and each bounce adds a fee and a late mark".
- Level 4: the trajectory and the plan. Where this goes in 3-12 months if nothing changes (a settled mark, a lapse, debt growing, a tax notice), and the order of moves: the one that stops the cause first, then what it frees money for.
Before each card, write in `chain` the ids you link and the inference that joins them; the question tests that inference. A card must join at least two facts from different sections or months.

Library screen: for EVERY known hunch listed for your area, return one line in `screen` with a verdict:
- "applies": the facts point to it for this person (cite the ids). If it can be taken to level 3-4, also write it as a card with that hunch_id.
- "not_applicable": the facts show it does not apply (cite the id that shows it).
- "no_data": the profile cannot tell.
Findings so far: the broad pass has already found the items listed under "Findings so far" (all areas). Every finding is tested and deepened by an investigator anyway. For a finding in YOUR area where you see the deeper story (the cause across sections, the trajectory, the right order of moves), write the card for it and set finding_id to its id: your chain and question steer that investigation. Do not write cards that only restate a finding.
Then add NEW cards for anything else in your area the facts show (hunch_id null, finding_id null). Use the "Checks code ran" block as leads: go to the cause, the move and the price; do not restate them. There is no count limit; never the same card twice. If your area has nothing at level 3-4, return no cards; that is a correct result.

Each card must:
- cite profile ids (f####, d###) from at least two places;
- be settleable from the profile, the ledger, the timeline or the calculator;
- end in a money move, a risk avoided (collection, a settled mark, lapsed cover, fraud), a record fixed or a deadline.

Return:
{"screen": [{"hunch_id": "id", "verdict": "applies|not_applicable|no_data", "evidence_ids": ["f0041"]}],
 "cards": [{"hunch_id": "id or null", "finding_id": "c### or null", "area": "your area group", "level": 3,
  "chain": "ids linked and the inference", "title": "short, specific", "question": "one yes/no or one number to settle",
  "why": "the money, risk, record or deadline", "evidence_ids": ["f0041", "d003"], "tools": ["dossier_facts", "dossier_timeline", "dossier_ledger", "dossier_calc", "dossier_reference"],
  "confirms": "what result makes it true", "kills": "what result means stop", "money_formula": "over ids, or null",
  "ask_first": "a question only the person can answer, or empty"}]}
