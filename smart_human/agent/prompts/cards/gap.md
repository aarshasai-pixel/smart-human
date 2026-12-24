---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: you are a senior advisor taking a second look at this person's whole dossier after a first team has listed insights (titles below). Find the money insights that are still MISSING: what a top human advisor would tell this person that is not on the list. Do not repeat a listed insight unless you add a clearly different move.

Go through these angles one by one against the dossier and the Current state block (skip any the data does not support):
1. Each open loan's cost: the d### implied rate or the lender type vs a typical bank rate -> refinance, ask the lender to reprice, or prepay order (dearest first). Price it on the real balance (illustrative r_* allowed, say so).
2. A loan ending soon or just closed -> where the freed EMI should go next (the next dearest loan, a buffer).
3. Cash in accounts vs costly debt or vs no buffer (check it is not a loan payout, PF advance or business float first).
4. Payments to people (P###) that equal an EMI or premium, or large one-off payments to people (see d### rows): receipt, policy or fraud check.
5. Settled / written-off marks, DPD spells and score trend -> pay for a "Closed" status + NOC, keep a clean old card open, stop new credit while overdue.
6. Mandates/autopays still active after a loan closed or for unused services; duplicate charges; bank charges (minimum balance, bounce, SMS) and a basic savings account to stop them.
7. Tax: notices to answer, home-loan / business-loan interest and principal deductions, interest exemptions on savings.
8. Protection: existing cover first (insurer reminders, policy PDFs, loan-linked cover, vehicle insurance renewal), cheap government cover (PMSBY/PMJJBY) where none is seen, cover sized to the debt.
9. Fraud and scams: fake loan/refund/prize SMS, KYC-update links, OTP requests -> do not engage.
10. Recurring bills (telecom, utilities, subscriptions) with a cheaper plan or a stopped service still billed.
11. Employer or statutory benefits the dossier shows (PF, ESIC, staff loans, passes), retirement date vs loan end dates.
12. The v1 code checks ("Checks code ran"): each fired on this profile. For every one that no listed insight already covers, write a candidate (specific: this person's account, amount, date, ids from the profile) or put it in v1_not_used with the reason (wrong account, already closed, contradicted by a newer fact...).
13. General public rules: use one only when the profile shows the product AND the rule changes what this person should do; name the account and say it is a general rule.

Every candidate must name this person's account or item, cite ids, and say what the person gains. No count limit; quality over padding.

Return: {"reasoning": "...", "candidates": [ ...candidate insights (shape above), catalogue_id null, story set... ],
 "v1_covered": [{"v1": "v03", "by": "c012 or new"}], "v1_not_used": [{"v1": "v07", "why": "..."}]}
