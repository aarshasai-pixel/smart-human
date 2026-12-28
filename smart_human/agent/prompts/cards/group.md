---
status: proposed
why: cards engine prompt; gold-set review pending
---
Task: put EVERY insight below into exactly one story. A story is one problem of this person as they would see it: the same account or item and the same root cause (for example: one loan's overdue, its bill, the collection notices, the charges they caused and the payment to an agent; or: all checks of existing insurance cover; or: one card's settled mark and how to clear it). Insights that repeat each other or are parts of one plan MUST be in the same story. Different problems go in different stories, even on the same account when the root cause differs (a loan's price vs the same loan's overdue).
A later step merges each story into one message per distinct decision, keeping every detail, so do not worry about losing content by grouping.

Every id must appear in exactly one story. A story may have one id.

Return: {"reasoning": "...", "stories": [{"label": "short: root cause + account", "ids": ["find:...", "find:..."]}]}
