# Cards engine: merge the v3.2d insight flow into the staging insight agent

**Status:** ready for build · 24 Dec 2026
**For:** the Cursor agent that builds it, and the owner who merges
**Repos:** `smart-human` (build here), `agent-platform` (seed and staging only), `instinct-ai` PR #5 branch `insight-v2-engine` (source to port from, read only)
**Rule that overrides everything below:** stay general. No lender names, amounts, user stories or one user's misses in prompts, assets, checks or tests.

---

## 0. Read first

| Read | Why |
|---|---|
| `instinct-ai` PR #5: `build/smart-human/insight_v2/README.md`, `FLOW.md`, `docs/INSIGHT_FLOW.md`, `config_v32_merged.json` | The flow being ported (v3.2d) |
| PR #5 `pipeline.py` functions: `prepare`, `understand`, `breadth_merged`, `sweep`, `explore`, `hunch`, `finding_cards`, `merge_cards`, `account_coverage`, `investigate_cards`, `gap`, `verify_and_repair`, `support`, `score`, `group_stories`, `consolidate`, `prioritize`, `write_and_gate` | The code to port. Ignore `bfs`, `dfs*`, `area_depth`, `generate_v4`, `link` |
| PR #5 `core/md_facts.py`, `metrics.py`, `state.py`, `dossier.py`, `verify.py`, `llm.py` (explicit cache), `web.py` (query guard) | Prepare, checks and caching |
| PR #5 `prompts/common.md`, `understand.md`, `sweep.md`, `explore.md`, `hunch_deep.md`, `investigate_card.md`, `gap.md`, `repair.md`, `support.md`, `group.md`, `consolidate.md`, `repeats.md`, `prioritize.md`, `write_user.md`, `playbooks/*.md`; `pack/lenses.json`, `catalogue.json`, `reference.json`, `reference_web.json`, `gate.json`, `sections.json` | Prompts and packs to port |
| `smart_human/agent/steps/s05_investigator.py`, `assets/investigator_sessions_v1.json`, `assets/limits.toml`, `assets/roles.toml` | The current session investigator this replaces (behind a switch) |
| `smart_human/agent/tools/t6_propose/__init__.py`, `checks.py` | Where findings are stored and checked |
| `smart_human/agent/llm/vertex_gemini.py`, `llm/agent_loop.py` | The model client and tool loop |
| `smart_human/agent/platform_seed.py`, `platform_twin.py`, `worker_tasks.py`, `steps/registry.py` | How the run is started on the platform and run locally |
| `docs/agent-v1/STAGE_INSIGHT_GENERIC_FIXES.md` | The gap list this plan also closes (fixes 1, 3, 4, 11, 12, 14) |

## 1. Goal

Replace the expensive part of the run (the session investigator, step 5) with the v3.2d card flow, and keep what the current system does better:

| Keep from v3.2d | Keep from the current system |
|---|---|
| A code-built dossier with fact ids, derived numbers and reference values | Raw SMS, email and bureau evidence through T1 |
| Breadth in single calls over the whole dossier (understand, sweep, lenses, 10 specialists) | T6 as the only way a finding enters the run, with its checks |
| One short tool loop per card (8 turns max) with the checker inside the loop | The independent auditor (tool loop, counter-evidence) |
| Gap round, strict card merge, account coverage | Platform intents, human review, writer after review, send gate |
| Packaging: support, group, consolidate, repeats, prioritize, send or note | Resume-safe transcripts, budgets, `didnt_finish` (nothing dropped silently) |
| Two explicit Vertex context caches | Stage source `stage_v1`, privacy guard, masking |

**Where the code runs.** The investigator already runs inside the smart-human worker (Cloud Task from `insight_investigate_start`, model calls through `llm/vertex_gemini.py`), not as agent-platform AGENT steps. The cards engine runs in the same place. agent-platform keeps its intents: `insight_user_run` (queues the worker), `insight_audit_finding` (one per finding), `insight_review`, `insight_write_message`, `insight_send`. **No agent-platform code change is needed** for this plan, only re-seeding.

## 2. Why it costs less

| | Session investigator today | Cards engine |
|---|---|---|
| Breadth | 8 group sessions × up to 60 tool calls, unmapped 45, closing 60 | ≈ 25 single calls, no tools, sharing one cached prefix |
| Depth | Up to 24 investigation sessions × 25 calls, run one after another | One card loop per card, ≤ 8 turns (2 when uncertain), 8 in parallel |
| Checks | None in sessions; the auditor finds empty actions later | T6 inside the card loop; a rejected card is fixed in the same loop |
| Audit | One auditor session per finding | Batched support on every finding; auditor only on findings routed to send |
| Worst-case model turns | ≈ 1,200 | ≈ 25 + cards × 8 + ≈ 10 packaging calls (≈ 250 for 30 cards) |
| Measured | $1–3 expected, `max_usd` 8 | $0.57 per profile on 2 profiles (cache prices assumed, not billed) |

Treat the $0.57 as a hypothesis. Phase 4 measures it.

## 3. Target flow

Step numbers are the run registry's (`steps/registry.py`). The existing switch `investigator_mode` (section 5) picks the mode; this plan adds the value `cards`.

```
s01 run_prep            unchanged, then builds the dossier (P1)
s04 checkers            v1 rule checks ported as leads (P1)
s05 investigator=cards
    5a understand       1 call, no tools
    5b breadth          sweep batches ∥ 7 lenses (or merged breadth), single calls
    5c specialists      10 calls (hunch_deep), single calls
    5d cards            code: every finding a card, strict merge, account coverage, checker leads
    5e card loops       ≤8 turns each, parallel, tools + T6 checks inside
    5f gap              1 call; its cards go through 5e
s06 coverage            code: every area with signal has a finding or a dismissed coverage row
s07 dedupe/package      support (batched), group, consolidate, repeats
s08 tier0               exact T6 checks again on every open finding (backstop)
s12 ordering            prioritize: route send | note, order; nothing dropped
platform                insight_audit_finding for route=send only; insight_review; writer per approved finding
```

## 4. Build in five PRs

Each PR is small enough to review, passes the existing tests plus its own, and changes no behaviour of the `sessions` mode. Open each PR, give the owner the link, and stop. Do not merge.

### PR 1. Dossier and shared checks (code only, no model)

1. **Profile format: headings confirmed, tables still to confirm.** The stage profile page (`n9/profile_v1.1.md`, from `md/profiles/<n>_<user>_profile.md`) has the same numbered sections as PR #5's section map `pack/sections.json`: Headline, 1 Sources … 4 Ledger and unexplained rows, 4b Statement lines, 5 Loans and cards, 5b Lender letters, bounces and notices, 6–7b, 8 Obligations, 9 Income, 9b Obligations vs income, 10–14, 15 Audit, Verified vs unverified, Known gaps. The aliases in `md_facts.py` (`ledger_and_unexplained`, `open_questions`, `protection_savings_investments`) match these headings. Two things are left to check when the parser runs on TEST01 and one stage user, reported as counts only in the PR: (a) the table header rows parse (facts per section, none zero for a section that has rows); (b) the page's own bracketed fact ids (`value [fact]`) are kept in each fact's `ref`, so a finding can cite either the line id `f####` or the page's fact id. The page calls itself "Reference profile v1.0" while the file is `profile_v1.1.md`; note it, do not branch on it. If (a) fails for a section, fix the parser, not the profile.
2. **Port prepare** into a new package `smart_human/agent/dossier/`: `md_facts.py`, `metrics.py`, `state.py`, `dossier.py`, plus `reference.json` and `reference_web.json` under `assets/`. Do not add instinct-ai as a dependency; copy only the functions used, with tests. PR #5 leans on instinct-ai v1 code (`build/smart-human/insight/lib/`):

   | PR #5 file | Needs from v1 | State in instinct-ai |
   |---|---|---|
   | `core/md_facts.py` | `insight.lib.normalize` | **not committed**: get it from the PR #5 author, or rewrite the few cell-splitting helpers from their tests |
   | `core/v1_context.py` (v1 checks as leads) | `signals.evaluate`, `md_profile.load_markdown_profile`, `ideas.topics_held` | `signals*.py` and `md_profile.py` committed; `ideas.py` **not committed** |
   | `core/web.py` | `tools.query_allowed`, `web` id patterns, `compare`, `pagecheck` | committed. Port only the query guard (`query_allowed` and the identifier patterns); smart-human's `t4_lookup` already does the lookup |
3. **Run artifact.** `s01_run_prep` writes `dossier/facts.json`, `dossier/derived.json`, `dossier/state.json`, `dossier/dossier.md` into the run, when `investigator_mode = cards`. Deterministic: the same input gives byte-identical files.
4. **Evidence ids.** T6 check 2 (ids exist) and the claim checks accept dossier ids (`f####`, `d###`, `r_*`, `w###`) in addition to today's `sms:`, `email:`, `bureau:`, `fact:` and `profile:` ids. A `d###` id must carry its formula and input ids. An `r_*` value is illustrative and must be marked so in the finding.
5. **Port the general checks** from PR #5 `core/verify.py` into `t6_propose/checks.py` as new numbered checks: a saving that is only a balance or a total; a rate applied to a value its own label calls a running total, re-issue or "not new cash"; a value superseded by a newer value of the same field; a money formula that does not compute from its cited ids. Keep the existing checks 1–11 as they are. The new checks read labels and ids only: no lender names, no amounts.
6. **Port v1 rule checks** (`signals.py`, `signals_generic.py`, `signals_money.py`, about 60 checks) into `steps/s04_checkers.py` (`CHECKERS` today is empty), reading the dossier facts. Each hit becomes a lead (a candidate with ids), not a finding. If `ideas.topics_held` cannot be recovered, leave that filter out and say so in the PR.
7. **Fix the stale description** of `insight_dedupe_tier0` (`tools/insight.py`, it still says it re-runs T6) to say what the code does.

**Tests:** dossier on the fixture users (TEST01–05) matches a checked-in snapshot of counts; each new check has a pass and a fail case built from invented data; check 2 accepts every id family and rejects an unknown id.

### PR 2. Model client: single calls and explicit caches

1. In `llm/vertex_gemini.py`, add a single-call JSON method (no tools; system + user; returns the parsed object or one retry with the parse error), and explicit context caches: `create_cache(key, system, text, ttl)`, a `cache=` argument on generate and the single call, and `delete_caches()`. Port from PR #5 `core/llm.py`. If cache creation fails, the run goes on uncached and logs it.
2. Two cache keys: `profile` (system rules + `common.md` + dossier) for 5a–5c and 5f; `cards` (card prompt + `common.md` + brief, state, derived numbers, notes) for 5e. The variable part of every request goes **after** the cached block.
3. Delete caches in a `finally` in the step, also on failure and on a Cloud Tasks retry that ends the run.
4. Cost: read `cachedContentTokenCount` (already done) and add the assumed storage fee from `limits.toml` as a separate, labelled figure. Prices stay in one place.
5. `llm/mock.py` supports the single call and the cache calls, so every later test runs offline.

**Tests:** mock run creates, uses and deletes both caches; a forced cache failure still finishes the run; cost totals add up.

### PR 3. The cards engine (step 5, `investigator_mode = cards`)

New file `steps/s05_cards.py`; `s05_investigator.py` dispatches to it when `investigator_mode` is `cards`, next to the existing `single` branch (`s05_investigator.py` near line 391). New asset `assets/investigator_cards_v1.json` holds every limit and task text (section 5). Prompts go in `prompts/cards/` with front matter `status: proposed` until the gold-set check (section 7).

1. **5a understand.** One call. Output: summary, tensions, interactions, stands_out, data_blocks. Stored as `cards/brief.json`.
2. **5b breadth.** Sweep: the catalogue rows in batches of 10, each row answered `applies | does_not_apply | not_enough_data` with ids. Lenses: one call per lens (`pack/lenses.json`, 7–8 lenses). Run in parallel (`parallel` from the asset). A config flag picks merged breadth (one call per area over its catalogue rows and lens) for a later cost test; default is the v3.2d split.
3. **5c specialists.** Ten calls (`hunch_deep`), one per area group. Input: dossier (cached), brief, findings so far (titles and ids only), that area's hunches from `assets/hunches_v1.json` (id + question + confirms/kills), checker leads, the area's money levers. Output: a `screen` verdict for every hunch and `cards`. **Merge near-duplicate hunches before serving them** (for example the three idle-cash variants and the two same-lender rate-gap variants), in the asset, not in code.
4. **5d cards (code).** Every breadth finding and specialist card becomes a card. Strict merge (`merge_cards`, evidence overlap and near-identical title; a merged-away card stays linked, every merge logged). Account coverage: a card for any account no card names. Checker leads no card covers become cards. Cap from the asset; cards over the cap are held with `not_investigated: over card cap` and listed in `didnt_finish`.
5. **5e card loops.** One loop per card, up to `card_max_turns` (8), stop after `card_uncertain_turns` (2) of no progress, run `parallel` at once. Each loop has its own transcript `cards/loops/<card_id>.json` so a retry resumes it.
   - Tools: dossier tools (facts, timeline, ledger, calc, reference) mapped onto our T1/T2/T3/T4 tools, raw T1 search and get, `t4_lookup` for public prices with PR #5's query guard (no names, account numbers or amounts of 4+ digits), `get_finding`, and `t6_propose_finding`.
   - The cited accounts' rows are preloaded in the first message.
   - **T6 runs with full checks on every card commit** (add `cards` to the phases that check; propose-phase drafts from 5b/5c may stay unchecked). A rejected card gets the problem list back in the same loop.
   - The task: test the kill condition first; answer the card's own money and protection questions with tools; look for the hidden fact the person probably does not know; price the move with a formula over ids, or give `unpriced_reason`; numbered steps unless `kind = question`; one check-first question when a claim is likely, the person is unknown, or the move depends on something only the user knows.
   - Ends with `yes | no | uncertain`. `no` writes a dismissed coverage row with the reason, never a finding.
6. **5f gap.** One call over the dossier and all finding titles, walking the 13 angles in PR #5 `prompts/gap.md`. An angle the data cannot support is answered "data can't support" (for example the cash-flow angles when there is no ledger). New cards go through 5e. One gap round only.
7. **Budgets.** Turn and time limits per step, from the asset. Cost is measured and reported, not used as a target yet; the existing `limits.toml` `max_usd` stays as the runaway stop.

**Tests (mock):** full cards run on TEST01 end to end; a card with an empty action is rejected inside the loop and fixed; a retry after a kill mid-run resumes without repeating finished loops; `sessions` mode output is unchanged.

### PR 4. Packaging and wiring (steps 6, 7, 8, 12)

1. **Step 6 coverage:** every area with signal has a finding or a dismissed coverage row; one fill pass (a card loop) for any that has neither.
2. **Step 7 package:** finding support (batched, 6 findings per call) as a new role `finding_support` with PR #5 `support.md`: it sees only a finding's cited facts and answers yes / partly / no. Keep the existing `verify_support` role as it is: it is a different check (a quoted public source against a claim, T6 check 5). Then group, consolidate (code guard: a member whose move the merged text does not carry stays apart), repeats (true repeats only; in doubt keep apart).
3. **Step 8 tier0:** the exact T6 checks again on every open finding. A finding that fails is held with the reason, not deleted.
4. **Step 12 ordering:** prioritize sets `route = send | note` and the order. Nothing is dropped. Fill `insight_safety_order` from this.
5. **Audit selection:** the per-finding `insight_audit_finding` runs for `route = send` findings. Findings routed to `note` keep their support verdict and stay visible in review.
6. **Review bundle** lists every finding once: ready, held with a reason, removed with a reason, or did not finish.
7. Point `steps/registry.py` steps 6, 7, 8 and 12 at the new handlers when `investigator_mode = cards`; leave the stubs for `sessions`.

**Tests:** a run's findings all end in one of the four review states; group/consolidate keep two different moves on the same account apart; the audit is queued only for `send`.

### PR 5. Seed, twin, side-by-side, staging

1. Tool descriptions for any new tool go in the shared descriptions asset (`tools/descriptions.py` and its asset), read by both `platform_seed.py` and the local registry.
2. `platform_twin.py` runs `investigator_mode = cards` end to end, synchronous, and writes a summary: calls, cached share, cost, cards, findings by state, send count.
3. **Side by side:** TEST01–05 plus 5 stage users, both modes, same users. Report counts only, in the format of section 6.
4. After the owner merges PRs 1–4 and agrees, deploy smart-human to staging with `investigator_mode = cards`, re-seed agent-platform, check the seeded tools, agents and intents in the staging UI in the browser, run `insight_user_run` for the same users, and confirm the staging counts match the twin's within reviewer noise.
5. If staging shows a bug: do not hot-fix on staging. Fix it in a new PR, wait for the merge, redeploy, rerun.

## 5. Configuration

`assets/investigator_cards_v1.json` (new; every number is a starting value to tune from runs):

```json
{
  "version": "cards_v1",
  "breadth": "split",
  "parallel": 8,
  "sweep_batch_size": 10,
  "max_cards": 40,
  "card_max_turns": 8,
  "card_uncertain_turns": 2,
  "card_tool_calls": 12,
  "gap_rounds": 1,
  "repair_rounds": 1,
  "support_batch_size": 6,
  "max_seconds_per_run": 1500,
  "cache_ttl_seconds": 3600,
  "require_price_or_reason": true,
  "audit_routes": ["send"]
}
```

`investigator_mode` already exists: `run.py --investigator-mode` puts it in `cfg.extra`, and `s05_investigator.py` reads it (value `single`) along with the sessions asset's `mode`. Add the value `cards`, and let the worker read it from `config/staging.toml` (`[agent] investigator_mode`, default: today's sessions mode) so staging can switch without a CLI flag. Set it to `"cards"` only at PR 5 step 4. The sessions mode must keep working as a fallback.

Model: `gemini-3.1-flash-lite`, medium thinking, at every step (the PR's tested setup). Temperatures per step from PR #5 `config_v32_merged.json`.

## 6. How to judge it

Do **not** tune against any one user's reference or the Opus baseline. Those are spot checks, not targets.

Report per mode, per user, counts only:

| Metric | Target direction |
|---|---|
| Cost (USD), model turns, cached share of input | down |
| Findings by state (ready, held, removed, did not finish) | all accounted for |
| Empty-action rate on non-question findings | 0 |
| T6 tier0 fail rate | down |
| Auditor verdicts on send findings: pass / fix / remove | more pass |
| Areas with signal covered (finding or dismissed row) | all |
| Duplicates per user after packaging | down |
| Send count per user | stable, not inflated |

Pass bar for switching staging to `cards`: empty-action rate 0, coverage at least equal, auditor remove rate not higher than `sessions`. Cost is reported alongside but is not part of the bar for now.

## 7. Prompts

- `common.md` becomes the shared rules block of every cards prompt (ids, money as a formula over ids, a saving is a difference, latest dated figure, only the person's own accounts). T6 enforces the same rules, so the prompt and the code agree. Where the wording differs from our investigator prompt, keep the stricter one.
- Remove "Code does not check the proposal" from anything the cards engine uses.
- The 10 area playbooks are ported as they are: they are methods.
- Catalogue rows and hunches are questions the evidence must settle, never answers. No prompt says a pattern applies.
- Examples in prompts are invented. Never use a real user's story, lender, amount or subject.
- Every cards prompt starts at `status: proposed`. Send stays blocked while any prompt is `proposed`. Moving a prompt to `ready` needs a gold-set review signed off by the owner.

## 8. Do not do

- Do not port `link`, `bfs*`, `dfs*`, `area_depth`, v4/v4.1 configs, `compare_opus`/`judge` into the product path.
- Do not commit anything from PR #5 `variations/` (it references real users' results). Note for the PR #5 owner: `variations/README.md` puts a real user id next to a rupee figure; strip it before that PR merges.
- Do not add lender names, amounts, or the miss list of any staged user to prompts, assets or checks.
- Do not invent a default action to make a card pass.
- Do not price from heuristic labels or unverified units; do not price cash flow without a ledger.
- Do not touch prod. Do not merge your own PR.
- Ask the owner before: `allow_real_users`, `allowed_users`, `--publish`, switching staging to `cards`.

## 9. Privacy

Real users' data stays on staging and in local run folders. PR descriptions, commits, docs and chat carry counts and user ids only: no amounts, account numbers, names or message text. Public-price queries carry no personal data (the PR #5 guard enforces it; keep its test).

## 10. Decisions (owner, 24 Dec 2026)

| # | Decision | What to build |
|---|---|---|
| 1 | Check-first question **only when needed** | Required when a claim is `likely`, the person is `unknown`, or the move depends on something only the user knows. Not on every finding. Enforce in the card task (PR 3 step 5) and as a T6 check |
| 2 | Support: **both roles, different jobs** | New `finding_support` role with PR #5 `support.md` for findings vs their cited facts (PR 4 step 2). Existing `verify_support` unchanged for public-source quotes (T6 check 5) |
| 3 | Breadth: **v3.2d split** | Sweep batches in parallel with one call per lens. The merged-breadth flag exists but stays off |
| 4 | Message format: **unchanged for now** | Keep the current writer and channel. Card loops store every field the longer format needs (what is true, money basis, numbered steps, check-first question), so a later writer change needs no new investigation. No writer change in these PRs |
| 5 | Cost: **deferred** | No cost cap or cost target in this build. Report cost per run; `limits.toml` `max_usd` stays as the runaway stop |
