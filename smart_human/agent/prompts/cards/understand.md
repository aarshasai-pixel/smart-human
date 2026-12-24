---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: read the whole dossier and understand this person before anyone looks for insights.

Return:
{"reasoning": "...",
 "summary": "5-8 lines: who this person is financially, debts, credit health, income visibility, cash, protection, with ids",
 "tensions": [{"tension": "a conflict or risk, e.g. good score but all debt at NBFC rates", "evidence_ids": [...]}],
 "interactions": [{"entities": ["item A", "item B"], "how_they_interact": "...", "evidence_ids": [...]}],
 "stands_out": ["unusual facts worth a closer look, with ids"],
 "data_blocks": ["what is missing that blocks deeper insight (e.g. income not readable)"]}
Give every real tension (at least 3) and every interaction between accounts, sections or messages you can see. Note in data_blocks what is missing, and in stands_out anything in a note that a summary field does not show.
