# SMS template library: build specification

**Version:** 1.0 · 1 December 2026
**Owner:** Anvesh (GoodScore) · **Prepared with:** Claude
**Reader:** an LLM agent with access to the `instinct-ai` folder. Read this whole file before starting.
**Companion document (given separately):** *SMS Template Parameters*, the field nomenclature. Where this spec and that document differ, this spec wins only on the additions in section 4.

---

## 1. What you are building, and why

GoodScore's money agent reads each user's SMS to build a dated, auditable profile of their financial life: accounts, loans, dues, bounces, income and spending. It reads a message with a **template**. A template is a regex for one sender's wording, plus fixed labels, and it turns a message into structured **facts** in the shape set by the nomenclature document.

Your job is to build templates from a sample of about 10,000 users' SMS, so that most money-related messages of any new user can be read by code, without an LLM.

**What a good result is:**
- **Accurate.** Every value a template extracts appears in the message, in the right role.
- **High coverage.** 95% or more of money messages on users the templates were *not* built from are read.
- **Safe.** The library contains no personal text.
- **Reviewable.** Every template states what it is, how it was checked, and its status.

You do not decide what is user-facing. Every template you create is a `candidate` until a person reviews it.

---

## 2. Rules (apply to every step)

1. **No personal text in the library.** Template text, regexes and labels contain no person's name, account number, phone number, UPI ID, amount, date or reference from a real message. Variable parts are capture groups or placeholders. Only institution names and fixed wording may be literal.
2. **Evaluation users are never used to build.** Remove them before anything else (section 5, step 1). Their messages must not influence any template.
3. **Code validates everything you write.** A template is accepted only if it passes all checks in section 7. Never mark a check as passed without running it.
4. **Never guess a value.** If the wording does not state something, do not encode it. Use `unknown` for an unclear category and `null` for an absent single value, as the nomenclature says.
5. **A fact needs an anchor.** A message creates a fact only if it names something specific to the user:
   - an account or loan number (or its last 4 digits);
   - a past event with an amount (debited, credited, disbursed, bounced);
   - or a due amount with a date.

   Offers, ads and application steps never become account or loan facts.
6. **General, not per-user.** A template describes a sender's wording for everyone. If a regex only works for one person (for example, it contains their name), it is wrong.
7. **Every dropped message is counted with a reason.** Counts must add up at every step.
8. **Do not print raw messages in logs or reports.** Use masked text (section 5, step 3) wherever a message must be shown.
9. **Work in files, not in your head.** Write scripts for every bulk step, save every intermediate output, and keep them re-runnable.

---

## 3. Inputs and where things are

All paths are relative to `chat-service/instinct-ai/build/` unless stated otherwise.

| What | Where | Notes |
| --- | --- | --- |
| The 10,000-user SMS sample | `<SMS_10K_PATH>`, given to you separately | Inspect its format first. You need at least: user ID, sender ID, event timestamp, body. Read timestamp and capture source if present |
| Existing team templates (loaded, tagged) | `data/smart-human/templates/library/templates_team_v1.jsonl` | 9,034 parser-ready templates (bounce, spend, money-saving), all `candidate`. Read `tagging_report.json` beside it |
| Source workbook of team templates | `data/smart-human/templates/sources/sms-templates_consolidated_v1.xlsx` | Includes 37,093 payments templates that are **not parser-ready** (no named fields). A revised version may arrive; use the latest in that folder |
| Loader and tagger for team templates | `smart-human/scripts/templates_load_v1.py` | Shows the current tagging logic. Reuse what helps |
| Importer and user folders | `smart-human/scripts/inputs_sheet_bq.py`, `data/smart-human/users/<user_id>/` | Per-user `sms.jsonl`, used for the evaluation users only |
| Design decisions | `smart-human/AGENT_NODES.md`; the project's decision logs | Background only |
| Nomenclature | *SMS Template Parameters* (given separately) | The fact shape and all value lists |

**Where you write:**
- New scripts: `smart-human/scripts/templates_build/`. Scripts are in git, so they must contain no user data.
- All data outputs: `data/smart-human/templates/build_<YYYY-MM-DD>/`. This folder is git-ignored, and every file in section 8 goes here.

---

## 4. Additions to the nomenclature (agreed 1 December 2026)

Apply these on top of the nomenclature document.

1. **New label `alert_type`** on `event_type=alert`. Values:

   | Value | Use for |
   | --- | --- |
   | `overdue` | A payment is overdue (with `days_past_due` when stated) |
   | `bounce` | A debit or EMI was returned or bounced, stated as an alert |
   | `collections` | Collections calls, visits, recovery-agent notices |
   | `legal_notice` | Legal action, arbitration, court, police or a notice under a law |
   | `fraud_warning` | The institution warns of suspicious activity or fraud |
   | `margin_call` | Pledged collateral (such as gold) must be topped up |
   | `kyc` | KYC pending, expiring or required |
   | `low_balance` | Balance below a threshold or minimum |
   | `limit_breach` | Card or account limit exceeded or nearly exceeded |
   | `other` | An alert that fits none of the above |
   | `unknown` | The kind of alert is unclear |

2. **Three more `bill_category` values:** `traffic_challan`, `insurance_premium`, `education_fee`.
3. **Suspected scams create no facts.** Messages that claim money was credited or won but come from a non-bank sender, carry a short link and ask the user to log in, withdraw or claim ("₹5,000 credited, log in and withdraw in 30 mins") get:
   - `message_class=marketing`;
   - the flag `suspected_scam=true`;
   - an empty `facts` list.

   They are kept so a scam checker can count them.
4. **Society and informal lender positions.** A periodic "position" or dues statement from a cooperative society or informal lender (several loan heads, each with dues) becomes one `balance` fact per loan head:
   - `account_type=loan`;
   - `product_name` = the loan head exactly as written (for example `GL`, `SL`, `CCLN`);
   - `amt_outstanding` = that head's dues.

   Deposit heads (share, thrift, member benefit fund) become `balance` facts with `account_type=other` and `amt_asset_value`. Never expand an abbreviation the message does not expand.

---

## 5. Process

Do the steps in order. Each step ends with a check. If a check fails, stop and report; do not continue.

### Step 1. Remove evaluation users

Remove every message from these users before anything else:
- **Development and pilot users** (folders already exist under `data/smart-human/users/`): `0ewYAcXtze77gAWMQIkX`, `13WFOfO8gtiK75g6d2x2`, `1Ztqgw3Fh1YX1T7GAQZT`, `0QgCxKEBzkJURpCiZx1m`, `0jGgEo4Q2lX0SPY8CvYA`, `1LkCtaWpdRqYbRAu7cM6`, `1NCvsQCgCdTqgH37RjIg`, `CbI1VACyRLUr68DOtp3l`, `P8aD1gYXSw3m3sNnMGFk`, `YG4u6tyYFAJFKSuW7dUM`.
- **Hold-out and sealed users:** the list Anvesh gives you separately. If you don't have it, stop and ask.

**Check:** the count of users and messages removed, and confirmation that none of these IDs remain.

### Step 2. Split build users from hold-out users

Randomly assign 10% of the remaining users to a **hold-out set** (fixed seed, recorded). Hold-out users are used only in step 9. Never look at their messages while writing templates.

**Check:** the two user lists are written, with no overlap.

### Step 3. Clean, mask and classify messages (build users only)

1. **Remove copies.** A copy is the same sender entity and the same body within 5 minutes, from any capture source. The sender entity is the sender ID with the operator prefix and TRAI suffix removed (`VA-BAJAJF-S` → `BAJAJF`). Keep the earliest. The same text more than 5 minutes later is a separate event: keep it.
2. **Keep every message that could matter:**
   - transactions, balances, dues and bills;
   - bounces and failures, mandates;
   - loan facts, applications, offers;
   - notices and alerts, policies, investments;
   - government and employer messages about money.

   Drop only one-time passwords that carry no money content, and messages with no money or account content at all. Count each drop by reason. Keep marketing, because templates must recognise it as marketing.
3. **Mask the variable parts** to get each message's *shape*. Replace, in this order:
   - links → `<url>`;
   - UPI IDs → `<vpa>`;
   - masked or full account numbers → `<acct>`;
   - amounts → `<amt>`;
   - dates → `<date>`;
   - times → `<time>`;
   - reference numbers → `<ref>`;
   - names after "to/from/by/dear/hi" → `<name>`;
   - any other run of 3+ digits → `<num>`.

   Use the **full text**, never a prefix. Normalise whitespace; keep the original case in a separate field.
4. **Tag the language:** `en`, `hi`, `te`, `ta`, `kn`, `ml`, `mr`, `bn`, `gu`, `pa`, `or`, `mixed`.

**Check:** raw messages − copies − drops = kept messages, per user and in total.

### Step 4. Read with existing templates first

Run every existing template from `templates_team_v1.jsonl` (and revised team templates, if present) on the kept messages. Use:
- the sender index (only templates of the message's sender);
- a per-match timeout of 2 ms with the Python `regex` module;
- case-insensitive matching, trying both the original and the whitespace-normalised text.

Record, for each message, the template that matched (or none). For each existing template, record:
- how many messages it matched;
- whether its extracted values appear in the text;
- whether it timed out.

**Check:** the share of money messages matched by existing templates, by sender type and language. These are the baseline numbers for the final report.

### Step 5. Group unmatched messages

Group the money messages no existing template reads by **sender entity + shape**. One group will become one template.

Rank groups by number of messages, then number of users. Write the ranked list with, per group:
- sender;
- shape;
- message and user counts;
- language;
- up to 10 masked examples, chosen to cover the wording variants.

Work down the ranked list until the covered groups reach **95% of unmatched money messages**. Leave the long tail; it is handled per user later.

**Check:** the cumulative coverage curve (groups used vs share of messages covered).

### Step 6. Draft one template per group

For each group, read its examples and write one template entry in the shape of section 6:
- **The regex** with named capture groups per section 6.3, matching every example. The variable parts are groups; the fixed wording is literal.
- **The facts list.** One fact spec per event the message states (nomenclature section 12: a debit with a balance gives a `transaction` fact and a `balance` fact).
- **The labels** from the value lists in section 6.2. Fix a label only when the wording makes it constant. Otherwise capture it, or use `unknown`.
- **The message class and anchor** (section 6.1).
- **Template text** with placeholders only.

Read the wording exactly:
- "upto" or "up to" is `amount_basis=maximum`;
- a reminder is not a payment;
- "will be debited" is `status=scheduled`;
- "returned" or "dishonoured" is `status=failed`;
- `failure_reason` is filled only when the wording states the reason;
- the available balance is never the transaction amount;
- a refund is its own amount role.

Handle each language the same way. Write the regex against the original script (Telugu, Devanagari and so on), not a transliteration.

### Step 7. Validate every template (code, not judgement)

Run all checks in section 7. A template that fails any **hard** check is either fixed and re-validated (at most 2 attempts) or recorded as `rejected` with the reason. Do not loosen a check to make a template pass.

### Step 8. Fix the existing team templates

Bring the existing 9,034 team templates to the same standard:
- **Rename capture groups** to section 6.3 names. For example, `f0_amount_0` becomes the right `amt_<role>`, and `event_date` becomes `event_time`.
- **Capture what the wording states but the regex skips.** The tagging report found:
  - balances in the wording of 1,942 templates, not captured;
  - anchors in 1,936, not captured;
  - dates in 825, not captured.
- **Generalise the about 427 templates that contain a person's name literally** (flag `personal_name_literal_in_regex`; a few are false hits, such as brand names).
- **Re-label** to the section 6.2 value lists, including `alert_type`.

Re-run step 7 on each changed template. Keep the old version with `status=retired` and link the new one to it.

### Step 9. Measure on hold-out users

Run the full library (fixed team templates + new templates) on the **hold-out users only**. Report:
- the share of money messages read, overall and by sender type, language and month;
- **accuracy** on a random sample of 200 matched messages: for each, whether every extracted value is in the text and in the right role, checked by code where possible and by you for roles. Report the error count by error type;
- the top 30 unmatched senders and shapes;
- the build users' coverage next to the hold-out coverage, to show over-fitting if any.

**Targets:** coverage ≥ 95% of money messages and ≥ 98% of extracted values correct. If either is missed, report it plainly. Do not tune on hold-out users.

### Step 10. Prepare the review sample

Write the review sheet (section 8). Pick a sample of 300 templates, stratified so every message class, every sender type and every language with 20 or more templates is represented:
- all `ambiguous` templates;
- all templates with `suspected_scam=true`;
- all templates for `alert_type` in `legal_notice`, `collections` and `fraud_warning`.

People approve, edit or reject them. You do not.

---

## 6. Output: one template entry

Write one JSON object per line in `templates_learned_v1.jsonl` (new templates) and `templates_team_v2.jsonl` (fixed team templates).

### 6.1 Template fields

| Field | Type and possible values |
| --- | --- |
| `template_id` | Text, unique. Team templates keep their source ID; new ones are `T-<SENDER>-<nnnn>` |
| `sender` | Sender entity code, upper case, without operator prefix or TRAI suffix. Phone-number senders: the number as text |
| `institution` | Name of the bank, lender, insurer, biller or provider, or `null` |
| `sender_type` | `bank`, `card_issuer`, `lender_nbfc`, `loan_app`, `cooperative_society`, `insurer`, `telecom`, `utility_biller`, `merchant`, `payment_app`, `wallet`, `broker_investment`, `government`, `employer`, `credit_bureau`, `other`, `unknown` |
| `template_text` | The wording with placeholders only: `<amt>`, `<acct>`, `<date>`, `<time>`, `<ref>`, `<name>`, `<vpa>`, `<url>`, `<num>`, `<id>` |
| `regex` | Python `regex`-module syntax, `(?P<name>…)` groups, used case-insensitive with DOTALL |
| `facts` | List of fact specs, one per stated event (section 6.2). Empty for `marketing` |
| `message_class` | `fact`, `application_step`, `offer`, `marketing`, `ambiguous` |
| `suspected_scam` | `true` / `false` (section 4, item 3) |
| `anchor` | `{fields: [group names], strength: strong / medium / weak / none}`. Strong is amount + account or reference; medium is amount + date; weak is amount only |
| `language` | `en`, `hi`, `te`, `ta`, `kn`, `ml`, `mr`, `bn`, `gu`, `pa`, `or`, `mixed` |
| `volume` | `{messages, users, share_of_money_messages}` on build users |
| `examples_masked` | Up to 3 masked examples (step 3 masking). **Only in the review sheet, never in the library file** |
| `validation` | One entry per check in section 7: `pass` / `fail` / `n/a`, with counts where relevant |
| `lifecycle` | `{source: team / learned, workstream, version, status: candidate / active / rejected / retired, replaces, reviewed_by, reviewed_at, review_decision: approve / approve_with_edit / reject, review_reason}` |
| `review` | A list of open issues for the reviewer, as short codes (for example `class_ambiguous`, `balance_not_captured`) |

How `message_class` lines up with `event_type`:
- `offer` → `offer`;
- `application_update` → `application_step`;
- every other event type → `fact`;
- `marketing` produces no facts;
- `ambiguous` means you could not decide, so it waits for review.

### 6.2 Labels in each fact spec

Each fact spec sets the labels that are constant for this wording, and says which capture groups fill which fields. All value lists come from the nomenclature document, plus section 4.

**Shared, every fact:**

| Label | Possible values |
| --- | --- |
| `event_type` | `transaction`, `bill`, `balance`, `account_update`, `mandate_update`, `application_update`, `offer`, `alert`, `document_update`, `credit_update`, `case_update`, `unknown` |
| `account_type` | `bank_account`, `credit_card`, `loan`, `wallet`, `investment`, `insurance`, `utility`, `subscription`, `credit_profile`, `other`, `unknown` |
| `account_subtype` | `savings`, `current`, `overdraft`, `fixed_deposit`, `recurring_deposit`, `other`, `unknown` |
| `institution_name` | Fixed for the sender, or captured |
| `frequency` | `daily`, `weekly`, `fortnightly`, `monthly`, `quarterly`, `half_yearly`, `yearly`, `one_time`, `other`, `unknown` |
| `source_type` | `sms` |

**Direction and status, by event type:**

| `event_type` | `direction` | `status` |
| --- | --- | --- |
| `transaction` | `debit`, `credit`, `unknown` | `scheduled`, `conditional`, `pending`, `completed`, `failed`, `reversed`, `cancelled`, `unknown` |
| `bill` | `none` | `due`, `partial`, `paid`, `cancelled`, `unknown` |
| `balance` | `none` | `null` |
| `account_update` | `none` | `active`, `blocked`, `frozen`, `closed`, `settled`, `written_off`, `suspended`, `disconnected`, `restored`, `matured`, `lapsed`, `changed`, `unknown` |
| `mandate_update` | `none` | `requested`, `active`, `paused`, `revoked`, `expired`, `failed`, `unknown` |
| `application_update` | `none` | `started`, `submitted`, `approved`, `rejected`, `withdrawn`, `disbursal_reported`, `unknown` |
| `offer` | `none` | `available`, `expired`, `unknown` |
| `alert` | `none` | `open`, `resolved`, `unknown` |
| `document_update` | `none` | `requested`, `pending`, `available`, `sent`, `received`, `unavailable`, `rejected`, `unknown` |
| `credit_update` | `none` | `available`, `updated`, `unknown` |
| `case_update` | `none` | `submitted`, `pending`, `in_review`, `approved`, `rejected`, `resolved`, `closed`, `unknown` |
| `unknown` | `unknown` | `unknown` |

**Labels for one event type only:**

| Label | Event type | Possible values |
| --- | --- | --- |
| `payment_mode` | transaction | `upi`, `imps`, `neft`, `rtgs`, `nach`, `ecs`, `card`, `cash`, `cheque`, `wallet`, `unknown` |
| `transaction_purpose` | transaction | `salary`, `merchant_payment`, `transfer`, `bill_payment`, `loan_disbursal`, `loan_repayment`, `investment_purchase`, `investment_redemption`, `interest`, `dividend`, `tax_refund`, `refund`, `cashback`, `fee`, `tax`, `cash_withdrawal`, `cash_deposit`, `reimbursement`, `other`, `unknown` |
| `bill_category` | bill | `electricity`, `water`, `gas`, `mobile`, `broadband`, `dth`, `fastag`, `rent`, `tax`, `traffic_challan`, `insurance_premium`, `education_fee`, `other`, `unknown` |
| `alert_type` | alert | `overdue`, `bounce`, `collections`, `legal_notice`, `fraud_warning`, `margin_call`, `kyc`, `low_balance`, `limit_breach`, `other`, `unknown` |
| `document_type` | document_update | `noc`, `no_dues_certificate`, `closure_letter`, `settlement_letter`, `payment_receipt`, `account_statement`, `credit_report`, `insurance_policy`, `loan_agreement`, `sanction_letter`, `key_fact_statement`, `payslip`, `tax_form`, `invoice`, `investment_statement`, `other`, `unknown` |
| `case_type` | case_update | `complaint`, `dispute`, `insurance_claim`, `chargeback`, `service_request`, `other`, `unknown` |
| `credit_bureau` | credit_update | `cibil`, `experian`, `equifax`, `crif`, `other`, `unknown` |
| `discount_applies_to` | offer | `principal`, `interest`, `fee`, `penalty`, `total_due`, `outstanding`, `settlement_payable`, `unknown` |

`dedupe_key` is **not** a template field. It is assigned when a message is read, using the nomenclature's rules.

### 6.3 Capture-group names

Each regex group is named after the nomenclature field it fills, so code can build the facts JSON directly from a match.

| Group name | Fills | Allowed suffixes |
| --- | --- | --- |
| `amt_<role>` | An `amounts[]` item with that `amount_role` | `transaction`, `refund`, `cashback`, `adjustment`, `total_due`, `minimum_due`, `current_charges`, `overdue`, `outstanding`, `available_balance`, `ledger_balance`, `credit_limit`, `available_credit`, `asset_value`, `opening_balance`, `closing_balance`, `cash_limit`, `principal`, `interest`, `fee`, `tax`, `penalty`, `discount`, `premium`, `cover_amount`, `contribution`, `maturity_value`, `unit_price`, `gross_income`, `net_income`, `offer_limit`, `requested_amount`, `approved_amount`, `disbursed_amount`, `net_amount`, `min_spend`, `reward_cap`, `settlement_payable`, `unknown` |
| `ref_<type>` | A `references[]` item | `upi_ref`, `utr`, `rrn`, `bill_id`, `receipt_id`, `mandate_id`, `application_id`, `refund_id`, `transaction_id`, `payment_id`, `statement_id`, `invoice_id`, `order_id`, `policy_id`, `folio_id`, `claim_id`, `case_id`, `isin`, `unknown` |
| `date_<role>` | A `dates[]` item | `period_start`, `period_end`, `statement_date`, `maturity_date`, `expiry_date`, `renewal_date`, `valuation_date`, `other`, `unknown` |
| `rate_<role>`, `tenure_<role>`, `qty_<role>`, `link_<type>` | `rates[]`, `tenures[]`, `quantities[]`, `links[]` | The roles in the nomenclature document |
| Plain names | That single field | `account_number`, `event_time`, `due_date`, `party_name`, `failure_reason`, `days_past_due`, `funding_ref`, `product_name`, `credit_score`, `discount_percentage`, `relief_duration_months`, `financial_year`, `assessment_year` |
| Repeats | A second value of the same kind | Add `_2`, `_3` (for example `amt_overdue_2`) |

When one message has several facts, prefix each group with the fact's index (`f1__amt_available_balance`), and list in each fact spec which groups it uses.

### 6.4 Example entry

```json
{
  "template_id": "T-BOIIND-0001",
  "sender": "BOIIND",
  "institution": "Bank of India",
  "sender_type": "bank",
  "template_text": "boi - rs <amt> credited in your ac <acct> on <date> by neftinward <ref>/<narration> .avl bal <amt>",
  "regex": "^\\s*BOI\\s*-\\s*Rs\\.?\\s*(?P<amt_transaction>[0-9][0-9,]*(?:\\.[0-9]+)?)\\s*Credited in your Ac\\s*(?P<account_number>XX[0-9]{4})\\s*on\\s*(?P<event_time>[0-9]{2}-[0-9]{2}-[0-9]{4})\\s*By NEFTINWARD\\s*(?P<ref_utr>[A-Z0-9]+)/(?P<party_name>[^.]*?)\\s*\\.Avl Bal\\s*(?P<f1__amt_available_balance>[0-9][0-9,]*(?:\\.[0-9]+)?)\\s*$",
  "facts": [
    {"event_type": "transaction", "account_type": "bank_account", "direction": "credit", "status": "completed",
     "payment_mode": "neft", "institution_name": "Bank of India", "source_type": "sms",
     "groups": ["amt_transaction", "account_number", "event_time", "ref_utr", "party_name"]},
    {"event_type": "balance", "account_type": "bank_account", "direction": "none", "status": null,
     "institution_name": "Bank of India", "source_type": "sms",
     "groups": ["account_number", "event_time", "f1__amt_available_balance"]}
  ],
  "message_class": "fact",
  "suspected_scam": false,
  "anchor": {"fields": ["amt_transaction", "account_number", "ref_utr"], "strength": "strong"},
  "language": "en",
  "volume": {"messages": 0, "users": 0, "share_of_money_messages": 0.0},
  "validation": {"examples_matched": "10/10", "values_in_text": "pass", "balance_not_amount": "pass",
                 "balance_chain": "9/9", "no_personal_text": "pass", "no_overlap": "pass", "speed": "pass",
                 "labels_in_value_lists": "pass", "fact_needs_anchor": "pass"},
  "lifecycle": {"source": "learned", "workstream": "build_2026-12", "version": 1, "status": "candidate",
                "replaces": null, "reviewed_by": null, "reviewed_at": null, "review_decision": null, "review_reason": null},
  "review": []
}
```

(Fill `volume` with the real counts.)

---

## 7. Validation checks

Run all checks on every new or changed template. **Hard** checks must pass for a template to be kept as `candidate`; **soft** checks add a `review` code.

| # | Check | Type | How |
| --- | --- | --- | --- |
| 1 | Compiles | Hard | Compiles with the Python `regex` module, case-insensitive and DOTALL |
| 2 | Matches its examples | Hard | Matches every example in its group (n/n) |
| 3 | Values appear in the text | Hard | Every captured amount, number, reference and date appears in the message (amounts compared without commas) |
| 4 | Balance is not the amount | Hard | No `amt_transaction` (or other movement role) captures the number after "bal", "balance", "avl", "available" or "limit" |
| 5 | Labels are in the value lists | Hard | Every label value is in section 6.2; every group name follows section 6.3 |
| 6 | No personal text | Hard | Template text and regex contain no real names, numbers, amounts, dates, UPI IDs or references from examples. Literal words must appear in at least 3 users' messages |
| 7 | A fact needs an anchor | Hard | `message_class=fact` requires an anchor of strength weak or better. A `bill` or `transaction` with `status=scheduled` needs an amount and a date |
| 8 | No overlap | Hard | Does not match messages already read by another template of the same sender, unless it replaces that template (`replaces`) |
| 9 | Speed | Hard | No match takes more than 2 ms on any build message of its sender. No nested unbounded quantifiers such as `(.+)+` |
| 10 | Balance chain | Soft | Where a sender's messages carry balances: for consecutive messages on the same account, previous balance ± amount = new balance. Report held / tested |
| 11 | Generalises | Soft | Matches at least 2 users, or is flagged `single_user` |
| 12 | Language consistency | Soft | `language` matches the script of the examples |
| 13 | Class consistency | Soft | `offer` and `marketing` templates capture no `account_number`; `fact` templates with offer wording are flagged `fact_with_offer_wording` |

---

## 8. Files to produce

All in `data/smart-human/templates/build_<YYYY-MM-DD>/`.

| File | Contents |
| --- | --- |
| `00_exclusions.json` | Evaluation users removed; counts |
| `01_split.json` | Build and hold-out user lists; seed |
| `02_clean_counts.json` | Raw, copies, drops by reason, kept: overall and per user. They must add up |
| `03_baseline_existing.json` | Coverage of existing templates by sender type, language and month; per-template match counts, value checks and timeouts |
| `04_groups_ranked.jsonl` | Unmatched groups with counts and masked examples; the coverage curve |
| `templates_learned_v1.jsonl` | New templates (section 6), no examples |
| `templates_team_v2.jsonl` | Fixed team templates; old versions kept as `retired` |
| `05_validation.jsonl` | Per template: every check's result |
| `06_rejected.jsonl` | Rejected drafts with the failed check and reason |
| `07_holdout_report.md` | Step 9 results, in plain language, with tables |
| `08_review_sheet.csv` | Step 10 sample. Columns: template_id, sender, sender_type, language, message_class, event types, labels, anchor, masked examples (3), validation summary, review codes, then empty columns for decision (approve / approve_with_edit / reject), reason code, edited regex or labels, reviewer, date |
| `RUN_LOG.md` | What you ran, in order, with counts at each step, problems met and decisions taken |

The masked examples in `04_groups_ranked.jsonl` and `08_review_sheet.csv` are working files for review. They never go into the library files.

---

## 9. When to stop and ask

Stop and report, without guessing, if:
- the hold-out or sealed user list is missing;
- the SMS sample lacks a sender, timestamp or body field;
- a check fails for more than 20% of drafted templates in a sender type;
- hold-out coverage is below 85% or value accuracy below 95% after step 9;
- you find personal data in an existing library file;
- the nomenclature and this spec conflict outside section 4.

---

## 10. Final checklist

- [ ] Evaluation users removed before any other step, and none remain
- [ ] Build and hold-out users split with a recorded seed; hold-out users not looked at until step 9
- [ ] Counts add up at every step
- [ ] Existing team templates run first; only unmatched groups get new templates
- [ ] Every template passes all hard checks; rejections recorded with reasons
- [ ] All group names and labels follow section 6, including `alert_type`, the new `bill_category` values, `suspected_scam` and the society-position convention
- [ ] No personal text in any library file
- [ ] Team templates fixed: renamed groups, balances, anchors and dates captured, personal names removed, old versions retired
- [ ] Hold-out report written with coverage, accuracy, top misses and the build-vs-hold-out comparison
- [ ] Review sheet of 300 templates written; every template still `candidate`
- [ ] `RUN_LOG.md` complete
