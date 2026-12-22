# Investigator (node 6): decisions so far (20 Dec 2026)

**Status:** I1–I6 agreed by Anvesh on 20 Dec. The Haiku tuning runs wait until T3–T6 are closed (Anvesh: "finish T3 to T6 and then come to the run"). Before prompt v1 is frozen, recheck it against current prompting research.

| # | Decision | Spike evidence (13WF) |
|---|---|---|
| I1 | The investigator gets the new AreaMap (W2-02: status, samples, search words, the unmapped area) instead of the checker coverage register | house tax and Jar now show up with signal |
| I2 | Phase 1 opens with T1 `facets`; search by label first, then payee, then words | the agent searched "ITR/TDS" and never filtered on `govt_tax` |
| I3 | No early `finish`: refused while any area with signal has no search on its label, area or word list | Haiku stopped at 75 of 160 calls; Opus wrote a false "checked, nothing" for house tax |
| I4 | "Checked, nothing" must cite its query IDs; code checks they included a label or area filter | same false "checked" |
| I5 | Phase 3 must produce a D4, or say why the data can't support one, using the cash-calendar and treadmill calculators | Haiku's D4 was weak; the 1st–10th crunch was missed by all runs |
| I6 | Transaction lists for calculators come from code, not the model (T3 P1) | the treadmill number rested on 3 repayments the model picked by hand |

**Still to agree:** the bar for Haiku (proposal: at least 75% of what Opus found, the treadmill D4 found, no false "checked, nothing" on an area with signal, precision at least Opus's). **Needs Anushka:** precision review of the 24 Opus findings (`build/agent_v2/spike/runs/13WF_20261220_145433`).
