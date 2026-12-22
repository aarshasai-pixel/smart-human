# Testing the insight agent on stage users (a user ID is enough)

Status: built and checked locally on 22 Dec 2026, 186 tests pass. Nothing is deployed and nothing is committed.
These are real people's data: the rules in §0 apply.

## 0. Rules

- Staging only. Never print, log, commit or paste message text, names, numbers or amounts from these users. Counts and IDs only.
- The agent's privacy guard stays: with `[agent] allow_real_users = false`, no real model call runs on these users.
  Turning it on, publishing to the staging bucket and turning on `[stage] allow_users` each need the owner's yes.
- A paid model run needs the owner's yes and an agreed cost (about $0.5–1.5 a user).
- The data cache (`AGENT_SOURCE_CACHE`) holds raw data: keep it in a private folder (owner-only) and delete it after testing.

## 1. What it is

A new source kind, `stage_v1:<user_id>` (`smart_human/agent/sources/stage.py`). From the user ID alone it finds the user's data,
using the locations in `[stage]` of `smart_human/config/staging.toml`:

| What | Where (staging) | Used as |
|---|---|---|
| Profile page | `gs://goodscore-profile-stage/smart-human/md/profiles/<n>_<user_id>_profile.md` (100 users) | the profile page (`t2_profile_page`) |
| SMS | `goodscore-stage.goodscore_poc.raw_sms_dump_5k_users` | T1 items, exact copies removed |
| Emails | `goodscore-stage.goodscore_poc.gmail_messages` | T1 items (sender = domain only) |
| App API data | `goodscore-stage.instinct.user_api_bundle` | credit report → `bureau.json` through the pipeline's own N8 adapter |
| Attachments | `gs://gs_email_pdf-stage/gmail-inbox-export/<user_id>/` | counted only (reading them needs the pipeline's N6) |
| Prepared folder | `gs://goodscore-profile-stage/smart-human/agent/users/<user_id>` | used first when it exists |

The made-up TEST01–05 live in the prepared folder, so `[agent] source = "stage_v1:{user}"` serves them exactly as before.

How a stage user is read:

1. **Opening pulls nothing.** The guard (`is_fixture`, `allow_real_users`) runs first; a refused user's data is never read.
2. **First read.** The source pulls the user's rows once (about 25 s for a large user) and writes a small folder in the
   `facts_v1` layout to the local cache: messages, the bureau file, the profile page, and a private list of names used only
   for masking. `FactsV1` then reads that folder, so every T1 and T2 tool, the IDs and the masking work unchanged.
3. **Profile.** The uploaded page has no structured JSON. `insight_load_profile` answers with `page_only: true`, the page's
   section headings and `data_sources` (where each part came from, with counts). The investigator reads the page with
   `t2_profile_page(section=...)`. `t2_outline`, `t2_section` and `t2_fact` say no profile. Run prep lists "profile page only".
4. **Masking.** The profile page is now masked like every other tool result. This was a gap before: the old N9 page was
   already coded, but an uploaded page may carry names and numbers.

Limits in this mode: messages have no N4 labels and no N5/N7 ledger, so area discovery leaves more items unmapped. Locked PDFs
and attachments are not read, and bill items from the app (`prefetched_bill`) are not mapped yet. For the full picture, run the
pipeline on the user and publish its facts folder to the prepared place.

## 2. Commands

Run from the repo root with `APP_ENV=staging` and Google credentials (`gcloud auth application-default login`). Set
`AGENT_SOURCE_CACHE` to a private folder.

```bash
export APP_ENV=staging AGENT_SOURCE_CACHE=<private folder>
python -m smart_human.agent.sources.stage list                   # users with an uploaded profile (100)
python -m smart_human.agent.sources.stage locate --user <id>     # where each part is, with counts and dates
python -m smart_human.agent.sources.stage build  --user <id>     # pull once into the cache; prints the report (counts)
python -m smart_human.agent.sources.stage build  --user <id> --publish   # OWNER'S YES: also copy to the prepared folder
```

## 3. Ways to test

### 3.1 Local, mock model (free; nothing leaves the laptop)

`run_user` / `make_context` with `stage_v1:<id>`, local `runs`/`shared`/`memory` folders and the mock model, then call tools
directly (`insight_context`, `insight_load_profile`, `t2_profile_page`, `t1_facets`, `t1_search`, `insight_area_brief`).
Checked on one large stage user (22 Dec 2026, counts only):

| Check | Result |
|---|---|
| `locate` | profile found; SMS 16.6k rows, emails 23.7k, API row 1, attachments 1,456 files; about 10 s |
| build | 12,675 SMS after copies removed (adds up), 23,516 emails (adds up), credit report 24 accounts and 2 enquiries; about 24 s |
| run prep | done, 36,218 items, 3 missing sources, SMS stale |
| area discovery | 29 of 34 areas with signal, 2 with no data; 13,384 unmapped (no labels in this mode) |
| profile | `page_only`, 20 sections, read by section |
| masking | names, phones, emails, PAN and long numbers masked in items and in the page |
| TEST01 through `stage_v1` | read from the prepared folder, still a fixture, 152 items |

### 3.2 Local, real model (owner's yes and cost)

As in 3.1 with `--llm gemini` and `allow_real_users` on for that one local run only
(`python -m smart_human.agent.run --user <id> --source stage_v1:<id> --llm gemini --allow-real-users`). Score with
`python -m smart_human.agent.eval_review`.

### 3.3 The staging platform (each step needs the owner's yes)

1. **Deploy** both agent services with this code (the Cursor handover, `CURSOR_DEPLOY_AND_TEST.md`).
2. **Publish** the user's folder: `stage build --user <id> --publish`, from a machine that can read the stage tables.
   Why: the SMS table is a view over a table in another project (`rupiseva`). No dataset grant for the staging service account
   was found there, so the services may not be able to read it. Publishing once means the services read only GCS. Loading
   from the tables inside a tool call would also take longer than the 10–15 s tool timeouts.
3. **Allow** the user: add the ID to `[agent] allowed_users`, or set `[stage] allow_users = true` for all 100.
4. **Real data switch**: `[agent] allow_real_users = true` in staging. The service refuses real users without it, even with
   the mock model.
5. **Trigger**: `python -m smart_human.agent.trigger --user <id> --send`. It builds the context with the default source
   `stage_v1:{user}` and starts `insight_user_run` on agent-platform.
6. **Turn off** steps 3–4 after the test.

## 4. Files

- `smart_human/agent/sources/stage.py` (new): config, profile index, `locate`, `build_folder`, `publish`, `StageV1`,
  `AllowedUsers`, the command line.
- `smart_human/agent/sources/__init__.py`: the `stage_v1` kind.
- `smart_human/config/__init__.py`, `smart_human/config/staging.toml`: the `[stage]` section; `[agent] source = "stage_v1:{user}"`.
- `smart_human/agent/service/contexts.py`, `smart_human/api/agent.py`, `smart_human/api/agent_worker.py`,
  `smart_human/agent/trigger.py`: allowed users can include stage users (off by default).
- `smart_human/agent/tools/t2_profile/__init__.py`: the profile page is masked.
- `smart_human/agent/tools/insight.py`: `insight_load_profile` gives `page_only`, `page_sections` and `data_sources`.
- `smart_human/agent/steps/s01_run_prep.py`: "profile page only" instead of "no profile" when only the page exists.
- Tests: `tests/agent/test_stage_source.py` (new, made-up rows, fake BigQuery) and `tests/agent/test_run_prep.py`.
