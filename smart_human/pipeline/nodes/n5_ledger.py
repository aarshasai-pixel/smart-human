"""N5 Ledger, balances and reconciliation (SMS part; statements join in with N6).

Node: run(ctx) reads and writes under ctx.run_dir.
Reads  <run_dir>/n4/labelled_messages.jsonl, the template files (fact specs), <run_dir>/n3/identity_summary.json
Writes <run_dir>/n5/
  ledger.jsonl          one row per money movement (kind=transaction) or per unexplained interval (kind=unexplained)
  events.jsonl          failed and declined debits, scheduled/upcoming debits, bills, mandates, alerts, account updates
  balances.jsonl        every stated balance: account, time, value, type, message
  accounts.json         account registry: institution, type, last 4, owner (SELF / H1.. / unknown), first/last balance
  reconciliation.jsonl  one row per interval between two stated balances: opening, in, out, expected, closing, gap, class
  summary.json, n5_log.json

Rules (architecture decisions part 1, N5, 20-24 Nov):
- One ledger; every later node reads only these files.
- Copies across messages are folded by reference first (UPI ref, UTR, RRN), then by account + amount + direction within
  60 minutes from a different sender; folded rows keep links to every message.
- Grades: `corroborated` (2+ independent messages agree), `single`, `conflict` (they disagree), `proven` only from an
  authoritative document (N6 statements; none yet). How a row was read is separate: reading = template status.
- Interval reconciliation per account: between consecutive stated balances, gap = closing - (opening + in - out).
  A gap is classified before it is called missing money: ordering artefact (adjacent pair cancels), copy/sign (gap = 2x or
  -1x a row), own transfer (equal and opposite gap on another own account within a day), bank posting (small, at month end),
  missing messages (the rest). Each gap is stored as an `unexplained` ledger row (principle 9); never spend or income.
- A row with no account that exactly closes a gap on one account of the same bank is assigned to it (by balance fit).
- Accounts that never state a balance are `unverifiable`, not explained.
"""
import collections
import json
import os
import re
import time
from datetime import datetime, timedelta

from smart_human.pipeline.context import NodeContext

# SMS template libraries (fact specs), in priority order: the first holder of a template id wins; the run's own one-off
# templates (n4/one_off_templates.jsonl) come last
TEMPLATE_LIBRARIES = ("data/smart-human/templates/library/templates_rc1.9.jsonl", "data/smart-human/templates/library/templates_team_v1.jsonl",
                      "data/smart-human/templates/library/templates_learned_v1.jsonl")
RC_SHEET = "data/smart-human/templates/library/templates_rc1.9_sheet.json"  # rc1.9 labels win over the team copy (same rule as N4)

MOVE = ("amt_transaction", "amt_refund", "amt_cashback", "amt_disbursed_amount", "amt_net_amount", "amt_adjustment")
BAL = ("amt_available_balance", "amt_ledger_balance", "amt_closing_balance")


def money(v):
    try:
        return round(float(re.sub(r"[,\s]", "", v)), 2)
    except (TypeError, ValueError):
        return None


def last4(v):
    d = re.sub(r"\D", "", v or "")
    return d[-4:] if len(d) >= 3 else None


def base(k):
    return re.sub(r"_\d+$", "", k.split("__")[-1])



def specs_for(r, TPL):
    """Fact specs: team templates carry one label set for all groups; learned ones list facts with their groups.
    Email-service reads carry the same label dict on the labelled row."""
    t = TPL.get(r["template_id"] or "")
    if not t:
        labels = r.get("template_labels") if r.get("template_source") == "email_service" else None
        return [(labels, None)] if isinstance(labels, dict) and labels.get("event_type") else []
    if t.get("facts"):
        return [(f, set(f.get("groups") or [])) for f in t["facts"]]
    return [(t.get("labels") or {}, None)]


_NAR_PREFIX = re.compile(r"^\s*(?:(?:TO|BY)\s+TRANSFER\s*-?\s*|(?:WDL|DEP)\s+TFR\s*|INB/|MOB/|NET/)+", re.I)
_MANDATE = re.compile(r"^\s*(?:N?ACH|ECS)\s*[-/ ]?\s*(?:D|DR|DEBIT)?\s*[-/ ]*(?:TP\s+ACH\s+)?([A-Za-z][A-Za-z .&]{2,}?)(?:\s*[-/ ]\s*[A-Za-z]*\d|\s*$)", re.I)
_CARD_NAR = re.compile(r"^\s*(?:POS|ECOM|PCD|VPS|IPS|ECM)\b\S*\s+(?:\d{4,6}[X*]+\d{4}\s+)?(.+?)(?:\s{2,}|\s+\d{2}[/-]\d{2}|$)", re.I)
BANK_WORD = re.compile(r"(?i)^(?:.*\bbank\b.*|.*\bbank ltd\b.*|sbi|sbin|hdfc|icici|axis|kotak|yesb|yes|pnb|bob|canara|union|idbi|idfc|indusind|federal|utib|kkbk|barb|ubin|cnrb|ipos|paytm payments bank)$")


def narration_mode(n):
    """Payment mode named at the start of a statement narration (after transfer prefixes); 'unknown' when none."""
    n = _NAR_PREFIX.sub("", n or "")
    m = re.match(r"\s*(UPI|NEFT|IMPS|RTGS|NACH|ACH|ECS)\b", n, re.I)
    if m:
        return "nach" if m.group(1).lower() == "ecs" else m.group(1).lower()
    if re.match(r"\s*(?:ATW|NWD|ATM|EAW|CASH\s*WDL|CSH\s*WDL|CWDR)\b", n, re.I):
        return "atm"
    if _CARD_NAR.match(n):
        return "card"
    return "unknown"


def narration_party(n):
    """The counterparty in a bank statement narration ('NEFT/AXNF123/PAYTM PAYMENTS SERVICES LTD', 'UPI/6091.../RAVI K/YESB/...',
    'UPI-RAVI KUMAR-ravi@okaxis-UTIB0001234-4123...', 'ACH D- TP ACH BAJAJFIN-1234567', 'POS 5123XXXXXX1234 SHOP NAME'):
    a fixed position where the format has one, else the first part made of words, not codes, VPAs, IFSCs, channels or banks."""
    n = _NAR_PREFIX.sub("", n or "")  # SBI 'TO TRANSFER-UPI/DR/...', 'WDL TFR UPI/...'
    mm = _MANDATE.match(n)
    if mm and not re.match(r"(?i)\s*(?:n?ach|ecs)\s*$", mm.group(1)):
        return mm.group(1).strip(" .-")[:40] or None
    mc = _CARD_NAR.match(n)
    if mc:
        return re.sub(r"\s+", " ", mc.group(1)).strip()[:40] or None
    if not re.match(r"\s*(?:UPI|NEFT|IMPS|RTGS|NACH|ACH|MMT|BIL|INF|TRF)\b", n, re.I):
        return None  # a narration that does not start with a channel was not read cleanly (wrapped columns): no party from it
    # a time/date printed inside a wrapped narration cell splits a word ('RAVI 10:02 05 Jun 26 KUMAR' / 'MOHAMMA 10:02 05 Jun 26 D'):
    # the cell wrapped at its width, so the two pieces join without a space
    n = re.sub(r"\s*\b\d{1,2}:\d{2}(?::\d{2})?\s+\d{1,2}[ -](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[ -]\d{2,4}\b\s*", "", n, flags=re.I)
    n = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b|\b\d{1,2}[ -](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[ -]\d{2,4}\b", " ", n, flags=re.I)
    if "/" not in n and "|" not in n:
        n = re.sub(r"\s*[-*]\s*", "/", n)  # hyphen/star-separated formats ('UPI-NAME-VPA-IFSC-REF', 'NEFT-UTR-NAME-REMARK', 'NEFT*IFSC*UTR*NAME')
    parts = [re.sub(r"\s+", " ", p_).strip() for p_ in re.split(r"[/|*]", n) if p_.strip()]
    # fixed positions where the format has them: UPI/CR|DR/<ref>/<NAME>/..., UPI/P2A|P2M/<ref>/<NAME>/..., UPI/<NAME>/<vpa>/...
    # (hyphen form) and NEFT|IMPS|RTGS/<ref>/<NAME>/...
    is_upi = len(parts) > 1 and re.fullmatch(r"(?i)upi", parts[0])
    pos = 3 if is_upi and len(parts) > 3 and re.fullmatch(r"(?i)cr|dr|p2a|p2m|p2p", parts[1]) else \
          1 if is_upi and re.fullmatch(r"[A-Za-z][A-Za-z .]+", parts[1]) and not re.fullmatch(r"(?i)cr|dr|p2a|p2m|p2p|rev|na", parts[1]) else \
          2 if len(parts) > 2 and re.fullmatch(r"(?i)neft|imps|rtgs", parts[0]) and re.search(r"\d", parts[1]) else None
    if pos is not None and re.search(r"[A-Za-z]{2,}", parts[pos]) and not re.search(r"\d{6,}|@", parts[pos]) and not BANK_WORD.match(parts[pos]) \
            and not re.fullmatch(r"(?i)rev|reversal|refund|na|null|payment|upi", parts[pos]):
        return parts[pos][:40].strip()
    words = [p_ for p_ in parts if re.search(r"[A-Za-z]{3,}", p_) and "@" not in p_ and not BANK_WORD.match(p_)
             and not re.fullmatch(r"(?i)(upi|neft|imps|rtgs|nach|ach|cr|dr|inw|outw|p2a|p2m|p2p|ref|trf|by|to|from|rev|refund|na|null|"
                                  r"payment|payment from ph|pay|sent|paid|transfer|upi payment|collect|"
                                  r"[a-z]{4}0[a-z0-9]{6}|[a-z]{2,5}\d*|[a-z0-9]*\d{6,}[a-z0-9]*)", p_)]
    # first word part after the channel/reference, not the longest (the longest is often a remark or the bank's full name)
    if words:
        return words[0][:40].strip()
    vpa = next((p_ for p_ in parts if re.fullmatch(r"[\w.\-]+@[A-Za-z]+", p_)), None)
    return vpa  # no name in the narration (ICICI 'UPI/<ref>/<remark>/<vpa>/<bank>'): the UPI ID, which N7 reads


def _party_key(p):
    return re.sub(r"[^a-z0-9]", "", (p or "").lower())[:12]


akey = lambda inst, a: f"{inst or '?'}|{a}"
T0 = lambda x: datetime.fromisoformat(x["ts"])
# A bank or wallet row is the user's own account. A lender, biller, merchant or card issuer confirming it "received" money
# writes from its side: for the user that is money going out (a repayment, a bill paid), so it is a counterpart notice to
# a bank or card movement, not money in.
NOTICE_TYPES = {"credit_bureau", "lender", "lender_nbfc", "loan_app", "cooperative_society", "utility_biller", "telecom", "merchant", "insurer",
                "payment_gateway", "government", "employer", "other"}

RECEIPT_TYPES = {"telecom", "utility_biller", "merchant", "payment_gateway", "insurer"}

# (a) same reference, same user-direction and amount, within 3 days; a reference shared by different amounts is flagged as a
#     conflict, not merged. Only per-transaction numbers count: a mandate/UMN, application, case, customer or policy number is the
#     same on every monthly debit and would fold six autopay EMIs into one.
STANDING_REF = re.compile(r"mandate|umn|application|case|customer|consumer|loan|policy|agreement|biller|subscriber|account|card|_type$|terminal|atm|cdm|tid", re.I)


def sdate(d):
    for fmt in ("%d-%m-%Y", "%d-%b-%Y", "%d-%m-%y", "%d/%m/%Y"):
        try:
            return datetime.strptime(d, fmt).date()
        except ValueError:
            pass
    return None


def _cd(v):
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d-%b-%Y", "%d %B %Y", "%B %d, %Y", "%Y-%m-%d", "%d/%m/%y"):
        try:
            return datetime.strptime(str(v).strip(), fmt).date()
        except ValueError:
            pass
    return None


def _load_templates(R):
    """The SMS templates by id (fact specs), with the rc1.9 sheet's labels on templates that list no facts."""
    TPL = {}
    for p in TEMPLATE_LIBRARIES + (os.path.join(R, "n4", "one_off_templates.jsonl"),):
        if os.path.exists(p):
            for l in open(p):
                t = json.loads(l)
                TPL.setdefault(t["template_id"], t)
    _rcp = RC_SHEET
    if os.path.exists(_rcp):
        for rc_ in json.load(open(_rcp)):
            t = TPL.get(rc_["template_id"])
            if t and not t.get("facts"):
                lab = dict(t.get("labels") or {})
                for k in ("event_type", "direction", "account_type", "payment_mode"):
                    if rc_.get(k) and rc_[k] != "unknown":
                        lab[k] = rc_[k]
                t["labels"] = lab
    return TPL


def _load_owners(R):
    """Account last digits -> person code (SELF, H1..) from N3's identity summary."""
    idn = json.load(open(os.path.join(R, "n3", "identity_summary.json")))
    OWNER = {}
    for p in idn["people"]:
        for a in p["accounts"]:
            OWNER[a.strip(".")] = p["code"]
    return OWNER


def _parse(L, TPL, TXT):
    """Money rows, events and stated balances from the labelled messages."""
    items, events, balances = [], [], []
    for r in L:
        if r["kind"] not in ("sms", "email") or not r.get("facts") or r["message_class"] not in ("fact", "ambiguous"):
            continue
        if r["kind"] == "email" and r.get("read_by") not in ("email_service", "team", "learned", "one_off"):
            continue
        F = r["facts"]
        acct = next((last4(v) for k, v in F.items() if base(k) == "account_number"), None)
        bal = next((money(v) for k, v in F.items() if base(k) in BAL), None)
        # an unnamed reference (ref_unknown) still identifies the posting when it is long enough to be a transaction number
        refs = {base(k): v for k, v in F.items() if base(k).startswith("ref_") and v
                and (base(k) != "ref_unknown" or len(re.sub(r"\W", "", str(v))) >= 8)}
        # a payee name beats a UPI ID when a template read both (N7 can name a person or business from a name, rarely from a VPA)
        party = next((v for k, v in F.items() if base(k) == "party_name" and v), None) or \
            next((v for k, v in F.items() if base(k) == "party_upi_id" and v), None)
        if not party:  # a bank debiting its own charge names it in the text, not in a payee field
            mc_ = re.search(r"(required (?:minimum|average|monthly average) balance|minimum balance|sms (?:alert )?ch(?:ar)?ge?s?|\bchrgs?\b|\bchgs\b|charges? for (?:your )?(?:debit )?card|annual (?:maintenance )?(?:fee|charge)|card (?:issuance|maintenance) (?:fee|charge)|mandate (?:registration )?charge|nach mnd chrg|penal charges?|bounce charges?)",
                            TXT.get(r["msg_id"], ""), re.I)
            if mc_ and re.search(r"debit", TXT.get(r["msg_id"], ""), re.I):
                party = "bank charge: " + mc_.group(1).lower()
        if party:  # a template that ran past the merchant name ('avenue supermar. avl lmt:')
            party = re.split(r"\.?\s+(?:avl|available|bal|ref)\b", party, flags=re.I)[0].strip(" .:") or None
        if party and acct and re.fullmatch(r"(a/?c|ac|acct|account)[\s\-:.no]*[x*]*\d*" , party.strip().lower()) and last4(party) == acct:
            party = None  # a template read the row's own account ('Debited to Ac-XX2663') as the counterparty
        sp = specs_for(r, TPL)
        moved = False
        for spec, groups in sp:
            et = spec.get("event_type") or ""
            g = (lambda k: (groups is None and "__" not in k) or (groups is not None and k in groups))
            amt = next((money(v) for k, v in F.items() if g(k) and base(k) in MOVE), None)
            if amt is None and "transaction" in et:  # team templates with generic group names (f0_amount_0): first amount that is not the balance
                gen = [money(v) for k, v in F.items() if re.fullmatch(r"f\d+_amount_\d+", k) and money(v) is not None and money(v) != bal]
                if gen:
                    amt = gen[0]
            base_row = dict(msg_id=r["msg_id"], ts=r["ts_iso"], sender=r["sender_entity"], institution=r["institution"], sender_type=r.get("sender_type"),
                            account_type=spec.get("account_type"), account=acct, direction=spec.get("direction"),
                            status=spec.get("status"),
                            payment_mode=("cash" if re.search(r"Debited\s*\(CASH\)|cash withdrawal", TXT.get(r["msg_id"], ""), re.I)
                                          else spec.get("payment_mode") if spec.get("payment_mode") not in (None, "", "unknown") or not re.search(r"\bATM(?:ID)?\b", TXT.get(r["msg_id"], ""))
                                          else "atm"), refs=refs, party=party,
                            template_id=r["template_id"], kind=r.get("kind"), reading=(r.get("grade") or "unreviewed") + ("+generic_balance" if r.get("generic_fields") else ""),
                            whose=r.get("whose"))
            if "transaction" in et and amt is not None:
                st = (spec.get("status") or "unknown")
                if amt <= 0:  # an order or status email that prints 0.00: no money moved
                    events.append(dict(base_row, kind="zero_amount", amount=amt))
                elif st in ("completed", "reversed", "unknown", "pending") and spec.get("direction") in ("debit", "credit"):
                    items.append(dict(base_row, amount=amt, balance_after=bal))
                    moved = True
                else:
                    events.append(dict(base_row, kind="failed_debit" if st in ("failed", "cancelled") else "upcoming_debit" if st in ("scheduled", "conditional") else "transaction_other", amount=amt))
            elif et and et != "balance" and not et.startswith("transaction"):
                amts = {base(k): money(v) for k, v in F.items() if g(k) and base(k).startswith("amt_")}
                events.append(dict(base_row, kind=et.replace(" ", ""), amounts=amts))
        # balance facts: one per balance spec with its own account group (multi-account alerts), else the message-level pair
        per_spec = []
        for spec, groups in sp:
            if spec.get("event_type") == "balance" and groups:
                a_ = next((last4(F[k]) for k in groups if base(k) == "account_number" and F.get(k)), None)
                b_ = next((money(F[k]) for k in groups if base(k) in BAL and F.get(k)), None)
                if b_ is not None and (a_ or (acct and len([1 for s_, g_ in sp if s_.get("event_type") == "balance"]) == 1)):
                    per_spec.append((a_ or acct, b_))
        if not per_spec and bal is not None and acct:
            per_spec = [(acct, bal)]
        for k_, (a_, b_) in enumerate(per_spec):
            balances.append(dict(account=a_, institution=r["institution"], ts=r["ts_iso"], value=b_, msg_id=r["msg_id"] + (f"#{k_}" if k_ else ""),
                                 with_movement=moved and a_ == acct, sender=r["sender_entity"]))
    return items, events, balances


def _canonicalise(items, balances):
    # one institution, two spellings ('sbi' from an email sender, 'SBI' from an SMS header): one key per institution, the most
    # common spelling, so one account does not split into two
    _sp = collections.defaultdict(collections.Counter)
    for x in items + balances:
        if x.get("institution"):
            _sp[re.sub(r"\W", "", x["institution"]).lower()][x["institution"]] += 1
    _canon_inst = {v: c.most_common(1)[0][0] for c in _sp.values() for v in c}
    for x in items + balances:
        if x.get("institution") in _canon_inst:
            x["institution"] = _canon_inst[x["institution"]]

    # one account, two masks: banks show 3 digits in some messages and 4 in others ('X911' / '..2911'). A shorter number that is
    # the tail of exactly one longer number at the same institution is that account.
    _ids = collections.defaultdict(set)
    for x in items + balances:
        if x.get("account"):
            _ids[x.get("institution")].add(x["account"])
    _remap = {}
    for inst_, ids_ in _ids.items():
        for a_ in ids_:
            longer = [b_ for b_ in ids_ if len(b_) > len(a_) and b_.endswith(a_)]
            if len(longer) == 1:
                _remap[(inst_, a_)] = longer[0]
    for x in items + balances:
        if (x.get("institution"), x.get("account")) in _remap:
            x["account_as_messaged"], x["account"] = x["account"], _remap[(x.get("institution"), x["account"])]


def _accounts_registry(R, items, balances, OWNER, TXT):
    """The accounts registry, with the owner of each (document, or assumed from its alerts)."""
    accounts = {}
    for x in items + balances:
        if x.get("account"):
            k = akey(x.get("institution"), x["account"])
            acc = accounts.setdefault(k, dict(key=k, institution=x.get("institution"), last4=x["account"], types=collections.Counter(),
                                              owner=OWNER.get(x["account"], "unknown"), rows=0, balances=0))
            if x.get("account_type"):
                acc["types"][x["account_type"]] += 1

    _st_lines = collections.Counter()
    if os.path.exists(os.path.join(R, "n6", "statement_txns.jsonl")):
        for l in open(os.path.join(R, "n6", "statement_txns.jsonl")):
            _st_lines[str(json.loads(l).get("account_last4") or "")] += 1

    # owner of accounts no document ties to a person: a bank account whose alerts (5+ stated balances) come to this phone is
    # assumed to be the holder's, and says so (owner_how). A document naming another person always wins (H1's pension account).
    for k, acc in accounts.items():
        acc["owner_how"] = "document (N3)" if acc["owner"] != "unknown" else None
        nbal = sum(1 for b in balances if akey(b["institution"], b["account"]) == k)
        nrows = sum(1 for x in items if akey(x.get("institution"), x.get("account")) == k)
        gov = any(re.search(r"\b(dbt|pm[- ]?kisan|apbs|pension|pmsby|pmjjby|scholarship)\b", TXT.get(x["msg_id"], ""), re.I)
                  for x in items if akey(x.get("institution"), x.get("account")) == k)
        nst = _st_lines.get(acc["last4"], 0)
        if acc["owner"] == "unknown" and "bank_account" in acc["types"] and nst >= 10 and not gov:
            # a bank statement for this account mailed to the user's own inbox, with real activity: the holder's account
            acc["owner"], acc["owner_how"] = "SELF", f"assumed: {nst} statement lines for this account in the user's mailbox; no document names another owner"
        elif acc["owner"] == "unknown" and "bank_account" in acc["types"] and nbal >= 5:
            if nrows >= 10 and not gov:
                acc["owner"], acc["owner_how"] = "SELF", f"assumed: {nbal} balance alerts and {nrows} transactions on this phone; no document names another owner"
            else:  # alerts alone do not make an account the holder's: a family member's account can alert the same phone
                acc["owner_how"] = (f"not assumed: {nbal} alerts but only {nrows} transactions" if nrows < 10 else "not assumed") + \
                                   ("; government benefit or scheme messages point to a possibly different beneficiary" if gov else "")
    return accounts


def _roles(items):
    """Roles: whose books a row is written from."""
    for x in items:
        own = x.get("account_type") in ("bank_account", "wallet") and x.get("sender_type") not in NOTICE_TYPES - {"other"}
        if x.get("account_type") in ("loan", "utility", "subscription", "insurance") or (x.get("sender_type") in NOTICE_TYPES - {"other"} and not own):
            x["role"] = "counterpart_notice"
            x["user_direction"] = "debit" if x["direction"] == "credit" else "credit"
        elif x.get("account_type") == "credit_card":
            x["role"] = "card"
            x["user_direction"] = x["direction"]
        else:
            x["role"] = "bank"
            x["user_direction"] = x["direction"]


def merge(keep, other, rule, dropped):
    keep["merged_from"] += other["merged_from"]
    keep["grade"] = "corroborated" if keep["sender"] != other["sender"] or rule.startswith("notice") else keep["grade"]
    keep.setdefault("merge_rules", []).append(rule)
    # the kept row takes what only the other copy stated (its balance is a point in the chain; its payee or reference may be the
    # only one); where both state a value and they differ, the difference is recorded, not silently dropped
    for f_ in ("account", "balance_after", "party", "payment_mode"):
        if keep.get(f_) in (None, "", "unknown"):
            keep[f_] = other.get(f_) if other.get(f_) not in (None, "") else keep.get(f_)
        elif other.get(f_) not in (None, "", "unknown") and f_ in ("account", "balance_after") and str(other[f_]) != str(keep[f_]) \
                and not (f_ == "account" and (str(keep[f_]).endswith(str(other[f_])) or str(other[f_]).endswith(str(keep[f_])))):
            keep.setdefault("merge_conflicts", []).append(dict(field=f_, kept=keep[f_], other=other[f_], other_row=other["row_id"]))
    keep["refs"] = dict(other.get("refs") or {}, **(keep.get("refs") or {}))
    other["merged_into"] = keep["row_id"]
    dropped.add(other["row_id"])


def _self_bank(accounts, last4_):
    """The holder's own bank account with these last digits, if exactly one."""
    hit = [a for a in accounts.values() if last4_ and a["last4"] == last4_ and a["owner"] == "SELF" and "bank_account" in a["types"]]
    return hit[0] if len(hit) == 1 else None


def _fold(items, accounts, TXT):
    """Copy folding (merge rules, in order; each merge records its rule). Returns the ledger rows, the unlinked notices and
    the ids of rows merged into another."""
    for i, x in enumerate(items):
        x["row_id"] = f"L{i + 1:05d}"
        x["merged_from"], x["grade"] = [x["msg_id"]], "single"
    dropped = set()
    by_ref = {}
    for x in sorted(items, key=lambda x: x["ts"]):
        for k, v in x["refs"].items():
            if STANDING_REF.search(base(k)):
                continue
            key = re.sub(r"\W", "", str(v)).lower().lstrip("0")  # by value: templates name the same number differently (ref_upi_ref / ref_unknown)
            if len(key) < 6:
                continue
            y = by_ref.get(key)
            if y and y["row_id"] in dropped:
                y = next((z for z in items if z["row_id"] == y.get("merged_into")), None)  # the copy it was folded into
            if y and x["row_id"] not in dropped and abs(T0(x) - T0(y)) <= timedelta(days=3):
                if y["user_direction"] == x["user_direction"] and abs(y["amount"] - x["amount"]) < 0.5:
                    keep, other = (y, x) if y["role"] == "bank" or x["role"] != "bank" else (x, y)
                    merge(keep, other, f"same reference ({k})", dropped)
                    for v2 in keep["refs"].values():  # every number of the kept row now points at it (a third copy folds too)
                        k2 = re.sub(r"\W", "", str(v2)).lower().lstrip("0")
                        if len(k2) >= 6:
                            by_ref[k2] = keep
                elif y["user_direction"] == x["user_direction"] and not (
                        x.get("balance_after") is not None and y.get("balance_after") is not None and x["balance_after"] != y["balance_after"]):
                    # same number, different amounts, and no balances showing two postings: two readings disagree. (Two different
                    # stated balances mean two real postings sharing a non-unique number: a cash machine ID, a type code.)
                    x["ref_collision"] = y["row_id"]
                    x["grade"] = y["grade"] = "conflict"
                    x["conflict"] = y["conflict"] = dict(field="amount", rows=[x["row_id"], y["row_id"]], values=[x["amount"], y["amount"]], ref=k)
                else:
                    x["ref_collision"] = y["row_id"]
                break
            by_ref.setdefault(key, x)
    alive = sorted([x for x in items if x["row_id"] not in dropped], key=lambda x: x["ts"])
    T_ = lambda x: datetime.fromisoformat(x["ts"])
    # (b) the same posting told twice by the bank: same account, amount, direction and stated balance within 24 h;
    #     or an 'account not stated' row vs an account-stated row, same amount and direction, within 10 min
    for i, x in enumerate(alive):
        if x["row_id"] in dropped or x["role"] != "bank":
            continue
        for y in alive[i + 1:]:
            if T_(y) - T_(x) > timedelta(hours=24):
                break
            if y["row_id"] in dropped or y["role"] != "bank" or y["direction"] != x["direction"] or abs(y["amount"] - x["amount"]) > 0.5:
                continue
            if x.get("account") and x.get("account") == y.get("account") and x.get("balance_after") is not None and x.get("balance_after") == y.get("balance_after"):
                merge(x, y, "same account, amount and stated balance <=24 h (second message)", dropped)
            elif bool(x.get("account")) != bool(y.get("account")) and T_(y) - T_(x) <= timedelta(minutes=10) and x["sender"] == y["sender"]:
                merge(x if x.get("account") else y, y if x.get("account") else x, "same amount <=10 min, account not stated", dropped)
            elif {x.get("kind"), y.get("kind")} == {"sms", "email"} and T_(y) - T_(x) <= timedelta(hours=6) \
                    and (x.get("institution") or "").lower() == (y.get("institution") or "").lower() and x.get("institution") \
                    and (not x.get("account") or not y.get("account") or x["account"] == y["account"]) \
                    and (x.get("balance_after") is None or y.get("balance_after") is None or x["balance_after"] == y["balance_after"]) \
                    and not (set(map(str, (x.get("refs") or {}).values())) and set(map(str, (y.get("refs") or {}).values()))
                             and not set(map(str, x["refs"].values())) & set(map(str, y["refs"].values()))):
                # the bank's email alert and its SMS for one posting (the email sender is an address, never the SMS header)
                keep, other = (x, y) if x.get("kind") == "sms" else (y, x)
                merge(keep, other, "bank email alert and SMS: same institution, account, amount and direction <=6 h", dropped)
                break  # one email per SMS
    # (b2) the same card spend told by SMS and by an email alert: same card, amount and direction, close in time.
    #      Different merchants are left as two spends.
    alive = sorted([x for x in items if x["row_id"] not in dropped], key=lambda x: x["ts"])
    for i, x in enumerate(alive):
        if x["row_id"] in dropped or x["role"] != "card":
            continue
        for y in alive[i + 1:]:
            if T_(y) - T_(x) > timedelta(hours=3):
                break
            if y["row_id"] in dropped or y["role"] != "card" or y["direction"] != x["direction"] or abs(y["amount"] - x["amount"]) > 0.5:
                continue
            if not x.get("account") or x.get("account") != y.get("account"):
                continue
            if x.get("kind") == y.get("kind"):
                continue  # two SMS (or two emails) of the same amount at the same shop are two spends
            px, py = _party_key(x.get("party")), _party_key(y.get("party"))
            if px and py and px not in py and py not in px:
                continue
            rx_, ry_ = set(map(str, (x.get("refs") or {}).values())), set(map(str, (y.get("refs") or {}).values()))
            if rx_ and ry_ and not rx_ & ry_:
                continue
            keep, other = (x, y) if len(x.get("refs") or {}) >= len(y.get("refs") or {}) else (y, x)
            merge(keep, other, "same card, amount and direction <=3 h (email and SMS)", dropped)
            break
    # (c) counterpart notices (lender, biller, merchant, payer) vs a bank or card movement of the same amount:
    #     lender 'received' up to 5 days after the debit; others within 60 minutes either side; payer notices the same day
    for x in [x for x in alive if x["role"] == "counterpart_notice" and x["row_id"] not in dropped]:
        lender = x.get("account_type") == "loan" or x.get("sender_type") in ("lender", "lender_nbfc", "loan_app", "cooperative_society")
        lo, hi = (timedelta(days=5), timedelta(minutes=60)) if lender else (timedelta(minutes=60), timedelta(minutes=60))
        # templates disagree on whose side a notice's direction is written from (a lender's 'EMI received' is labelled credit),
        # and a notice never adds money by itself, so it matches on amount and time; a debit is preferred
        cands = [y for y in alive if y["row_id"] not in dropped and y["role"] in ("bank", "card")
                 and abs(y["amount"] - x["amount"]) < 0.5 and -hi <= T_(x) - T_(y) <= lo]
        cands.sort(key=lambda y: (y["direction"] != "debit", abs((T_(x) - T_(y)).total_seconds())))
        if cands:
            y = cands[0]
            merge(y, x, "notice: " + ("lender confirms the debit (<=5 days after)" if lender else "receipt or notice, same amount <=60 min"), dropped)
        elif not lender and x.get("sender_type") in RECEIPT_TYPES and x["direction"] == "debit":
            # a merchant or biller receipt of the user's payment with no bank or card row: the payment happened but its bank
            # SMS is missing. It is a money row (out), account unknown until balance fit places it.
            x.update(role="receipt_only", user_direction="debit", account=None, account_from=x.get("account"), institution_from=x.get("institution"),
                     institution=None, how="merchant receipt with no matching bank/card row")
        elif lender and re.search(r"disburs", TXT.get(x["msg_id"], ""), re.I) and _self_bank(accounts, x.get("account")):
            # a lender's disbursal notice naming the holder's own bank account, with no bank credit row: the loan money did arrive
            # (the bank SMS is missing). A money row in, on that account, graded single until a statement or balance confirms it.
            acc_ = _self_bank(accounts, x["account"])
            x.update(role="disbursal_only", user_direction="credit", direction="credit", institution_from=x.get("institution"),
                     institution=acc_["institution"], account_type="bank_account", party=x.get("institution") or x.get("sender"),
                     how="lender disbursal notice to the holder's account; no matching bank credit row")
        else:
            x["role"] = "notice_unlinked"  # kept for N7/N8 (who was paid, which loan), not a cash-flow row
    ledger = [x for x in items if x["row_id"] not in dropped and x["role"] in ("bank", "card", "receipt_only", "disbursal_only")]
    notices = [x for x in items if x["row_id"] not in dropped and x["role"] == "notice_unlinked"]
    return ledger, notices, dropped


def chain(acc_key, ledger, balances):
    """Intervals between stated balances on one account. SMS arrive out of posting order (a NEFT credit's SMS can come
    after a UPI credit whose balance already includes it), so the sequence is rebuilt from the balances: within 6 hours,
    the next item is the one whose stated balance equals the running balance plus its own amount (balance alerts move
    the same way, with no amount). Items moved are counted as `reordered`."""
    rows = [x for x in ledger if x.get("account") and akey(x.get("institution"), x["account"]) == acc_key]
    alerts = [b for b in balances if akey(b["institution"], b["account"]) == acc_key and not b["with_movement"]]
    seq = [dict(kind="row", ts=x["ts"], id=x["row_id"], msg=x["msg_id"], signed=(x["amount"] if x["direction"] == "credit" else -x["amount"]),
                bal=x.get("balance_after"), row=x) for x in rows]
    seq += [dict(kind="alert", ts=b["ts"], id=b["msg_id"], msg=b["msg_id"], signed=0.0, bal=b["value"], row=None) for b in alerts]
    seq.sort(key=lambda e: (e["ts"], e["msg"]))
    out, pending, B = [], seq[:], None
    while pending:
        head = pending[0]
        pick = head
        if B is not None and not (head["bal"] is not None and abs(B + head["signed"] - head["bal"]) < 0.01):
            t0_ = datetime.fromisoformat(head["ts"])
            for e in pending[1:]:
                if datetime.fromisoformat(e["ts"]) - t0_ > timedelta(hours=6):
                    break
                if e["bal"] is not None and abs(B + e["signed"] - e["bal"]) < 0.01:
                    pick = e
                    break
        if pick is not head:
            pick["reordered"] = True
        out.append(pick)
        pending.remove(pick)
        B = pick["bal"] if pick["bal"] is not None else (B + pick["signed"] if B is not None else None)
    res, prev, inside = [], None, []
    for e in out:
        if e["bal"] is None:
            inside.append(e)
            continue
        if prev is not None:
            mv = inside + ([e] if e["kind"] == "row" else [])
            cin = round(sum(m["signed"] for m in mv if m["signed"] > 0), 2)
            cout = round(-sum(m["signed"] for m in mv if m["signed"] < 0), 2)
            exp = round(prev["bal"] + cin - cout, 2)
            gap = round(e["bal"] - exp, 2)
            res.append(dict(account=acc_key, from_ts=prev["ts"], to_ts=e["ts"], from_msg=prev["msg"], to_msg=e["msg"], opening=prev["bal"],
                            read_in=cin, read_out=cout, expected=exp, closing=e["bal"], gap=gap,
                            rows=[m["id"] for m in mv if m["kind"] == "row"], reordered=any(m.get("reordered") for m in mv + [prev]),
                            status="exact" if abs(gap) < 0.01 else "gap"))
        prev, inside = e, []
    return res


def reconcile(accounts, ledger, balances):
    rec = []
    for k in accounts:
        rec += chain(k, ledger, balances)
    return rec


def _assign_accounts(R, ledger, accounts, balances):
    """Accounts for bank rows that state none: by evidence, then by balance fit. Returns the reconciliation and the
    rows assigned each way."""
    rec = reconcile(accounts, ledger, balances)
    # account by evidence first (a message naming the account outranks an amount that happens to fit), for bank rows without an account:
    #  (1) named: another message names the counterparty, this bank and one of the user's accounts at it (a lender's
    #      'keep funds in BANK OF INDIA a/c 2663' reminder); exactly one account must be named
    #  (2) elimination: of the holder's accounts at this bank, drop those whose balance is unchanged across the row's time
    #      (an exact interval with no rows spans it); exactly one must remain
    ALLTXT = [m for m in (json.loads(l) for l in open(os.path.join(R, "n3", "messages.jsonl")))]
    by_evidence = []
    for x in [x for x in ledger if not x.get("account") and x.get("institution") and x["role"] == "bank"]:
        mine = [a for a in accounts.values() if a["institution"] == x["institution"] and a["owner"] == "SELF"]
        if not mine:
            continue
        inst_word = re.escape(x["institution"].upper())
        pw = [w for w in re.findall(r"[a-z]{4,}", (x.get("party") or "").lower()) if w not in ("bank", "finance", "limited", "india", "private")]
        named = collections.defaultdict(list)
        if pw:
            for m in ALLTXT:
                t = m.get("text") or ""
                if pw[0] in t.lower() and re.search(inst_word, t.upper()):
                    for a in mine:
                        if re.search(r"(?<!\d)" + a["last4"] + r"(?!\d)", t):
                            named[a["key"]].append(m["msg_id"])
        if len(named) == 1:
            k, ev = next(iter(named.items()))
            x["account"], x["account_how"] = accounts[k]["last4"], f"evidence: a message naming {pw[0]} and this account ({', '.join(ev[:3])})"
            by_evidence.append(x["row_id"])
            continue
        chained = [a for a in accounts.values() if a["institution"] == x["institution"] and any(g["account"] == a["key"] for g in rec)]
        live = [a for a in chained if not any(g["status"] == "exact" and not g["rows"] and g["from_ts"] < x["ts"] <= g["to_ts"] for g in rec if g["account"] == a["key"])]
        # a card credit of the same amount within a day says this debit paid a card bill; the holder pays from own accounts
        card_paid = [c for c in ledger if c["role"] == "card" and c["direction"] == "credit" and abs(c["amount"] - x["amount"]) < 0.5
                     and abs((datetime.fromisoformat(c["ts"]) - datetime.fromisoformat(x["ts"])).total_seconds()) <= 86400]
        if card_paid and x["direction"] == "debit":
            # the holder's accounts here whose balance interval across this time has an unexplained fall at least this large
            absorb = [a for a in accounts.values() if a["institution"] == x["institution"] and a["owner"] == "SELF"
                      and any(g["account"] == a["key"] and g["status"] == "gap" and g["from_ts"] < x["ts"] <= g["to_ts"]
                              and g["gap"] <= -x["amount"] + 0.01 for g in rec)]
            if len(absorb) == 1:
                x["account"] = absorb[0]["last4"]
                x["account_how"] = (f"evidence: card payment of the same amount ({card_paid[0]['row_id']}); the only holder account here "
                                    "whose balance fell by at least this much, unexplained, across this time")
                x["paid_card_row"] = card_paid[0]["row_id"]
                by_evidence.append(x["row_id"])
                continue
        if len(live) == 1 and len(chained) > 1 and live[0]["owner"] == "SELF":
            x["account"], x["account_how"] = live[0]["last4"], "elimination: the holder's other accounts at this bank show no change across this time"
            by_evidence.append(x["row_id"])
    if by_evidence:
        rec = reconcile(accounts, ledger, balances)
    # balance-fit: rows of the same bank with no account that exactly close one gap
    assigned = []
    for x in [x for x in ledger if not x.get("account")]:
        sign = 1 if x["direction"] == "credit" else -1
        fits = [g for g in rec if g["status"] == "gap" and (g["account"].split("|")[0] == x.get("institution") or (x.get("role") == "receipt_only" and not x.get("institution")))
                and g["from_ts"] < x["ts"] <= g["to_ts"] and abs(g["gap"] - sign * x["amount"]) < 0.01
                and (x.get("institution") or accounts[g["account"]]["owner"] == "SELF")]
        if len(fits) == 1:
            x["institution"] = x.get("institution") or fits[0]["account"].split("|")[0]
            x["account"] = fits[0]["account"].split("|")[1]
            x["account_how"] = "balance fit (account not stated; amount closes the gap exactly)"
            assigned.append(x["row_id"])
    if assigned or by_evidence:
        rec = reconcile(accounts, ledger, balances)
    return rec, by_evidence, assigned


def _classify_gaps(rec, ledger, accounts):
    """Classify gaps, then mark cancelling pairs. Returns the intervals by account."""
    by_acc = collections.defaultdict(list)
    for g in rec:
        by_acc[g["account"]].append(g)
    for acc_k, gs in by_acc.items():
        for i, g in enumerate(gs):
            if g["status"] == "exact" or g.get("class"):
                continue
            nxt = gs[i + 1] if i + 1 < len(gs) else None
            amts = [x["amount"] for x in ledger if x["row_id"] in g["rows"]]
            if nxt and nxt["status"] == "gap" and abs(g["gap"] + nxt["gap"]) < 0.01:
                g["class"] = nxt["class"] = "ordering_artefact"
            elif any(abs(abs(g["gap"]) - 2 * a) < 0.01 or abs(abs(g["gap"]) - a) < 0.01 for a in amts):
                g["class"] = "copy_or_sign"
            else:
                other = [h for k2, hs in by_acc.items() if k2 != acc_k and accounts[k2]["owner"] == accounts[acc_k]["owner"] for h in hs
                         if h["status"] == "gap" and abs(h["gap"] + g["gap"]) < 0.01
                         and abs((datetime.fromisoformat(h["to_ts"]) - datetime.fromisoformat(g["to_ts"])).total_seconds()) < 86400 * 2]
                mirror = [x for x in ledger if x.get("account") and akey(x.get("institution"), x["account"]) != acc_k
                          and akey(x.get("institution"), x["account"]) in accounts and accounts[akey(x.get("institution"), x["account"])]["owner"] == accounts[acc_k]["owner"]
                          and accounts[acc_k]["owner"] != "unknown" and abs(x["amount"] - abs(g["gap"])) < 0.01
                          and x["direction"] == ("debit" if g["gap"] > 0 else "credit") and not x.get("party")
                          and abs((datetime.fromisoformat(x["ts"]) - datetime.fromisoformat(g["to_ts"])).total_seconds()) < 86400]
                if other:
                    g["class"] = "own_transfer_one_side_missing"
                elif len(mirror) == 1:  # the other leg is a read row on another own account: infer this leg, never count it as income
                    g["class"] = "own_transfer_inferred"
                    g["inferred_from"] = mirror[0]["row_id"]
                elif abs(g["gap"]) <= 600 and datetime.fromisoformat(g["to_ts"]).day in (1, 2, 28, 29, 30, 31):
                    g["class"] = "bank_posting_no_sms"
                else:
                    g["class"] = "missing_messages_in" if g["gap"] > 0 else "missing_messages_out"
    # cancelling pairs: on one account, an unexplained +X and an unexplained -X within 31 days that are not adjacent (money out and
    # back, e.g. a shuffle between own accounts whose messages are missing). Net zero; kept visible, class says so, cause not stated.
    for acc_k, gs in by_acc.items():
        open_ = [g for g in gs if g.get("class") in ("missing_messages_in", "missing_messages_out")]
        for i, g in enumerate(open_):
            if g.get("class") == "cancelling_pair":
                continue
            for h in open_[i + 1:]:
                if h.get("class") == "cancelling_pair" or abs(g["gap"] + h["gap"]) >= 0.01:
                    continue
                if (datetime.fromisoformat(h["to_ts"]) - datetime.fromisoformat(g["to_ts"])).days > 31:
                    break
                g["class"] = h["class"] = "cancelling_pair"
                g["pair_with"], h["pair_with"] = h["to_msg"], g["to_msg"]
                break
    return by_acc


def _unexplained(rec, ledger):
    """Unexplained rows (principle 9); an inferred own-transfer leg becomes a ledger row graded `inferred` instead."""
    unexpl, inferred = [], []
    for g in rec:
        if g.get("class") == "own_transfer_inferred":
            m_ = next(x for x in ledger if x["row_id"] == g["inferred_from"])
            inferred.append(dict(row_id=f"I{len(inferred) + 1:05d}", msg_id=None, ts=g["to_ts"], sender=None, institution=g["account"].split("|")[0],
                                 account=g["account"].split("|")[1], direction="credit" if g["gap"] > 0 else "debit", amount=abs(g["gap"]),
                                 status="completed", grade="inferred", own_transfer=True, pair_of=m_["row_id"],
                                 how="balance gap equals a read debit/credit on another own account within a day", merged_from=[]))
            m_["own_transfer"], m_["pair_of"] = True, inferred[-1]["row_id"]
            g["status"] = "closed_by_inferred_row"
            continue
        if g["status"] == "gap":
            unexpl.append(dict(row_id=f"U{len(unexpl) + 1:05d}", kind="unexplained", account=g["account"].split("|")[1],
                               institution=g["account"].split("|")[0], from_ts=g["from_ts"], to_ts=g["to_ts"], amount=g["gap"],
                               gap_class=g["class"], status="open", evidence=[g["from_msg"], g["to_msg"]]))
    return unexpl, inferred


def _balance_check(rec, ledger):
    """Per-row balance check (kept apart from the grade): exact when the row sits in an interval that closes exactly."""
    in_exact = {rid for g in rec if g["status"] == "exact" for rid in g["rows"]}
    in_gap = {rid for g in rec if g["status"] != "exact" for rid in g["rows"]}
    for x in ledger:
        x["balance_check"] = "exact" if x["row_id"] in in_exact else ("in_gap_interval" if x["row_id"] in in_gap else "no_balance_chain")


def _statements(R, ledger, accounts, unexpl):
    # statements (N6) are the authority for their period: a ledger row matching a statement line (same account; same reference,
    # or same amount and direction within a day) is `proven`. Statement lines with no SMS row are kept as statement_only (they are
    # the 'missing messages' of their period); they do not enter the SMS balance chains here.
    stp = os.path.join(R, "n6", "statement_txns.jsonl")
    stmt_only, proven_n = [], 0
    if os.path.exists(stp):
        ST = [json.loads(l) for l in open(stp)]
        used = set()
        for x in ledger:
            if not x.get("account"):
                continue
            xd = datetime.fromisoformat(x["ts"]).date()
            refs = {re.sub(r"\W", "", str(v)).upper().lstrip("0") for v in x["refs"].values() if v}
            best = None
            for k, t in enumerate(ST):
                sa = str(t.get("account_last4") or "")
                # one account, two masks: an SMS 'X911' is the statement's '2911'
                if k in used or not (sa == x["account"] or (len(str(x["account"])) == 3 and sa.endswith(str(x["account"])))) \
                        or t.get("direction") not in (x["direction"], None) or abs(t["amount"] - x["amount"]) > 0.01:
                    continue
                td = datetime.strptime(t["date_iso"], "%Y-%m-%d").date() if t.get("date_iso") else sdate(t["date"])
                ref_hit = bool(t.get("ref")) and re.sub(r"\W", "", str(t["ref"])).upper().lstrip("0") in refs
                # value date vs posting date: a reference match may be up to 3 days apart; amount alone needs the same or next day
                if td is None or abs((td - xd).days) > (3 if ref_hit else 1):
                    continue
                if ref_hit:
                    best = (k, "reference match")
                    break
                if best is None:
                    best = (k, "same account, amount and direction within a day")
            if best:
                used.add(best[0])
                t = ST[best[0]]
                x["grade"], x["proven_by"] = "proven", f"statement {t['doc_id']} line {t['line']} ({t['date']} {t['amount']}): {best[1]}"
                if not x.get("party"):  # the bank's SMS named no counterparty; its statement line usually does
                    np_ = narration_party(t.get("narration") or "")
                    if np_:
                        x["party"], x["party_from"] = np_, f"statement {t['doc_id']} line {t['line']}"
                x["narration"] = (t.get("narration") or "")[:160]  # kept for N7: payout handles and charge wording live here
                proven_n += 1
        stmt_only = [t for k, t in enumerate(ST) if k not in used]
        # a statement line with no SMS row, dated inside the time this phone was getting that account's messages, is a real money
        # movement whose message never came (or was never sent: AMB charges, GST on charges). It enters the ledger graded
        # `statement` so it counts in spending and cash flow; lines outside that time stay statement history only.
        span = collections.defaultdict(list)
        for x in ledger:
            if x.get("account"):
                span[x["account"]].append(x["ts"][:10])
        inst_of = {x["account"]: x.get("institution") for x in ledger if x.get("account")}
        # the holder's own account (N3 tied it to SELF from a statement or another document): its statement is the authority for
        # the whole statement period, so every line enters, not only those inside the SMS window
        self_st = {a["last4"] for a in accounts.values() if a["owner"] == "SELF" and a["owner_how"] == "document (N3)"}
        for a in accounts.values():
            if a["owner"] == "SELF":
                inst_of.setdefault(a["last4"], a["institution"])
        n_st = 0
        for t in stmt_only:
            a_ = t.get("account_last4")
            if t.get("direction_how") or t.get("chain") == "break":
                continue  # direction guessed from the column, or the balance chain broke here: not proven money
            if not t.get("date_iso") or not t.get("direction"):
                continue
            if a_ not in self_st and (a_ not in span or not (min(span[a_]) <= t["date_iso"] <= max(span[a_]))):
                continue
            nar = (t.get("narration") or "")[:160]
            party = narration_party(nar)
            if t["direction"] == "debit" and re.search(r"(?i)\b(?:amb|mab|min(?:imum)?\s*bal)\w*_?charge|\bchrg|\bcharges?\b|\b[cs]gst\b|\bsms\s*(?:alert|chg)", nar):
                party = "bank charge: " + re.sub(r"\s+", " ", re.sub(r"\d{1,2}:\d{2}|\d", "", nar)).strip()[:40]
            n_st += 1
            ledger.append(dict(row_id=f"S{n_st:05d}", kind="transaction", msg_id=None, ts=t["date_iso"] + "T12:00:00", institution=inst_of.get(a_),
                               sender=None, sender_type="bank", account_type="bank_account", account=a_, direction=t["direction"],
                               user_direction=t["direction"], status="success", payment_mode=narration_mode(nar), refs={"ref_unknown": t.get("ref")} if t.get("ref") else {},
                               party=party, party_from=f"statement {t['doc_id']} line {t['line']}" if party else None, narration=nar,
                               amount=t["amount"], balance_after=t.get("balance"), role="bank", whose="SELF", grade="statement",
                               proven_by=f"statement {t['doc_id']} line {t['line']} (no SMS for this line)", balance_check="statement"))
            t["entered_ledger"] = True
        # a balance gap the statement explains is no longer unexplained: its lines are now ledger rows, and leaving the gap too would
        # count the same money twice (once read, once unexplained). Closed when the lines inside the gap sum to it; reduced when the
        # lines strictly inside it explain part of it in the same direction.
        s_rows = [x for x in ledger if str(x.get("row_id", "")).startswith("S")]
        for u in unexpl:
            inside = [x for x in s_rows if x["account"] == u["account"] and u["from_ts"][:10] <= x["ts"][:10] <= u["to_ts"][:10]]
            signed = round(sum(x["amount"] if x["direction"] == "credit" else -x["amount"] for x in inside), 2)
            if inside and abs(signed - u["amount"]) < 1:
                u["status"], u["closed_by"] = "closed_by_statement", [x["row_id"] for x in inside]
                continue
            strict = [x for x in inside if u["from_ts"][:10] < x["ts"][:10] < u["to_ts"][:10]]
            ss = round(sum(x["amount"] if x["direction"] == "credit" else -x["amount"] for x in strict), 2)
            if strict and ss * u["amount"] > 0 and abs(ss) < abs(u["amount"]):
                u["explained_by_statement"], u["amount"] = dict(rows=[x["row_id"] for x in strict], amount=ss), round(u["amount"] - ss, 2)
        unexpl = [u for u in unexpl if u["status"] != "closed_by_statement"]
    return stmt_only, proven_n, unexpl


def _card_statements(R, ledger):
    # card statements (N6 LLM extraction, transaction lines that passed their own totals check) prove card rows, and the
    # card's "payment received" lines prove the bank debits that paid the bill (same amount, within 2 days)
    dfp = os.path.join(R, "n6", "doc_facts.json")
    card_proven, card_purchases_in_sms, card_only = 0, 0, []
    if os.path.exists(dfp):
        CL = []
        for dd in json.load(open(dfp)).values():
            f_ = dd.get("fields") or {}
            if dd.get("kind") == "card_statement" and str(f_.get("transactions_check", "")) == "pass":
                for i_, t_ in enumerate(f_.get("transactions") or []):
                    try:
                        am_ = float(str(t_.get("amount")).replace(",", ""))
                    except (TypeError, ValueError):
                        continue
                    CL.append(dict(doc=dd["doc_id"], card=str(f_.get("card_last4") or "")[-4:], i=i_ + 1, date=_cd(t_.get("date")), amount=am_,
                                   cr=str(t_.get("cr_dr", "")).upper().startswith("CR"), desc=str(t_.get("description") or "")))
        used_c = set()
        for x in ledger:
            if x["grade"] in ("proven", "inferred"):
                continue
            xd = datetime.fromisoformat(x["ts"]).date()
            for k_, c_ in enumerate(CL):
                if k_ in used_c or c_["date"] is None or abs((c_["date"] - xd).days) > 2 or abs(c_["amount"] - x["amount"]) > 0.01:
                    continue
                on_card = x["role"] == "card" and x.get("account") == c_["card"] and c_["cr"] == (x["direction"] == "credit")
                pays_card = x["role"] == "bank" and x["direction"] == "debit" and c_["cr"] and (x.get("paid_card_row") or re.search(r"card|cred", str(x.get("party") or ""), re.I))
                if on_card or pays_card:
                    used_c.add(k_)
                    x["grade"], x["proven_by"] = "proven", f"card statement {c_['doc']} ..{c_['card']} line {c_['i']} ({c_['date']} {c_['amount']})" + (" payment received" if pays_card else "")
                    card_proven += 1
                    card_purchases_in_sms += int(on_card and x["direction"] == "debit")
                    break
        # card statement purchase lines no SMS row explains (in the SMS window): spending seen only in statements.
        # EMI conversions, amortisation, interest, GST and payments are not purchases.
        w_lo = min(datetime.fromisoformat(x["ts"]).date() for x in ledger) if ledger else None
        w_hi = max(datetime.fromisoformat(x["ts"]).date() for x in ledger) if ledger else None
        card_only = [dict(doc=c_["doc"], card=c_["card"], date=str(c_["date"]), amount=c_["amount"], description=c_["desc"][:40])
                     for k_, c_ in enumerate(CL) if k_ not in used_c and not c_["cr"] and c_["date"] and w_lo <= c_["date"] <= w_hi
                     and not re.search(r"amorti|emi conv|principal|interest|\b[cis]?gst\b|payment|instal", c_["desc"], re.I)]
    return card_proven, card_purchases_in_sms, card_only


def _final_grade(ledger):
    # final grade (reference v1.3 scale, agreed 1 Dec): proven (statement line, N6) > balance-verified (the row's interval
    # closes exactly) > corroborated (2+ messages) > single; inferred legs stay inferred
    for x in ledger:
        if x["grade"] in ("inferred", "conflict", "proven"):
            continue
        if x["balance_check"] == "exact":
            x["grade"] = "balance-verified"


def _account_summaries(accounts, balances, by_acc, ledger, assigned):
    for k, acc in accounts.items():
        pts = sorted([b for b in balances if akey(b["institution"], b["account"]) == k], key=lambda b: b["ts"])
        gs = by_acc.get(k, [])
        acc["types"] = dict(acc["types"])
        acc["rows"] = sum(1 for x in ledger if x.get("account") and akey(x.get("institution"), x["account"]) == k)
        acc["balances"] = len(pts)
        acc["verifiable"] = bool(pts)
        if pts:
            acc.update(first_balance=pts[0]["value"], first_balance_at=pts[0]["ts"][:16], last_balance=pts[-1]["value"], last_balance_at=pts[-1]["ts"][:16])
        if gs:
            ex = sum(1 for g in gs if g["status"] == "exact")
            flow = sum(g["read_in"] + g["read_out"] for g in gs)
            absg = sum(abs(g["gap"]) for g in gs if g["status"] == "gap")
            acc["intervals_closed_by_inferred_row"] = sum(1 for g in gs if g["status"] == "closed_by_inferred_row")
            acc.update(intervals=len(gs), intervals_exact=ex, explained_interval_rate=round(100 * ex / len(gs), 1),
                       unexplained_in=round(sum(g["gap"] for g in gs if g["status"] == "gap" and g["gap"] > 0), 2),
                       unexplained_out=round(sum(g["gap"] for g in gs if g["status"] == "gap" and g["gap"] < 0), 2),
                       share_of_movement_explained=round(100 * flow / (flow + absg), 1) if flow + absg else None,
                       gaps_by_class=dict(collections.Counter(g["class"] for g in gs if g["status"] == "gap")),
                       rows_assigned_by_balance_fit=sum(1 for x in ledger if x["row_id"] in assigned and akey(x.get("institution"), x["account"]) == k))


def dump(O, name, rows):
    with open(os.path.join(O, name), "w") as fh:
        for x in rows:
            fh.write(json.dumps(x, ensure_ascii=False, default=str) + "\n")


def run(ctx: NodeContext) -> None:
    """Entry point. ctx.run_dir is relative to the working directory (the runner chdirs there)."""
    R = ctx.run_dir
    O = os.path.join(R, "n5")
    os.makedirs(O, exist_ok=True)
    t0 = time.time()
    L = [json.loads(l) for l in open(os.path.join(R, "n4", "labelled_messages.jsonl"))]
    TPL = _load_templates(R)
    OWNER = _load_owners(R)
    TXT = {m["msg_id"]: m.get("text") or "" for m in (json.loads(l) for l in open(os.path.join(R, "n3", "messages.jsonl")))}
    items, events, balances = _parse(L, TPL, TXT)
    _canonicalise(items, balances)
    accounts = _accounts_registry(R, items, balances, OWNER, TXT)
    _roles(items)
    ledger, notices, dropped = _fold(items, accounts, TXT)
    rec, by_evidence, assigned = _assign_accounts(R, ledger, accounts, balances)
    by_acc = _classify_gaps(rec, ledger, accounts)
    unexpl, inferred = _unexplained(rec, ledger)
    _balance_check(rec, ledger)
    stmt_only, proven_n, unexpl = _statements(R, ledger, accounts, unexpl)
    card_proven, card_purchases_in_sms, card_only = _card_statements(R, ledger)
    _final_grade(ledger)
    _account_summaries(accounts, balances, by_acc, ledger, assigned)

    # ---------- write
    dump(O, "ledger.jsonl", sorted(ledger + inferred, key=lambda x: x["ts"]) + unexpl)
    dump(O, "events.jsonl", sorted(events + [dict(x, kind="counterpart_notice_unlinked") for x in notices], key=lambda x: x["ts"]))
    dump(O, "balances.jsonl", balances)
    dump(O, "statement_only.jsonl", stmt_only)
    dump(O, "reconciliation.jsonl", rec)
    json.dump(accounts, open(os.path.join(O, "accounts.json"), "w"), indent=1, default=str)
    summ = dict(
        money_fact_messages=sum(1 for r in L if r["kind"] == "sms" and r["message_class"] == "fact" and r.get("facts") and r["money_like"]),
        rows_parsed=len(items), merged_into_another=len(dropped), ledger_rows=len(ledger), notices_unlinked=len(notices),
        merge_rules=dict(collections.Counter(r_ for x in items for r_ in x.get("merge_rules", []))),
        ref_collisions=sum(1 for x in items if x.get("ref_collision")),
        grades=dict(collections.Counter(x["grade"] for x in ledger + inferred)),
        grades_by_month={m_: dict(collections.Counter(x["grade"] for x in ledger + inferred if x["ts"][:7] == m_)) for m_ in sorted({x["ts"][:7] for x in ledger})},
        balance_check=dict(collections.Counter(x["balance_check"] for x in ledger)), events=dict(collections.Counter(e["kind"] for e in events)),
        balances=len(balances), accounts=len(accounts), rows_assigned_by_balance_fit=len(assigned), rows_assigned_by_evidence=len(by_evidence), receipt_only_rows=sum(1 for x in ledger if x['role']=='receipt_only'),
        rows_without_account=sum(1 for x in ledger if not x.get("account")),
        intervals=len(rec), intervals_exact=sum(1 for g in rec if g["status"] == "exact"),
        intervals_with_reordering=sum(1 for g in rec if g.get("reordered")),
        inferred_rows=len(inferred), unexplained_rows=len(unexpl), proven_by_statement=proven_n, proven_by_card_statement=card_proven, card_purchases_in_sms=card_purchases_in_sms,
        card_statement_only_purchases=dict(lines=card_only, total=round(sum(c["amount"] for c in card_only), 2)),
        statement_lines_without_sms=len(stmt_only), unexplained_by_class=dict(collections.Counter(u["gap_class"] for u in unexpl)))
    json.dump(summ, open(os.path.join(O, "summary.json"), "w"), indent=1)
    json.dump(dict(node="N5", secs=round(time.time() - t0, 1), **summ), open(os.path.join(O, "n5_log.json"), "w"), indent=1)
    print(json.dumps(summ, indent=1))
    for k, a in sorted(accounts.items(), key=lambda kv: -kv[1]["rows"]):
        print(k, a["owner"], a["types"], "rows", a["rows"], "bal", a["balances"], {x: a.get(x) for x in ("first_balance", "last_balance", "intervals", "intervals_exact", "unexplained_in", "unexplained_out", "share_of_movement_explained", "gaps_by_class")})
