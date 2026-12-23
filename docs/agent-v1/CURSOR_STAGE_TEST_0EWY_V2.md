# Cursor spec: staging test for user 0ewY after agent v1.2

Date: 23 Dec 2026. Run this only after `CURSOR_PUBLISH_AGENT_V1_2.md` is done and its smoke checks pass.
It replaces §4–§7 of `CURSOR_SESSIONS_0EWY_HANDOVER.md`.

What this test answers:
1. Do the area rules from the sheet give each fact an area on real v3 data? Target: under 5% of facts with no area,
   not counting payments with an unknown payee.
2. Does the investigator, with sessions, find more and better findings on 0ewY than the last staging runs (1–6
   findings) did?

---

## 0. Rules for this test

- **Real people's data.** User `0ewYAcXtze77gAWMQIkX`, and the users in the sheet's test-output Drive folder, are real
  people.
  - **Repo files, chat messages and logs may contain only:** counts, IDs (run, context, finding, fact and item IDs),
    area names, labels, rule numbers, check numbers, verdicts, costs and times.
  - **They must not contain:** message text, names, amounts, account numbers, finding titles, claim text or profile lines.
- **Keep the data on the machine** that already has it. Delete local copies at the end. Do not upload a user's
  pipeline folder anywhere unless the owner says yes in chat for that user and that bucket.
- Every step marked **OWNER'S YES** waits for an explicit yes, one per step. Never print or store a token.
- The privacy guard (`allow_real_users = false`) and `[stage] allow_users = false` stay as they are, except during the
  one approved run in Part C. Turn them back off straight after it.
- Do not change rules, prompts or assets to fit one user. If a result suggests a rule about this user's lenders,
  bills or messages, report it as a sheet change for the owner to consider.

---

## Part A: the area rules on the sheet's test users (free, local, no model)

The sheet's "Start here" tab names the final-check users: gPkS, bNF4, 5cA4, lSJd and sh4o. Their v3 run folders are in
the Drive folder linked from the "Aarsha - agent" tab ("Test output"). Each user folder holds `n4`, `n5`, `n6`, `n7`,
`n8` and `n9` in their v3 versions, and `_private`.

1. Download one user's folder at a time to a local working folder outside the repo, for example `~/sh_area_check/<uid>/`.
   Rename the node folders to the names the agent reads:
   - `n4v3` → `n4`, `n5v3` → `n5`, `n6v3` → `n6`, `n7v3` → `n7`, `n8v3` → `n8`, `n9v3` → `n9`;
   - or copy the files in.

   You need these files: `n3/messages.jsonl`, `n4/facts.jsonl`, `n6/facts.jsonl`, `n6/documents.json`,
   `n5/ledger.jsonl`, `n7/labels.jsonl` or `n7/ledger_categorised.jsonl`, and `n8/bureau.json`.
   - If `n3/messages.jsonl` is missing, ask the owner where the N3 output is. Without it, facts are still counted but
     items have no text.
2. Run:

   ```bash
   python -m smart_human.agent.area_check --folder ~/sh_area_check/<uid> --user <uid> --json ~/sh_area_check/<uid>.json
   ```

   It prints counts only. The `--json` file also has example fact IDs; keep it outside the repo.
3. Report one row per user (copy the numbers from the output):

   | user | facts | with area | no area on purpose | unknown payee | no area | % no area | % no area not counting unknown payees | meets <5% | top 3 labels with no area (counts) |
   |---|---|---|---|---|---|---|---|---|---|

   Compare with the sheet's "Start here" table: new rules 4.8% and 0.7% on gPkS, lSJd and sh4o.
4. For each user, report the five labels with the most facts with no area, with counts. Using the example fact IDs in the
   `--json` file, look at up to 3 facts per label locally. Write down which rule should have caught each one, or that
   no rule covers it, as a proposed sheet change. Report rule numbers and labels only, never the text.
5. Run `rm -rf ~/sh_area_check` when done.

**Pass:** every user is under 5% on `pct_no_area_excluding_unknown_payee`, and no run fails with `AssetError`. That is facts with no area ÷ all facts, with unknown payees left out of the count but kept in the total (the owner's decision, 23 Dec). `meets_target` checks the same.

---

## Part B: a v3 run folder for 0ewY (**OWNER'S YES**: it costs model calls)

0ewY has only older pipeline runs. Its v2 folder has no fact rows and an empty ledger, so the fact rules cannot run on
it yet. To get a v3 folder:

1. Ask the owner whether a profile-facts bundle for 0ewY exists in the team's `FACTS_STORE`.
   - **If it does,** run profile-builder on it:

     ```bash
     cd profile-builder
     export FACTS_STORE=<the store>
     export SH_VERTEX_MODEL=gemini-3.1-flash-lite SH_VERTEX_THINKING=LOW
     ./run.sh 0ewYAcXtze77gAWMQIkX
     ```

     Leave `PROFILE_STORE` unset, so nothing is published.
   - **If it does not,** profile-facts has to run first, from 0ewY's raw input. Get the cost estimate from that
     repo's README and ask the owner before starting.
2. Keep the output on the machine where it ran (`profile-builder/runs/0ewYAcXtze77gAWMQIkX/`).
3. Run the area check on it, as in Part A step 2, and report the same row.

If the owner says no to Part B, skip it and go to Part C with tables mode.

---

## Part C: the staging run on 0ewY

### C.1 Choose the data, and write down which was used

| Option | What runs | Needs |
|---|---|---|
| **C1. Tables mode** (default) | `stage_v1` builds the folder from the stage tables. There are no fact rows, so areas come from the item lookups (with the v1.2 changes: renamed and new areas, no area for ordinary bank notices, government-benefit words). This compares directly with the last staging runs. | nothing extra |
| **C2. Prepared v3 folder** | The Part B folder is copied to the prepared-folder path for this user. The 284 fact rules and the full ledger run in staging. | **OWNER'S YES** to upload this real user's folder to the staging bucket (the 0ewY guide says to keep it local), plus Part B |

### C.2 Run

| Step | Action | Approval |
|---|---|---|
| 1 | Add `0ewYAcXtze77gAWMQIkX` to `[agent] allowed_users` in `smart_human/config/staging.toml`, and redeploy the config. Do not use `[stage] allow_users = true`, which opens all 100 users. | **OWNER'S YES** |
| 2 | Set `[agent] allow_real_users = true` in staging. | **OWNER'S YES** |
| 3 | Agree a cost cap with the owner; $3 for the whole run is suggested. The investigator stops itself at `max_usd` 8.0, shared by all sessions. For a lower hard cap, the owner must say so before the image is built (`assets/limits.toml`). Otherwise, watch the cost and stop the job if it passes the cap. | **OWNER'S YES** |
| 4 | For C2 only: upload the Part B folder to the prepared-folder path (see `STAGE_USERS_TESTING.md`). | **OWNER'S YES** |
| 5 | Run `python -m smart_human.agent.trigger --user 0ewYAcXtze77gAWMQIkX --send --force`. | after 1–3 (and 4 for C2) |
| 6 | Watch the worker logs (`gcloud run services logs read smart-human-agent-worker --region asia-south1 --limit 50`) and the run folder `gs://goodscore-profile-stage/smart-human/agent/runs/<context_id>/`. If the cost passes the cap, stop the job. | |
| 7 | **Turn off** steps 1 and 2 straight after the run, even if it failed, and redeploy the config. For C2, also delete the uploaded folder unless the owner says to keep it. | |

---

## Part D: what to collect (counts and IDs only)

From the run folder:

1. **`area_map.json`:**
   - `rules_version` and `areas_version`;
   - items by status: with signal, offers only, no data, unmapped (label gap and unknown payee);
   - `fact_coverage`, for C2 only;
   - the areas with signal, by name.
2. **`fact_areas.jsonl`** (C2 only): facts by outcome and by step, the 10 rules used most, and facts with `not_spent`.
3. **`investigator_sessions.json`:** for each session, `stopped`, `finished`, `tool_calls`, `cost`, `proposals` and
   `findings_added`.
4. **Trace, per session:** calls to `t1_search`, `t1_get`, `t2_profile_page`, `t3_calc` and `t6_propose_finding`; errors
   by code (`not_read`, `weak_check`, …); T6 rejections by check number (1–11).
5. **`coverage.jsonl`:** rows by status, and the number of `dismissed` entries on `nothing_found` rows, with their reasons.
6. **`findings.jsonl`:**
   - the count;
   - counts by area (are any of the 6 new areas there?), kind and depth;
   - the number that cite `page:` lines;
   - the number of opportunity kinds.
7. **Audit:** verdicts by type; any auditor stopped on tokens.
8. **Totals:** wall time and cost (investigator, auditor, all).

Score the findings with `python -m smart_human.agent.eval_review --run <local copy of the run folder> --out <path outside the repo>`.
Compare them, locally, with the earlier runs and the prompt-only list of about 20. The repo gets counts only: matched,
new and valid, missed (by area), wrong.

Write one results section at the end of `docs/agent-v1/STAGING_RUN_RESULTS.md`, with counts only. Say which data
option was used (C1 or C2).

---

## Part E: pass criteria

| Check | Pass |
|---|---|
| Area rules (Part A) | Every sheet test user is under 5% no area, not counting unknown payees. No `AssetError`. |
| Area map (Part C) | `area_rules_v1.1` and `areas_v1.1` are used, with no `food_delivery`. For C2: under 5% of facts with no area, not counting unknown payees. |
| Sessions | Every planned session ran, or was cut by the budget with a reason. None ended in `error:`. |
| Reading | Every group session made `t1_get` calls. No `nothing_found` on an area with items is missing its `dismissed` list. |
| Findings | At least 10 kept after dedupe (the last runs: 1–6). At least 2 at D3–D4. At least 1 opportunity kind. No two findings about the same issue. |
| Audit | No auditor stopped on tokens. At least 60% of findings pass, or pass with edits. |
| Cost and time | Under the agreed cap. Investigator under 1500 s. Whole run under 30 min. |
| Clean-up | The switches are off again. Local copies of real data are deleted. The repo holds counts only. |

If findings stay low while the reading checks pass, report which sessions found nothing and their coverage reasons.
With C1 that points at the thin table data; C2 with the v3 folder is then the next test to ask the owner about.

---

## Part F: against overfitting (after 0ewY; each run **OWNER'S YES**)

Run Part A on every user in the test-output folder. If the owner agrees the cost, run Part C (C1) on one other stage
user with a different shape (loan-heavy, mostly UPI, or few SMS), and report the same counts.
