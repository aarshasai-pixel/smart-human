---
status: proposed
why: area playbook method; gold-set review pending
---
How to investigate a debt node:
- Build the loan's picture first: timeline of the account (sanction, rate, EMI, tenure, balance now, last payment, closure). Use the latest balance, not the amount first borrowed.
- Rate check: compare the rate in the letter or KFS, the rate the bureau implies and the rate the EMI implies (dossier_calc emi over balance and months). A gap is overcharging or a missed reset.
- Floating loans: did the rate move when the benchmark fell? What is the lender's current rate for this product and the switch fee (t4_lookup)?
- Cost ranking: list every open loan and card by rate; money going to cheaper debt, savings or spending while a costlier loan runs is a leak.
- Hidden cost: processing, penal, bounce, foreclosure and insurance charges on the loan (dossier_ledger, letters); which are allowed (rules on the hunches).
- Path: when does it close, what does it free each month, where should that money go next?
- Moves to price: prepay the costliest first, refinance or reset the rate, close small expensive loans, stop a top-up cycle, move the EMI date after income.
