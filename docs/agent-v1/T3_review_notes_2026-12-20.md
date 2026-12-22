# T3 calculators: review notes (parked 20 Dec 2026)

**Status:** parked by Anvesh on 20 Dec; to be discussed before T3 is closed. The spec `T3_calculators.md` is unchanged. Measured on 13WF (spike Opus run `13WF_20261220_145433` and the current pipeline's `phase3/events_txn_dedup.jsonl`, rows marked `dup_of` excluded).

## Findings

1. **The treadmill number rests on 3 hand-picked payments.** Opus's `funded_by_new_loans_share` (calc:24, calc:25) got 3 repayments totalling ₹39,020; the pipeline's de-duplicated list has 26 lender repayments in Oct 2026 totalling ₹75,607. One ₹28,320 repayment was 73% of the total. The LLM chose the inputs (A1 kept in letter, not in spirit). VALIDATED.
2. **"Within N days of a payout" happens by chance.** With Opus's own 4 October payouts, a random October day falls within 7 days after one 45% of the time, within 11 days 65%. 7 and 11 days both gave 85%, so the default window can't be set from this. VALIDATED (13WF only).
3. **The current pipeline misses most loan payouts.** Lender credits Apr–Oct 2026 are ₹11–₹145 a month except Jul (₹11,985) and Aug (₹13,765); Opus found real payouts of ₹14,994–₹25,500 in emails and loan documents. A flow measure (new loan money vs repayments) FAILS TODAY until N5A captures disbursals.
4. **`median_change` (1.5× own median, ≥ ₹1,000) flags too much:** 95 category-months in 15 months on 13WF (71 at ≥ ₹5,000). The ₹ minimum is not the issue; the 1.5× rule is loose for a growing business. VALIDATED (13WF only).

## Proposals (not yet agreed)

| # | Proposal |
|---|---|
| P1 | Calculators that need many transactions take a filter; code pulls every row from the de-duplicated ledger (v1: `events_txn_dedup.jsonl` without `dup_of`; v3: N5B). The LLM never types a list of transactions. |
| P2 | Treadmill = monthly flow (new loan money in vs loan repayments out, against income where known). The timing view stays, always reported with its chance level; a finding may use timing only when clearly above chance. |
| P3 | Replace yes/no `median_change` with `unusual_months`: per category, months ranked by ₹ above the user's own median (≥ 3 months of history). |
| P4 | Build `cash_calendar` and `proven_cycle` (in the spec, missing from the spike): the 1st–10th crunch all three runs missed. |
| P5 | Defaults: 7 days for the timing view (with chance level), ₹1,000 floor for the ranking; both NOT TESTED until the ledger has real payouts. |

**Dependency outside T3:** P2 needs loan payouts captured by the profile (N5A disbursal events).
