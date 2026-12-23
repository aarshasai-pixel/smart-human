# Propose findings, then investigate each finding

Date: 23 Dec 2026. Branch `deep-finding-investigation`. Counts and IDs only.

## What changed

The investigator steps are now:

1. **Propose findings.** Each group session, then unmapped, receives `all_areas` (the full area map) plus its own areas. The model proposes findings in the standard structure, with evidence IDs on every claim. Code stores the proposal as a `draft`. It does not run the T6 checks.
2. **Investigate each finding.** One session per draft finding. Input is that finding, its area, and `all_areas`. The session uses the rest of the tools, then updates the finding (`status` becomes `proposed`) or drops it.
3. **Closing** still writes opportunities and D4 findings, as drafts.
4. **Investigate each closing draft** the same way as the propose drafts.

The auditor stays independent and still runs once per `proposed` finding.

Staging also keeps a process cache of GCS trace and row shards, accepts `sum_evidence` values as `{value, source}`, and does not count `session:end` cost twice.

A platform one-area call with no session still uses the old T6 checks.

## Step input and output

| Step | Input | Output |
|---|---|---|
| Propose | `all_areas`, session areas, profile sections, run context | `findings.jsonl` rows with `status=draft` |
| Investigate | the draft finding, including claims and evidence IDs | the same `finding_id` with `status=proposed`, or `removed` |
| Closing | investigated findings and `all_areas` | further `draft` findings |
| Investigate closing drafts | each new draft finding | the same `finding_id` with `status=proposed`, or `removed` |
| Audit | one `proposed` finding | verdict on that finding |

## Audit close

The last staging run stalled because 3 audits never wrote a verdict. This change keeps:

- auditor step pin: 40 tool calls, 40 turns, 400,000 tokens, 180 s;
- required `submit_verdict`;
- `insight_audit_settle`, which holds a finding with no verdict as `audit_incomplete` and then asks for review.

## Out of scope here

No staging reseed, deploy, or real-user rerun in this change.
