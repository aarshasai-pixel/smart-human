# Cursor: orchestrate a platform_cards run, get the insights, measure coverage and depth

**Paste this whole file into the Cursor agent.** Replace `<DEV_USER>` with the dev stage user id the owner gives you in chat. Never write that id into a repo file.

---

## Your role

You run the insight cards engine exactly as agent-platform will run it, for one user, and measure **what the system can find and how deep it goes**:
1. run it;
2. produce the insights;
3. measure **coverage** (how much of the person's data was looked at and turned into topics);
4. measure **depth** (how far each insight goes: cause, what happens next, a priced move, steps in the person's own figures, current values);
5. note cost and time, and flag only a regression;
6. report to the owner.

**Out of scope for this run:** the send gate and the validation stages. Don't score audit verdicts, routes, or whether a finding reaches send. Those stages run as part of the chain and must not error; that's all.

**"Exactly as the system behaves"** means you drive the run only through the **platform twin** (`smart_human/agent/platform_twin.py`).
- **What the twin loads:** the same seed rows as staging (`platform_seed.plan()`): agents, instructions, tool allow-lists, plan steps, step params, policies and intents.
- **How it calls tools:** through the same smart-human tool handlers, via `service/dispatch.py`.
- **How it runs:** ready steps and queued requests run at the same time, `card_window` at a time.
- **Do not** call tools by hand to stand in for a step.
- **Do not** edit prompts, assets or code during the run.
- **Do not** skip or repeat a stage by hand.
- If the twin and `docs/agent-v1/CARDS_ON_PLATFORM_PLAN.md` disagree, report the difference. Don't work around it.

## Hard rules

1. **Never merge, push to `main`, publish `@arthvit/smart-human-client`, deploy, or run `platform_seed` against any `--api`.** `--dry-run` is allowed.
2. **Real-person data stays local.**
   - Everything a run writes stays under `runs/`, which is git-ignored. That includes `insights.md` and `runs/baseline-dev-topics.md`.
   - Never put claims, titles, amounts, names, policy or account numbers in a PR, an issue, a commit or chat.
   - Report only counts, error codes, stage names, finding ids, topic numbers (T1…) and rubric marks.
3. **Never commit `smart_human/config/staging.toml`.** It holds local-only settings.
4. **Stay general.** When a finding is shallow or wrong, name the **class** of the gap, for example:
   - stale value, a check handed to the person, unpriced move, wrong period;
   - money that is not a saving, wrong account, missed topic.

   Never propose a rule that names one user's lender, merchant, amount or account.
5. **Cost guard:** if the running cost in a run's `twin_log.jsonl` passes **$3**, stop the run with Ctrl-C and report where it stopped.
6. The model is `gemini-3.1-flash-lite` on staging Vertex (`goodscore-stage`), as the twin sets it. Don't change it.

## Steps

### 0. Preflight (no model calls)

```bash
git branch --show-current     # expect cards-quality-cost; the changes are uncommitted in this working tree:
git status --short            # do not stash, reset, pull or check out another branch
python -m pytest -q tests                                   # expect: all pass
python -m smart_human.agent.api_spec --version 0.6.1 --out /tmp/openapi-check.json --js /tmp/spec-check.js
diff <(python -c "import json;print(json.dumps(json.load(open('/tmp/openapi-check.json')),sort_keys=True))") \
     <(python -c "import json;print(json.dumps(json.load(open('clients/js/openapi.json')),sort_keys=True))") && echo "spec matches"
python -m smart_human.agent.platform_seed --dry-run > /tmp/seed.json && python - <<'EOF'
import json
d = json.load(open("/tmp/seed.json"))
ag = {w["id"]: w["body"] for w in d["write"] if w["entity"] == "agents"}
card = ag["card_investigator"]["toolIds"]
assert "cards_submit" in card and "t1_search" in card and "t6_propose_finding" not in card, card
text = json.dumps(d)
assert "Do the checks yourself" in text, "card prompt must tell the investigator to answer checks from the records"
assert "not_shown" in text and "newer_values" in text, "support prompt and get_finding must show unresolved and newer values"
run = next(w["body"] for w in d["write"] if w["entity"] == "intents" and w["id"] == "insight_cards_run")
stage_agents = [s for s in run["planSteps"] if s["type"] == "AGENT" and s["target"] != "cards_understand"]
assert all(s["params"].get("part") for s in stage_agents), "stage agent steps must carry their part"
for w in d["write"]:
    if w["entity"] == "intents" and w["id"].startswith(("insight_cards", "insight_card", "insight_support",
                                                          "insight_group", "insight_repeats", "insight_consolidate",
                                                          "insight_prioritize")):
        steps = {s["id"]: s for s in w["body"]["planSteps"]}
        for s in steps.values():
            if s["type"] == "AGENT":
                assert s["id"] + "h" in steps, f"{w['id']}: {s['id']} has no reply hand-in step"
print("agents", len(ag), "stage agent steps", len(stage_agents), "skipped", d["skipped"])
EOF
python -m pytest -q tests/agent/test_no_overfit.py
test -f runs/baseline-dev-topics.md && echo "baseline topics present (local only)"
```
**Gate:** every command passes. If one fails, report it and stop.

### 1. Mock run (free): the request chain

```bash
APP_ENV=staging python -m smart_human.agent.platform_twin --user TEST01 --source "stage_v1:TEST01" \
  --investigator-mode platform_cards --llm mock --out runs/orch5-TEST01-mock --no-write
python -m smart_human.agent.twin_report --out runs/orch5-TEST01-mock > runs/orch5-TEST01-mock/report.json
```
**Gate:** `review_queued` is true and `request_errors` is 0. The plain mock writes no real answers, so this step only proves that the chain from `insight_cards_run` to `insight_review` runs.

### 2. Gemini run on a fixture user

```bash
APP_ENV=staging python -m smart_human.agent.platform_twin --user TEST01 --source "stage_v1:TEST01" \
  --investigator-mode platform_cards --llm gemini --out runs/orch5-TEST01-gemini
python -m smart_human.agent.twin_report --out runs/orch5-TEST01-gemini > runs/orch5-TEST01-gemini/report.json
python -m smart_human.agent.twin_insights --out runs/orch5-TEST01-gemini
```
**Gate:** `request_errors` is 0, and `intents` includes card, gap, support, group, consolidate, repeats and prioritize.

### 3. Gemini run on the dev stage user, and its insights

```bash
APP_ENV=staging python -m smart_human.agent.platform_twin --user <DEV_USER> --source "stage_v1:<DEV_USER>" \
  --investigator-mode platform_cards --llm gemini --out runs/orch5-dev-gemini
```
While it runs, read `runs/orch5-dev-gemini/twin_log.jsonl` every few minutes:
- the running cost (the sum of `cost` on `kind: model` rows);
- the intent counts;
- any `request_error` row.

Apply the cost guard. When the run ends, check **the chain finished**: `review_queued` is true in the report and the intents include gap, support, group, consolidate, prioritize and audit. If it stopped, report the last intent that ran, its agent outcome (`agent_end` rows) and the hand-in step's result. Do not restart a stage by hand. Then:

```bash
python -m smart_human.agent.twin_report --out runs/orch5-dev-gemini --base runs/orch4-dev-gemini \
  > runs/orch5-dev-gemini/report.json          # against the last complete run
python -m smart_human.agent.twin_insights --out runs/orch5-dev-gemini   # writes runs/orch5-dev-gemini/insights.md
```
`insights.md` lists every finding with its claims and cited ids, money formula and steps. It stays local.

### 4. Measure coverage and depth

**A. Coverage, from `report.json`** (`new`, with `change` against the previous run):

| Measure | Last full run | Aim |
|---|---|---|
| `coverage.catalogue_answered` / `catalogue_total` | 26 / 47 | all, or each miss in `didnt_finish` |
| `coverage.hunches_screened` / `hunches_served` | 49 / 183 | up; each miss accounted for |
| `coverage.v1_accounted` / `v1_leads` | 0 / 76 | up |
| `cards.answered` / `cards.built` | 59 / 106 | ≥ 90% |
| `depth.signal_areas_with_live_finding` / `signal_areas` | 9 / 30 | up |
| `depth.signal_areas_covered` / `signal_areas` | 29 / 30 | all |

**Topic coverage, against `runs/baseline-dev-topics.md`** (local only):
- For each topic T1–T15, mark **found** (a live finding states it) and **deep** (the definition is in that file).
- Match by the **cues** column, not by titles: read each live finding's claim, action and steps, and the members merged into it. A finding can cover more than one topic. For each topic you mark found, give the finding id. The last run was scored 7 / 15, but read by hand it covered about 10 / 15, mostly because society loans, the rate rise and the surplus-to-costliest-loan topic were worded differently.
- Compute **topics found %** and **topics deep %**.
- List topics the run found that are not in the baseline, by area and class only. If a new topic is real, say so: the baseline is not complete.

**B. Depth, from `report.json` `depth`:**

| Measure | Last full run | Aim |
|---|---|---|
| `d3_or_deeper` / `live` | 15 / 15 | keep |
| `d4` | 0 | up (one insight across areas and time) |
| `priced` / `live` | 6 / 15 | up |
| `with_aha` / `live` | 8 / 15 | up |
| `steps_personal` / `steps` | 16 / 45 | up: steps in the person's own figures |
| `findings_handing_off_checks` | 0 | 0 |
| `findings_with_stale_values` | 0 | 0 |
| `own_questions_per_yes_card` | 1.37 | up |

**C. Depth, by reading `insights.md`.** Read it alongside the dossier facts the findings cite: `dossier/facts.json` in the context folder, which is the newest folder under `runs/orch5-dev-gemini/runs/<DEV_USER>/`. Mark every live finding on six points:
1. **what:** the fact, with the newest value and its date;
2. **why:** the cause, or why it keeps happening;
3. **next:** what happens in 3–12 months if nothing changes;
4. **priced:** what the move saves, recovers or avoids, over ids, with the right period;
5. **personal:** the steps name the account, the amount and the date from the person's records. No step asks the person to check something the records hold: a balance, a charge, a letter, a credit, a total or a buffer;
6. **current:** no cited value has a newer value elsewhere in the dossier.

Give each finding a depth score of 0–6 and report the average. For every finding that loses point 5, say which records check was handed back and which tool could have answered it (`t1_search`, `dossier_timeline` or `dossier_calc`).

**D. Cost and time, recorded but not gated.**
- Report `cost`, `tokens`, `wall_seconds`, `cards.avg_cost` and `by_role`.
- The last complete run was $2.18 and 669 s, up from $1.74 and 389 s. The aim is back near $1.75 and 400 s.
- Flag only a rise of more than 20%, and name the role that caused it.
- Suggest a saving only where it costs no coverage or depth, for example:
  - a role whose calls end with no submit;
  - a stage that repeats work;
  - cards that come back "no" on the first call.

**E. Chain health (no scoring).**
- Report `request_errors`, `tool_errors` by code and `t6_problem_codes`.
- Check codes, with their newer rules:
  - 14: stale value, including a balance older than the newest message balance;
  - 12: a tax deduction or limit counted as the saving;
  - 15: typed-in numbers, or money that is only a rate;
  - 19: a records check handed to the person, a rate asked for while the dossier holds one, or a buffer without its amount;
  - 21: a month's money in used as spending (or out as income);
  - 22: money that is only a difference or sum of balances, limits or sanctioned amounts;
  - 23: a deadline before the data cut-off written as still ahead.

  A high count of one code means the investigator keeps meeting that check. Report it as a prompt gap, not a pass or fail.
- `bare_constant` errors from `dossier_calc` now name the id that holds the typed number. Report whether the count fell from the 65 in the partial run.
- `tool|cards_submit` rows come from the reply hand-in step after each stage agent:
  - `skipped: already submitted` is normal;
  - `from_reply: true` means the agent answered in text and the hand-in stored it. Count these;
  - `missing_input` means the agent left no text.

  Take these counts from `report.json` `handins`, not by counting log rows yourself.
- `model_turns` in the report counts empty model turns (no text and no tool call) by role, and `by_finish` gives the finish reasons. Last run, 39 agents ended empty. Report whether empty card turns end with `MAX_TOKENS`: the card output cap is now 16,000 tokens.
- Check 20 is new: a finding that says there is nothing to act on goes back as the card's "no".
- `limit_reached` should be 0: card steps no longer count against the run-wide proposal cap.
- `part_mismatch` should be near 0: a card's open part is closed when it settles.

### 4b. Five-user orchestrated run (breadth), added 28 Dec

Use this when the owner gives you a **list of stage users** (a file `runs/.sheet_ids.txt`, one id per line, git-ignored) and a **reference set** (the owner's sheet, a CSV at `runs/sheet_insights.csv`, or read through the Sheets connector). It is the same twin run, for several users in parallel. You still do not deploy, and you do not call tools by hand.

**4b.1 Data check first (no model calls), per user.**
```bash
export APP_ENV=staging AGENT_SOURCE_CACHE=$PWD/runs/.stage_cache
python -m smart_human.agent.sources.stage locate --user <id> > runs/.loc/<prefix>.txt
```
Each user needs a profile page, SMS, emails and an API record. Drop a user without them and say so. `AGENT_SOURCE_CACHE` must be set to a private folder or the run fails with "no raw data for this user".

**4b.2 Run them in parallel, at most 7 at once** (one `platform_twin` process per user, `--investigator-mode platform_cards --llm gemini`, a new `--out runs/orchN/<prefix>` each), then `twin_report` (redirect stdout to `report.json`) and `twin_insights` per user. Guard: any run past **$3** is stopped and reported. Expect $1.2-1.6 and 420-490 s a user on the current code.

**4b.3 Measure, per user (counts only):** catalogue answered (now **55** entries, including 8 general classes), `patterns` cards built and answered (the sweep's `not_enough_data` patterns, cap 36), cards answered/built, live findings, priced, with aha, `d4`, empty model turns, "no cards_submit call", cost, wall time. A chain that ends before the grouping, audit and review is a failure to report.

**4b.4 Compare with the reference set, by topic.** For each of the reference's top issues for that user: found (a finding title or first claim), partial (inside another finding), missed. For each miss tag the cause: **plumbing** (no card, card did not finish), **tool** (the search found nothing), **model** (the card answered no), **wording**. Also check the raw data holds the entity (count of matches): a topic with no raw evidence is not a miss. Read every finding for accuracy: inverted direction, past deadline shown as upcoming, owed amount shown as a saving.

**4b.5 Pass bars (breadth round):** chain completes for every user; catalogue 55/55 for most; at least 70% of built cards answered; 12-25 live findings; at least 60% of the reference's top issues found per user; at most $1.8 and 600 s a user. Report the table of counts, the miss list by class and cause, and a better / same / worse line against the last run of the same users (`runs/orch9`, `orch11`).

### 5. Report and stop

Write `runs/orch-summary.md`, which stays local, with:
- the preflight results;
- for steps 1–3, from `report.json`: cost, tokens, wall time, intents, coverage, card outcomes, `didnt_finish` by reason, and the change against the previous run;
- **coverage**: tables A and the topic coverage (T numbers only, no claim text);
- **depth**: table B and the per-finding depth table: finding id, area, depth, the six marks and the score. No claim text;
- cost and time with any regression flagged;
- for each gap, the class of cause and a general fix, with the file it would touch.

Then send the owner a short message with:
- topics found % and topics deep %;
- the average depth score, and the `steps_personal`, `findings_handing_off_checks` and `findings_with_stale_values` counts;
- catalogue, hunch and lead coverage;
- cost and wall time;
- the three biggest gaps;
- the paths of `runs/orch-summary.md` and `runs/orch5-dev-gemini/insights.md`.

**Stop there.** Don't fix, merge or publish. The owner decides the next step.
