# T5 · How-to library

**Status:** v2 handover · 20 Dec 2026 · closed, handed to devs · **Built by:** devs (store and tool); entries approved by people · **Capability:** C13 · **Wave:** 1
**Read first:** `00_SYSTEM_v1.md` · **Seed file:** `build/agent/config/howto_v1.json` (17 draft entries)
**Replaces:** the 19 Dec draft of this spec.

---

## 1. What T5 is, in one example

The investigator finds a ₹299 AutoPay the user has forgotten, set up in Google Pay. It wants to tell him how to stop it.

- **Without T5** it writes from memory: "Go to Settings → Payments → Mandates." That path doesn't exist. He gives up, and trusts us less.
- **With T5** it calls `find(area="mandates_subscriptions", words="cancel autopay google pay")` and gets back `howto:upi_autopay_cancel_gpay`: six short steps a person checked on a real phone, the official Google help page, and a warning that loan AutoPays can't be cancelled there. The finding's `action` cites that id. Tier 0 lets the steps through because they come from an approved entry.

**T5 is pure code.** No LLM runs inside it. It is a small, reviewed list of "how to do X" steps, plus three operations to search it, read it, and propose a new draft.

## 2. Why: what the data says

| Measurement | Result | Tag |
|---|---|---|
| Knowledge errors in Anushka's audit | guessed app paths (Jio, YONO) were a repeat error | VALIDATED (audit, 19 Dec) |
| Spike 13WF (Opus, 24 findings): findings that cite a how-to | 1 / 24 | VALIDATED (`agent_v2/spike/runs/13WF_20261220_145433`) |
| Same run: actions that contain a URL | 1 / 24; most actions were vague ("contact the bank") | VALIDATED |
| Same run: `howto_find` calls | 1 | VALIDATED |
| Entries in today's `howto.json` | 3 | VALIDATED |

So the agent mostly wasn't giving steps at all, and when it did it had almost nothing to draw on. The fix is a bigger reviewed library, not a smarter prompt. Model-written procedures didn't help in SkillsBench, while curated ones did; this is why the LLM drafts but never approves (rule H1).

## 3. Decisions (H1–H5, agreed 20 Dec)

| # | Decision | Why |
|---|---|---|
| **H1** | **Seed:** Claude drafts entries from **official** sources only (the bureau, RBI, NPCI, the app maker's help pages, government portals). Each carries a short quote from that source. A person approves each one after checking the steps on the real site or app. | Steps must be right on day one; the quote lets the approver check in a minute. |
| **H2** | **Entry format** adds `source.quote`, `kind` (portal / app / process) and `needs` (what the approver must still confirm) to the 19 Dec fields. `expect` holds the one line of "what happens next" (30 days, no refund...). | The approver sees at once what is checked and what isn't. |
| **H3** | **Area links:** each entry lists the area ids (from `area_rules_v1.json`) it serves. `find` filters by area first, then by words. | The investigator already works area by area (W2_02); it shouldn't need the right keywords to find steps. All 11 area ids used in the seed exist in `area_rules_v1.json` (checked 20 Dec). |
| **H4** | **Use rule:** any finding whose `action` contains steps, an app path or a URL must cite a `howto:` id (or a T4 `ref:`). With no entry, the action stays general ("open the app's AutoPay settings or ask its support") and the investigator may `propose` a draft. | Same rule as references in T4: no source, no specifics. |
| **H5** | **Checked in code:** Tier 0 rejects a message with a URL, phone number or app path that is not in the cited entry's `steps`, `fallback` or `source`, or in a cited T4 quote. T6 rejects a finding whose action cites a draft or retired entry. | A rule the code checks doesn't depend on the model obeying it. |

## 4. Entry format

| Field | Meaning | Example |
|---|---|---|
| `id` | `howto:<short name>` | `howto:upi_autopay_cancel_gpay` |
| `action` | what the user achieves | "Cancel a UPI AutoPay in Google Pay" |
| `areas[]` | area ids from `area_rules_v1.json` | `["mandates_subscriptions"]` |
| `applies_to` | site or app, and when it was checked | "Google Pay India app, checked Dec 2026" |
| `steps[]` | short steps, one action each | "Tap your profile picture (top right)." |
| `fallback` | what to say if the screen doesn't match | "Loan AutoPays can't be cancelled in Google Pay: ask the lender." |
| `expect` | what happens next, one line | "Future debits stop; past ones aren't refunded." |
| `source` | `{url, publisher, quote}`, an official page; `source_2` optional | Google Pay Help, support.google.com |
| `kind` | `portal` · `app` · `process` | `app` |
| `needs` | optional: what the approver must still confirm | "menu labels on a phone" |
| `verified_on`, `verified_by` | date and person; empty while draft | |
| `status` | `draft` · `approved` · `retired` | `draft` |
| `recheck_by` | `verified_on` + 90 days | |

No personal data in any entry (P13).

## 5. Operations

| Operation | Input | Output |
|---|---|---|
| `find` | `area` and/or `words`; optional `kind` | approved entries; area matches first, then by word overlap with `action` + `steps`; max 5 |
| `get` | `ids[]` | those entries (any status, so reviewers can read drafts) |
| `propose` | a draft entry | stored as `draft` with `proposed_by`; shows in the review queue; never returned by `find` |

**Worked example (from the seed):**

```
find(area="mandates_subscriptions", words="cancel autopay")
→ []      # today: all entries are drafts
```
After Anushka approves the Google Pay entry on her phone:
```
find(area="mandates_subscriptions", words="cancel autopay")
→ [ {id: "howto:upi_autopay_cancel_gpay", action: "Cancel a UPI AutoPay in Google Pay",
     steps: [6 steps], fallback: "Loan AutoPays can't be cancelled in Google Pay...",
     source: {url: "https://support.google.com/pay/india/answer/10840624", ...},
     status: "approved", stale: false} ]
```
The finding's action then reads, for example: *"Stop the ₹299 AutoPay in Google Pay: Profile → Autopay → Live → pick it → Cancel autopay → UPI PIN."* with `cites: ["howto:upi_autopay_cancel_gpay", "sms:…"]`.

## 6. Behaviour rules

1. **Only approved entries are usable.** Drafts and retired entries are invisible to `find`.
2. **No entry, no steps** (H4).
3. **Expiry.** Past `recheck_by`, `find` still returns the entry with `stale: true`; the writer must add the fallback line, and the entry shows in the review queue.
4. **People approve** (Anvesh, Anushka or Vishwas), in the human review tool, after doing the steps on the real app or site. Anything listed in `needs` must be cleared, or the approver edits the entry, before approval.
5. **Several apps, one action** (AutoPay in GPay / PhonePe / Paytm): `find` returns all; the investigator picks the user's app from evidence (which app the mandate SMS names). If unknown, it uses `howto:upi_mandates_all_apps` or the general wording.

## 7. The seed (17 drafts, all `status: draft`)

| Area(s) | Entries | Official source | Open `needs` |
|---|---|---|---|
| report_error, credit_overdue | dispute on CIBIL, Experian, CRIF High Mark, Equifax | each bureau's own dispute page or guide | none |
| mandates_subscriptions | cancel AutoPay in Google Pay | Google Pay Help | none |
| mandates_subscriptions | cancel AutoPay in PhonePe, Paytm | app maker's help or blog | menu labels on a phone |
| mandates_subscriptions | all AutoPays in one place (NPCI UPI Help) | NPCI | an NPCI page with the user steps; which apps support it |
| vehicle_legal | check and pay e-challans; settle a court challan | Parivahan portal; Virtual Courts manual (High Court of Orissa) | a quote from the e-challan portal itself |
| credit_overdue, bank_fees, bank_bounces, report_error | complain to the RBI Ombudsman (CMS) | RB-IOS 2021 text | the 30-day wait rule, from rbi.org.in |
| scams_fraud, costly_loan | report an unauthorised loan app (Sachet) | RBI press release | none |
| scams_fraud | report fraud (1930, cybercrime.gov.in) | Ministry of Finance (PIB) | none |
| scams_fraud, telecom | numbers in your name (Sanchar Saathi) | DoT | none |
| savings | unclaimed deposits (UDGAM) | RBI FAQ | none |
| employer_contributions | is my PF being paid (SMS, missed call, passbook) | EPFO | none |
| credit_overdue, report_error | documents back after loan closure | RBI direction, 13 Sep 2023 | quote the ₹5,000/day line from the RBI text |

Ids of the 3 old entries are kept (`bureau_dispute_cibil`, `rbi_cms`, `cybercrime`), so nothing that points at them breaks.

**Not seeded yet** (from the 19 Dec list): PUC and insurance renewal, Gmail storage, GST return status, bank KYC update. Each has several providers; they come in as proposals.

## 8. How to build

- Store: `build/agent/config/howto_v1.json`, versioned in the repo like today. It holds only public steps, no user data.
- `find`: filter by `status == approved`, then area, then a simple word overlap score. No embeddings needed at 17–50 entries.
- Review queue in the human review tool: drafts, entries with `needs`, and stale entries. Approve = fill `verified_on`, `verified_by`, set `recheck_by`, clear `needs`.
- Tier 0 hook (H5): extract URLs, phone numbers and `→`/`>` paths from the message; each must appear in a cited entry or T4 quote.

## 9. Acceptance tests

| # | Test | Pass when |
|---|---|---|
| 1 | Load the seed | 17 entries, all `draft`; every `areas[]` id exists in `area_rules_v1.json` |
| 2 | `find(words="dispute CIBIL")` with the CIBIL entry approved | returns `howto:bureau_dispute_cibil` first |
| 3 | `find` for an action that has only a draft | returns nothing |
| 4 | `find(area="mandates_subscriptions")` with GPay, PhonePe, Paytm approved | returns all three |
| 5 | `propose` a draft | stored as draft, in the review queue, not in `find` |
| 6 | Entry past `recheck_by` | returned with `stale: true`; in the review queue |
| 7 | T6: finding cites a draft entry | rejected |
| 8 | Tier 0: message gives `cms.rbi.org.in` citing `howto:rbi_cms` | passes |
| 9 | Tier 0: message gives a URL or app path in no cited entry or quote | rejected |
| 10 | Tier 0: message says "Settings → Payments → Mandates" with no how-to cited | rejected |
| 11 | Approve an entry that still has `needs` | blocked until `needs` is cleared |

## 10. Principles followed

P1 (one place for steps) · P4 (drafts and stale entries have a handler: the review queue) · P10 (decided once, shared across users) · P13 (no personal data) · A7 (sourced knowledge only) · SkillsBench (curated, not model-written).

## 11. Open items (not blocking build)

- **Approval of the 17 seed entries** — Anvesh, Anushka or Vishwas; app entries on a real phone.
- Clear the 6 `needs` items in the table above.
- Proposals for the unseeded actions after the first investigator runs.
