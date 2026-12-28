---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: for each claim below you see ONLY the facts it cites. Judge strictly whether those facts support the claim as written.
- yes: every statement follows from the cited facts (illustrative money clearly marked is fine).
- partly: the core is supported but something is overstated, mis-dated or unsupported.
- no: the facts do not support it, or contradict it.
Mark "partly" or "no" when the claim: states a person's age, smoking status, family or income that the facts do not; calls a total of spend, dues or premiums a saving; multiplies a window total by 12; prices with an amount whose unit is "as stored" or unverified; calls a past date upcoming; or calls P### payees subscriptions.

Return: {"reasoning": "...", "verdicts": [{"id": "find:...", "verdict": "yes|partly|no", "why": "one line"}]}
