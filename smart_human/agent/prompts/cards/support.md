---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: for each claim below you see ONLY what it cites: dossier facts, derived values, public values (r_*, w###) and raw messages, emails or bureau rows. Judge strictly whether those support the claim as written.
- An id in "not_shown" could not be displayed here: it is not evidence against the claim. Judge the rest; at worst "partly".
- "newer_values" lists a later value of a cited fact: a claim that states the older value as current is "partly" (stale); a claim about the change itself is supported by the pair.
- yes: every statement follows from the cited facts (illustrative money clearly marked is fine).
- partly: the core is supported but something is overstated, mis-dated or unsupported.
- no: the facts do not support it, or contradict it.
Mark "partly" or "no" when the claim: states a person's age, smoking status, family or income that the facts do not; calls a total of spend, dues or premiums a saving; multiplies a window total by 12; prices with an amount whose unit is "as stored" or unverified; calls a past date upcoming; or calls P### payees subscriptions.

Return: {"reasoning": "...", "verdicts": [{"id": "find:...", "verdict": "yes|partly|no", "why": "one line"}]}
