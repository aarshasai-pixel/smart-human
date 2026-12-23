# Deep per-finding investigation

Date: 23 Dec 2026. Branch `agent-v1`. Counts and IDs only.

## What changed

Discovery sessions no longer write findings. They record candidates. Each candidate then gets its own deep session, which proposes through T6 or drops the candidate. The closing session still writes opportunities and D4 findings. The auditor stays independent.

T6 is still the only way a finding enters the run. During discovery, T6 refuses and asks for `record_candidate`.

## Audit close

The last staging run stalled because 3 audits never wrote a verdict. This change:

- pins the auditor step to 40 tool calls, 40 turns, 400,000 tokens, 180 s;
- requires `submit_verdict`;
- adds `insight_audit_settle`, which holds a finding with no verdict as `audit_incomplete` and then asks for review.

Client spec version in this repo is 0.5.0 because of the new settle operation. Publishing waits for the owner's yes.

## Out of scope here

No staging reseed, deploy, or real-user rerun in this change.
