"""N7 counterparties node: the identification ladder for every ledger row (categories and counterparties).

run(ctx) does the code steps and writes the LLM queue; with ctx.llm it also asks the LLM for queued business names.
Reads  n5/ledger.jsonl, n8/bureau.json, n3/identity_summary.json + _private/identity.json, the sender registry,
       data/smart-human/registry/merchants_v0.jsonl (shared: businesses only)
Writes n7/ledger_categorised.jsonl (row_id, role, group, category, nature, counterparty (people as P-codes), step, evidence),
       n7/coverage.json, n7/llm_queue.json, n7/n7_log.json; appends answers to the merchant registry
Ladder (decision N7, principle 5): 1 code (structure rules, bureau lenders and EMIs, identity, the merchant registry)
-> 3 LLM for business names only (picks from the taxonomy or says unknown; code checks the category is in the list)
-> 6 unknown, counted honestly. People stop at "person": never identified by LLM or web (N7.7); their names stay private.
Step 2 (other sources) is already in N5: merchant and lender notices merged into the bank row.
"""
import collections
import json
import os
import re
import time
from datetime import datetime

from smart_human.llm import client as llm
from smart_human.llm import names as llm_names  # no network; name vetting shared with the LLM step
from smart_human.llm import runlog
from smart_human.pipeline.context import NodeContext


TAX = {  # group -> {category: nature}; taxonomy v1 (23 Nov)
    "Food": {"groceries (kirana)": "essential", "groceries (online, quick commerce)": "essential", "food delivery": "discretionary", "dining out": "discretionary", "cafés and snacks": "discretionary", "milk and dairy delivery": "essential"},
    "Home": {"rent": "essential", "society maintenance": "essential", "electricity": "essential", "water": "essential", "piped gas": "essential", "LPG cylinder": "essential", "broadband": "essential", "DTH / cable": "essential", "domestic help wages": "essential", "home repairs and services": "essential", "furniture and appliances": "discretionary"},
    "Phone and digital": {"mobile recharge or postpaid": "essential", "OTT and streaming": "discretionary", "apps and software subscriptions": "discretionary", "cloud storage": "discretionary", "online gaming purchases": "discretionary"},
    "Transport": {"fuel": "essential", "cab and auto": "essential", "public transport": "essential", "FASTag and toll": "essential", "parking": "discretionary", "vehicle service and repairs": "discretionary", "vehicle purchase or down payment": "discretionary"},
    "Travel": {"flights": "discretionary", "trains (long distance)": "discretionary", "intercity bus": "discretionary", "hotels and stays": "discretionary", "travel packages": "discretionary", "visas and travel fees": "discretionary"},
    "Health": {"doctor and clinic": "essential", "hospital": "essential", "pharmacy": "essential", "diagnostics and labs": "essential", "dental and eye care": "essential", "health devices": "essential"},
    "Education": {"school fees": "essential", "college fees": "essential", "coaching and tuition": "essential", "exam and application fees": "essential", "books and stationery": "essential", "online courses": "essential"},
    "Shopping and personal": {"clothing and footwear": "discretionary", "electronics": "discretionary", "personal care and salon": "discretionary", "gym and fitness": "discretionary", "gifts": "discretionary", "kids' items": "discretionary", "pets": "discretionary", "jewellery (ornaments)": "discretionary", "general shopping (online)": "discretionary"},
    "Family and social": {"transfers to family (support)": "transfer", "remittances home": "transfer", "weddings and ceremonies": "discretionary", "festivals and puja": "discretionary", "religious offerings and temple donations": "discretionary", "community and caste-association contributions": "discretionary", "charity and NGO donations": "discretionary"},
    "Debt": {"personal loan EMI": "obligation", "short-term / app loan repayment": "obligation", "gold loan interest or repayment": "obligation", "home loan EMI": "obligation", "vehicle loan EMI": "obligation", "education loan EMI": "obligation", "consumer durable EMI": "obligation", "BNPL / pay-later repayment": "obligation", "credit card bill payment": "transfer", "loan fees and charges": "obligation", "overdue and penal charges": "obligation", "loan disbursal received": "transfer"},
    "Savings and investment": {"recurring deposit": "saving", "fixed deposit": "saving", "mutual fund / SIP": "saving", "stocks and broker": "saving", "digital gold": "saving", "physical gold purchase": "saving", "PPF / NPS / EPF voluntary": "saving", "chit fund contribution": "saving", "chit fund prize received": "saving", "insurance with savings": "saving", "crypto": "saving", "P2P lending": "saving"},
    "Insurance (protection)": {"life (term)": "obligation", "health": "obligation", "vehicle": "obligation", "PMJJBY / PMSBY": "obligation", "gadget and other": "obligation"},
    "Government and legal": {"income tax": "obligation", "property tax": "obligation", "traffic challans and fines": "obligation", "government fees (passport, licence, registry)": "obligation", "legal and court fees": "obligation", "GST paid (business)": "obligation"},
    "Bank and charges": {"bank charges (minimum balance, SMS, card)": "obligation", "ATM withdrawal (cash)": "transfer", "cash deposit": "transfer", "failed-transaction charges": "obligation", "interest paid (overdraft)": "obligation"},
    "Income": {"salary": "income", "wages (daily / weekly)": "income", "business settlements (UPI merchant, POS)": "income", "freelance and gig payouts": "income", "rent received": "income", "interest received": "income", "dividends": "income", "refunds and reversals": "transfer", "cashback and rewards": "transfer", "government benefits (DBT, PM-Kisan, LPG subsidy, scholarships)": "income", "pension": "income", "transfers from family": "income", "insurance claims": "income", "loan from a person": "transfer", "PF advance or withdrawal received": "transfer"},
    "Transfers": {"own accounts": "transfer", "wallet top-up": "transfer", "transfers to people (unknown purpose)": "transfer", "transfers from people (unknown purpose)": "transfer", "merchant payment (unknown what)": "transfer"},
    "Sensitive": {"betting and fantasy sports": "discretionary", "lottery": "discretionary", "alcohol": "discretionary", "tobacco and paan": "discretionary", "dating apps": "discretionary", "adult content": "discretionary"},
    "Unknown": {"unknown": "unknown"},
}
CAT2G = {c: (g, n) for g, cs in TAX.items() for c, n in cs.items()}


def _spec(m):
    """How specific a registry record is: reviewed beats unreviewed, a known role and category beat 'unknown'."""
    return ((m.get("status") != "unreviewed"), m.get("category") not in (None, "unknown"), m.get("role") not in (None, "unknown"))


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def canon(s):
    """One key for the spellings of one counterparty ('MR RAVI KUMAR' / 'ravikumar', 'ZEPTO MARKETPLACE PRIVATE LIMI' / 'zepto
    marketplace pvt ltd'): honorifics, legal suffixes (also cut by the bank), trailing references and punctuation dropped."""
    s = (s or "").lower()
    s = re.sub(r"^(?:mr|mrs|ms|m/s|shri|sri|smt|dr|kum)\.?\s+", "", s)
    s = re.sub(r"\b(?:pvt|private|priv\w*|ltd|limited|limi\w*|llp|inc|co|corp\w*|payments?)\b\.?", " ", s)
    s = re.sub(r"[\s\-]*\d+$", "", s)
    return norm(s)


LOANW = re.compile(r"fin|loan|credit|capital|lend|nbfc|\bemi\b|disb", re.I)
BUSINESS = re.compile(r"\b(ltd|limited|pvt|private|llp|inc|bank|finance|financ\w*|services?|store|stores|\w*mart|india|play|online|retail|ventures|industries|systems|labs|consult\w*|infra\w*|logistics|airlines?|airways|travels?|tours|entertainment|media|networks?|traders|enterprises|agency|agencies|hospital|hospitals|pharmacy|medical|medicals|clinic|restaurant|dhaba|hotel|cafe|caterings?|shop|centre|center|electronics|motors|petroleum|petrol|fuel|railways|irctc|infocomm|telecom|digital|marketplace|technologies|solutions|foods?|fresh|fruits|chicken|mutton|flowers|sons|tea|supermarket|house|matrimony|bhandar|kendra|emporium|collections?|works|palace|point|zone|hub|world|studio|academy|school|college|market|bazaar|club|pay|payments?|wallet|recharge|insurance|subsidy|utilities|pension|salary|arrear|govt|government|uidai|corporation|co)\b", re.I)
TYPEMAP = [(r"housing|property|home", "home loan EMI"), (r"car|auto|vehicle|two.?wheeler", "vehicle loan EMI"),
           (r"consumer", "consumer durable EMI"), (r"gold", "gold loan interest or repayment"), (r"education", "education loan EMI"),
           (r"personal", "personal loan EMI"), (r"credit card", "credit card bill payment")]
# generic business-word rules (code, reviewed by a person; no user-specific names). Checked before card wording and the
# LLM-built merchant registry, after identity and lenders.
KEYWORDS = [(r"indane|hp ?gas|bharat ?gas", "LPG cylinder"), (r"petrol|filling|fuel", "fuel"),
            (r"restaurant|dhaba|cater|tea (?:mart|stall|point)|tiffin|biryani|bakery|sweets", "dining out"),
            (r"pharma|medical|surgical|chemist|drug", "pharmacy"),
            (r"kirana|general store|provision|vegetable|fruits|chicken|mutton|super ?mar|mega ?mart|mixture", "groceries (kirana)"),
            (r"plywood|hardware|plumb|paints?\b|sanitary", "home repairs and services"),
            (r"temple|sansthan|devasthan|mandir|church|masjid|gurudwara", "religious offerings and temple donations"),
            (r"textile|garment|footwear|readymade", "clothing and footwear"),
            (r"\bjio\b|airtel|vodafone|\bvi\b|bsnl", "mobile recharge or postpaid"),
            (r"societ|apartment|residenc|welfare assoc|\brwa\b|maintenance", "society maintenance"),
            (r"school|vidyalay|vidyalaya|public school", "school fees"), (r"college|universit|institute of", "college fees"),
            (r"tuition|coaching|classes\b", "coaching and tuition")]
for _, c_ in KEYWORDS:
    assert c_ in CAT2G, c_
# payment aggregators that pay merchants in batches (legal names included: BharatPe is Resilient Innovations)
SETTLE = re.compile(r"paytm ?payments ?services|paytm pa$|^paytm$|bharatpe|resilient ?innovations|phonepe (?:pvt|private)|razorpay|cashfree|pine ?labs|mswipe|payu|easebuzz|innoviti", re.I)
# payout handles of aggregators in statement narrations (a merchant's QR collections paid out to the bank account)
PAYOUT = re.compile(r"bppayou|bharatpe|paytm[-.]?(?:payout|settle)|pytmsettl|phonepe[-.]?(?:payout|settle)|\b(?:upi|qr|pos|merchant|mer)\s*settle\w*", re.I)


def flat_narration(n):
    """A statement narration with the time/date the PDF printed inside a wrapped cell taken out and the wrap spaces closed
    ('NEFT/X1/Bh 10:02 05 Aug 26 aratPe/...' -> 'neft/x1/bharatpe/...'), for name tests only."""
    n = re.sub(r"\s*\b\d{1,2}:\d{2}(?::\d{2})?\s+\d{1,2}[ -][a-z]{3}[a-z]*[ -]\d{2,4}\b\s*", "", (n or "").lower())
    return re.sub(r"(?<=[a-z]) (?=[a-z])", "", n)


HONOR = re.compile(r"^(?:mr|mrs|ms|m/s|shri|sri|smt|dr|kum)\.?$", re.I)


def _toks(s):
    return [t for t in re.findall(r"[a-z]+", (s or "").lower()) if not HONOR.match(t)]


MERCHANT_VPA = re.compile(r"^(?:paytmqr|paytm-|q\d{5,}|bharatpe|bpe|gpay-|mab\.|ombk\.|pos|qr|merchant|vyapar|msw|euronet|ezetap|pinelabs|razorpay|rzp|payu|cf\.|cashfree|"
                          r"\w*store|\w*mart|\w*shop)|\.rzp$|\.payu$|@(?:hdfcbankmerchant|yesbankltd|axb|aubank|kmbl)$", re.I)


def parse_vpa(v):
    """What a UPI ID says by itself: ('person', None) for a phone-number ID, ('merchant', None) for a merchant QR or
    gateway handle, ('name', 'ravi sharma') for a dotted/underscored name, else (None, None) (opaque hash or one word)."""
    loc = v.split("@")[0].lower()
    if re.fullmatch(r"(?:\+?91)?[6-9]\d{9}(?:-\d)?", loc):
        return "person", None
    if MERCHANT_VPA.search(v):
        return "merchant", None
    if re.fullmatch(r"[a-z]{2,}(?:[._][a-z]{2,})+\d{0,4}", loc):
        return "name", re.sub(r"\d+$", "", re.sub(r"[._]", " ", loc))
    return None, None


class _Run:
    """One run of N7: the inputs it read, the lookups built from them, and the helpers that use them."""

    def __init__(self, run_dir, llm_on, model, merchants_path, registry_path):
        self.llm, self.model = llm_on, model
        self.merchants_path, self.registry_path = merchants_path, registry_path
        self.R, self.O = run_dir, os.path.join(run_dir, "n7")
        os.makedirs(self.O, exist_ok=True)
        self.t0 = time.time()

        self.ledger = [x for x in (json.loads(l) for l in open(os.path.join(self.R, "n5", "ledger.jsonl"))) if x.get("kind") != "unexplained"]
        self.bureau = json.load(open(os.path.join(self.R, "n8", "bureau.json")))
        idn = json.load(open(os.path.join(self.R, "_private", "identity.json")))
        self.people_names = {}
        for p in idn["people"]:
            for n in p.get("names_as_written") or {}:
                self.people_names[n] = p["code"]
        self.merchants = {}
        if os.path.exists(self.merchants_path):
            for l in open(self.merchants_path):
                m = json.loads(l)
                if not llm_names.sendable(m.get("name") or m.get("key") or ""):
                    continue  # rows written before the private-fragment check (narration pieces, VPAs, account digits)
                old = self.merchants.get(m["key"])
                if old is None or _spec(m) >= _spec(old):  # a later 'unknown' answer never overwrites a known one
                    self.merchants[m["key"]] = m
        self.REGT = {}
        for l in open(self.registry_path):
            r = json.loads(l)
            if r.get("institution"):
                self.REGT[r["institution"].lower()] = r.get("type")
        self._LW = set()
        for _inst, _t in self.REGT.items():
            if _t in ("lender", "lender_nbfc", "loan_app", "nbfc") and _inst:
                w_ = re.sub(r"[^a-z]", "", _inst.split()[0].lower())
                if len(w_) >= 4 and w_ not in ("bank", "india", "first", "state", "central", "credit", "the", "kotak", "axis", "hdfc", "icici", "idfc", "bajaj"):
                    self._LW.add(w_)
        # card bills: the issuers of the holder's cards (bureau) and the bills messaged (N5 bill events: total / minimum due)
        self.EVENTS = [json.loads(l) for l in open(os.path.join(self.R, "n5", "events.jsonl"))] if os.path.exists(os.path.join(self.R, "n5", "events.jsonl")) else []
        self.CARD_ISSUERS = {re.sub(r"[^a-z]", "", a["lender"].split()[0].lower()) for a in self.bureau["accounts"] if "card" in str(a.get("type")).lower() and a.get("lender")}
        self.BILLS = []
        for e in self.EVENTS:
            am = e.get("amounts") or {}
            if e.get("kind") == "bill" and (e.get("account_type") == "credit_card" or re.search(r"card|cred", str(e.get("institution")) + str(e.get("sender")), re.I)):
                for k_ in ("amt_total_due", "amt_minimum_due", "amt_outstanding"):
                    if am.get(k_):
                        self.BILLS.append((datetime.fromisoformat(e["ts"]).date(), float(am[k_])))
        self.lenders = collections.defaultdict(list)
        for acct in self.bureau["accounts"]:
            self.lenders[acct["lender"]].append(acct)
        self.pcodes = {}
        # the holder's accounts: every account N5 posted a row on, plus the accounts N3 tied to SELF
        self.OWN_ACCTS = {str(x["account"])[-4:] for x in self.ledger if x.get("account")}
        for p in idn["people"]:
            if p.get("code") == "SELF":
                self.OWN_ACCTS |= {str(v)[-4:] for v in (p.get("accounts") or []) if v}
        self.CANON_M = {}
        for k_, m_ in self.merchants.items():
            self.CANON_M.setdefault(canon(m_.get("name") or k_), m_)

    def lender_word(self, p_):
        """A credit whose payer's first word is a lender's (from the sender registry or the bureau): a loan disbursal."""
        w_ = re.sub(r"[^a-z]", "", (p_ or "").split()[0].lower()) if (p_ or "").split() else ""
        if not w_:
            return False
        # a full lender name is enough; a shared first word alone ('tata', 'aditya', 'hdfc') also needs loan wording in the payer,
        # else a salary from TATA CONSULTANCY or a UPI credit from ADITYA SHARMA becomes a loan disbursal
        pn = re.sub(r"[^a-z]", "", p_.lower())
        if any(len(re.sub(r"[^a-z]", "", ln.lower())) >= 8 and re.sub(r"[^a-z]", "", ln.lower()) in pn for ln in self.lenders):
            return True
        first = w_ in self._LW or any(w_ == re.sub(r"[^a-z]", "", ln.split()[0].lower()) for ln in self.lenders if ln.split())
        return first and bool(re.search(r"fin|loan|credit|capital|lend|nbfc|disb", p_, re.I))

    def disbursal(self, a_, ts_):
        """A credit that is a loan paid out: 85-100% of the sanctioned amount (fees deducted) of the bureau loans opened within
        3 days of it, one loan or several opened together (co-lending reports one loan as two lines). Returns the reason."""
        d_ = datetime.fromisoformat(ts_).date()
        near = []
        for acc_ in self.bureau["accounts"]:
            try:
                op = datetime.strptime(str(acc_.get("opened"))[:10], "%Y-%m-%d").date()
            except ValueError:
                continue
            if abs((op - d_).days) <= 3 and isinstance(acc_.get("sanctioned"), (int, float)) and "card" not in str(acc_.get("type")).lower():
                near.append(acc_)
        for grp in [[x_] for x_ in near] + ([near] if len(near) > 1 else []):
            tot = sum(x_["sanctioned"] for x_ in grp)
            if tot and 0.85 * tot <= a_ <= tot:
                return f"85-100% of bureau loan(s) {', '.join(x_['lender'] + ' XX' + x_['last4'] for x_ in grp)} sanctioned {tot:,.0f}, opened within 3 days"
        return None

    def card_bill(self, p_, a_, ts_):
        """A debit paying one of the holder's cards: the payee is a card issuer of a bureau card, or the amount equals
        (within Rs 1) a total or minimum due of a card bill messaged 0-35 days earlier. Returns the reason, or None."""
        w_ = re.sub(r"[^a-z]", "", (p_ or "").split()[0].lower()) if (p_ or "").split() else ""
        if w_ and w_ in self.CARD_ISSUERS and re.search(r"card|bank|cards", p_ or "", re.I):
            return "payee is the issuer of a bureau card"
        if p_ and not re.search(r"card|cred|bank|bill|bbps|cc\b|amex|onecard|slice|uni\b", p_, re.I):
            return None  # an amount equal to a bill due is not enough when the payee is a named person or shop
        d_ = datetime.fromisoformat(ts_).date()
        hit = next((b for b in self.BILLS if 0 <= (d_ - b[0]).days <= 35 and abs(b[1] - a_) <= 1), None)
        return f"amount equals a card bill due of {hit[0]}" if hit else None

    def lender_of(self, party, narration="", mode=""):
        """The bureau lender a payee is: a full-name prefix match; a squashed name in a mandate narration ('TP ACH BAJAJFIN' ->
        Bajaj Finance); or a shared first word only when the payee also has loan wording or the payment is a mandate (else
        'ADITYA KUMAR' is Aditya Birla Finance and 'BAJAJ ELECTRONICS' is Bajaj Finance)."""
        pn = norm(party)
        if len(pn) < 4:
            return None
        mand = mode in ("ach", "nach", "ecs") or bool(re.search(r"\b(?:n?ach|ecs)\b", (narration or "") + " " + party, re.I))
        loanish = mand or bool(LOANW.search(party))
        for name, accts in self.lenders.items():
            ln = norm(name)
            first = norm(name.split()[0]) if name.split() else ""
            is_bank = bool(re.search(r"\bbank\b", name, re.I))
            full = len(pn) >= 8 and (ln.startswith(pn[:12]) or pn.startswith(ln[:10]))
            if full and (not is_bank or loanish):  # a UPI to 'HDFC BANK' is not by itself a loan repayment
                return name
            if mand and any(len(t) >= 6 and ln.startswith(t) for t in re.findall(r"[a-z]{6,}", party.lower())):
                return name
            if len(first) >= 5 and pn.startswith(first) and loanish and not is_bank:
                return name
        return None

    def emi_category(self, lender, amount, direction):
        if direction == "credit":
            return "loan disbursal received"
        accts = self.lenders[lender]
        hit = [x for x in accts if isinstance(x.get("emi"), (int, float)) and abs(x["emi"] - amount) < 1]
        pool = hit or [x for x in accts if str(x["status"]).lower() == "active"] or accts
        t = " ".join(str(x["type"]).lower() for x in pool[:1])
        return next((c for rx, c in TYPEMAP if re.search(rx, t)), "personal loan EMI"), (hit[0] if hit else None)

    def person_code(self, party):
        """A known person (N3) whose name the payee is: every payee token is one of the name's tokens or its initial, in any order
        ('RAVI K SHARMA', 'SHARMA RAVI KUMAR' for Ravi Kumar Sharma), with two tokens or one full token of 5+ letters; a joined
        name ('ravikumarsharma') matches exactly. A short single-token alias never matches inside other names ('Ram' / 'SRIRAM')."""
        pt = _toks(party)
        if not pt:
            return None
        for n, code in self.people_names.items():
            nt = _toks(n)
            if not nt or (len(nt) == 1 and len(nt[0]) < 5):
                continue
            if norm(party) == norm(n):
                return code
            # each payee token is a name token, its initial, or (last token, 3+ letters) a cut-off name token; and each name token
            # is shown in the payee, so 'RAVI KUMAR' is not 'Ravi Kumar Sharma' (another Ravi Kumar is common)
            def cov(t, i):
                return t in nt or (len(t) == 1 and any(x.startswith(t) for x in nt)) or (i == len(pt) - 1 and len(t) >= 3 and any(x.startswith(t) for x in nt))
            full = [t for t in pt if t in nt]
            if all(cov(t, i) for i, t in enumerate(pt)) and all(any(t == x or x.startswith(t) or t.startswith(x) for x in pt) for t in nt) \
                    and (len(full) >= 2 or (full and len(full[0]) >= 5 and len(nt) == 1)):
                return code
        return None

    def pcode(self, name):
        k = canon(name)
        if k not in self.pcodes:
            self.pcodes[k] = f"P{len(self.pcodes) + 1:02d}"
        return self.pcodes[k]

    def merchant_rec(self, party):
        """The registry record for a payee: exact key, else the same canonical name ('zepto marketplace pvt ltd' -> 'zepto
        marketplace private limi')."""
        return self.merchants.get(norm(party)) or self.CANON_M.get(canon(party)) if canon(party) else self.merchants.get(norm(party))

    def classify(self):
        """Step 1 (code) for every ledger row. Returns the categorised rows and the LLM queue (names, first direction, rupees)."""
        out, queue = [], collections.Counter()
        qdir = {}  # first direction seen per queued name (told to the LLM)
        qamt = collections.defaultdict(float)  # rupees per queued name: the LLM budget goes to the biggest first
        for x in self.ledger:
            party = (x.get("party") or (x.get("institution_from") if x.get("role") == "receipt_only" else "") or "").strip()
            d, amt, mode = x["direction"], x["amount"], (x.get("payment_mode") or "")
            nar = x.get("narration") or ""
            role = cat = step = ev = cp = None
            vkind = None
            if "@" in party and re.fullmatch(r"[\w.\-+]+@[A-Za-z]+", party):
                vkind, vname = parse_vpa(party)
                if vkind == "name":
                    party = vname  # the name part of 'ravi.sharma@okhdfc' goes through the name rules; the handle never leaves the run
            if x.get("own_transfer") or x.get("grade") == "inferred":
                role, cat, step, ev = "self", "own accounts", "1 code: own transfer (N5)", x.get("how") or x.get("pair_of")
            elif d == "debit" and (party.startswith("bank charge:") or (re.search(r"\bchrgs?|\bchgs?\b|\bcharges?\b|\bmaint|\bfee\b|\bgst\b|\bpenal", party, re.I)
                                                                        and not re.search(r"societ|apartment|residen|welfare|school|vidyalay|college|universit|tuition|exam|academy|hostel|institute", party, re.I))) \
                    and not self.lender_of(party, nar, mode):
                role, cat, step, ev = "bank", "bank charges (minimum balance, SMS, card)", "1 code: bank charge narration", party
            elif d == "credit" and party.upper() == "UPI":  # N4 sets party 'UPI' only for a transfer credit naming nothing but a UPI reference
                role, cat, step, ev = "bank posting", "refunds and reversals", "1 code: transfer credit naming only a UPI reference (likely a refund)", party
            elif d == "credit" and (x.get("status") == "reversed" or re.search(r"(?i)\b(?:rev(?:ersal|ersed)?|refund\w*|rfnd|chargeback|returned|failed txn)\b", party + " " + nar)):
                rec_ = self.merchant_rec(party)
                role, cat, step, ev = (rec_ or {}).get("role") or "bank posting", "refunds and reversals", "1 code: reversal or refund wording", party or nar[:40]
            elif d == "credit" and self.disbursal(amt, x["ts"]):  # before the gateway rule: loan apps pay out through gateways (CFPAYOUT, RazorpayX)
                role, cat, step, ev = "lender", "loan disbursal received", "1 code: " + self.disbursal(amt, x["ts"]), party
            elif d == "credit" and self.lender_word(party):
                role, cat, step, ev = "lender", "loan disbursal received", "1 code: credit from a lender", party
            elif d == "credit" and (SETTLE.search(party) or SETTLE.search(flat_narration(nar)) or PAYOUT.search(nar)) and mode in ("neft", "rtgs", "unknown", "", "upi", "imps"):
                # batch payouts from a payment aggregator to a merchant: business settlements (gross payouts, not sales, not profit)
                role, cat, step, ev = "payment aggregator", "business settlements (UPI merchant, POS)", "1 code: aggregator payout", party
            elif d == "credit" and re.search(r"razorpayx|cfpayout|cashfree|payout|easebuzz|payu", party + " " + nar, re.I):
                # a gateway paying out: a refund, a loan-app disbursal, pay or a settlement; the name alone cannot tell, so it is asked
                role, cat, step, ev = "payment aggregator", "unknown", "1 code: gateway payout (refund, loan, pay or settlement unknown)", party
            elif d == "credit" and re.search(r"\b\w*pf\b|provident", party, re.I):
                role, cat, step, ev = "PF trust", "PF advance or withdrawal received", "1 code: narration names a PF trust", party
            elif mode in ("cash", "atm") or re.search(r"\batm\b", party, re.I) or re.match(r"(?i)\s*(?:ATW|NWD|ATM|EAW|CASH\s*WDL|CSH\s*WDL)\b", nar):
                role, cat, step = "self", "ATM withdrawal (cash)" if d == "debit" else "cash deposit", "1 code: cash"
            elif d == "credit" and re.search(r"^salary\b|salary of|\b(?:salary|sal cr|sal for|payroll|wages|stipend)\b", party + " " + nar, re.I):
                role, cat, step, ev = "employer", "salary", "1 code: narration says salary", party
            elif re.search(r"pension|da arrear", party, re.I):
                role, cat, step, ev = "pension payer", "pension", "1 code: narration says pension", party
            elif re.search(r"subsidy|\bdbt\b|apbs|pm.?kisan|scholarship", party, re.I):
                role, cat, step, ev = "government", "government benefits (DBT, PM-Kisan, LPG subsidy, scholarships)", "1 code: narration", party
            elif re.search(r"loan coll|loan rec", party, re.I):
                role, cat, step, ev = "lender", "personal loan EMI" if d == "debit" else "loan disbursal received", "1 code: narration says loan", party
            elif re.search(r"own account", party, re.I) or (re.search(r"^ac-?x+\d{3,4}$", party, re.I) and re.sub(r"\D", "", party)[-4:] in self.OWN_ACCTS
                                                             or (re.search(r"^ac-?x+\d{3}$", party, re.I) and any(o_.endswith(re.sub(r"\D", "", party)) for o_ in self.OWN_ACCTS))):
                role, cat, step = "self", "own accounts", "1 code: to an account of the holder"
            elif re.search(r"^ac-?x+\d{3,4}$", party, re.I):  # a masked account that is not the holder's: someone's account, owner unknown
                role, step = "account (owner unknown)", "1 code: transfer to a masked account not the holder's"
                cat = "transfers to people (unknown purpose)" if d == "debit" else "transfers from people (unknown purpose)"
            elif vkind == "person":
                role, cat, step, cp = "person", "transfers to people (unknown purpose)" if d == "debit" else "transfers from people (unknown purpose)", "1 code: UPI ID is a phone number", self.pcode(party)
            elif vkind == "merchant":
                role, step = "merchant", "1 code: merchant UPI handle (QR / gateway)"
                cat = "merchant payment (unknown what)" if d == "debit" else "unknown"
            elif self.person_code(party):
                code = self.person_code(party)
                role = "self" if code == "SELF" else "household " + code
                cat = "own accounts" if code == "SELF" else ("transfers to people (unknown purpose)" if d == "debit" else "transfers from people (unknown purpose)")
                step, cp = "1 code: identity (N3)", code
            elif self.lender_of(party, nar, mode):
                ln = self.lender_of(party, nar, mode)
                res = self.emi_category(ln, amt, d)
                cat, emi_acct = (res, None) if isinstance(res, str) else res
                role, step, ev = "lender", "1 code: bureau lender" + (" + EMI amount" if emi_acct else ""), ln
            elif d == "debit" and self.card_bill(party, amt, x["ts"]):
                role, cat, step, ev = "card bill payment", "credit card bill payment", "1 code: " + self.card_bill(party, amt, x["ts"]), party
            elif x.get("paid_card_row") and d == "debit":
                role, cat, step, ev = "card bill payment", "credit card bill payment", "1 code: card payment of the same amount (N5)", x["paid_card_row"]
            elif party and any(re.search(rx, party, re.I) for rx, _ in KEYWORDS):
                cat = next(c_ for rx, c_ in KEYWORDS if re.search(rx, party, re.I))
                role, step, ev = "merchant", "1 code: business word", party
            elif re.search(r"\bcred\b|credit card", party, re.I) and d == "debit":
                role, cat, step = "card bill payment", "credit card bill payment", "1 code: card bill wording"
            elif not party:
                role, cat, step = ("payer not stated" if d == "credit" else "payee not stated"), "unknown", "6 unknown: message names no counterparty"
            elif self.merchant_rec(party) and not (self.llm and self.merchant_rec(party).get("category") == "unknown"
                                              and self.merchant_rec(party).get("status") == "unreviewed" and not self.merchant_rec(party).get("retried")):
                m = self.merchant_rec(party)
                role, cat, step, ev = m["role"], m["category"], ("3 LLM registry (unreviewed): " if str(m.get("source", "")).startswith("llm") and m.get("status") == "unreviewed" else "1 code: merchant registry (") + m.get("source", "") + ")", m.get("evidence")
                if d == "credit" and CAT2G.get(cat, ("", ""))[1] not in ("income", "transfer"):
                    cat = "unknown"  # a merchant's category describes buying from it; money coming FROM it (refund, payout) is not that
                if cat == "unknown" and role not in ("person", "unknown") and d == "debit":
                    cat = "merchant payment (unknown what)"  # a known business, but what was bought is not known
            elif not BUSINESS.search(party) and len(party.split()) >= 2 and re.fullmatch(r"[A-Za-z .]+", party):
                role, cat, step, cp = "person", "transfers to people (unknown purpose)" if d == "debit" else "transfers from people (unknown purpose)", "1 code: personal name shape", self.pcode(party)
            elif (re.fullmatch(r"[a-z]{8,25}", party) and not BUSINESS.search(party) and not self.lender_of(party, nar, mode) and not self.merchant_rec(party)):
                # UPI payee names often arrive as one joined lower-case name ('firstnamelastname'); without a business word that is a person
                role, cat, step, cp = "person", "transfers to people (unknown purpose)" if d == "debit" else "transfers from people (unknown purpose)", "1 code: joined-name shape", self.pcode(party)
            elif (d == "credit" and re.fullmatch(r"[A-Za-z][A-Za-z .]{1,40}", party) and len(party.split()) <= 3 and not BUSINESS.search(party)
                  and not self.lender_of(party, nar, mode) and not self.merchant_rec(party)
                  and (mode == "upi" or re.match(r"\s*UPI/CR/", x.get("narration") or "", re.I))):
                # a UPI credit names the payer's account-holder name, often cut to one word by the bank ('SATISH K', 'RAVI'); a business
                # paying in by UPI would carry a business word or sit in the merchant registry, so without either it is a person
                role, cat, step, cp = "person", "transfers from people (unknown purpose)", "1 code: UPI payer name shape", self.pcode(party)
            elif BUSINESS.search(party) or re.search(r"\d|@", party):
                # a debit to a business is a purchase of unknown kind; a credit FROM a business is unexplained money in (pay, payout,
                # refund?) and must stay visible as unknown so the profile asks about it
                role, step = "merchant", "1 code: business-looking name, what was bought unknown"
                cat = "merchant payment (unknown what)" if d == "debit" else "unknown"
                queue[party] += 1
                qamt[party] += amt or 0
                qdir.setdefault(party, d)
            else:
                role, cat, step = "unresolved", "unknown", "queued for LLM (business name)"
                queue[party] += 1
                qamt[party] += amt or 0
                qdir.setdefault(party, d)
            g, nature = CAT2G.get(cat, ("Unknown", "unknown"))
            out.append(dict(row_id=x.get("row_id"), ts=x["ts"], account=x.get("account"), owner=x.get("owner"), direction=d, amount=amt,
                            role=role, group=g, category=cat, nature=nature, counterparty=cp or (party if role not in ("person",) else None),
                            step=step, evidence=ev, grade=x.get("grade")))
        return out, queue, qdir, qamt

    def ask_llm(self, out, queue, qdir, qamt):
        """Step 3: LLM for business names (names only; no amounts per person, no user data)."""
        log = runlog.RunLog(self.R, "N7 counterparties")
        cats = "\n".join(f"- {g}: " + "; ".join(cs) for g, cs in TAX.items())
        SYSTEM = ("You identify counterparties seen in Indian bank SMS (UPI payee names, merchant names). For each name decide: role "
                  "(merchant / lender / bank / biller / insurer / investment platform / payment aggregator / platform / government / employer / person / unknown) and one category from this list, "
                  "or 'unknown'. Use only what the name itself shows or what the business is widely known for; never guess. "
                  "When the name is a widely known brand or platform whose small recurring consumer payments usually mean one thing "
                  "(an app store, a streaming service, a telecom, a subscription app), give that category and say 'usual consumer payment' "
                  "in evidence; when the brand sells many unrelated things, answer 'unknown'. If the name "
                  "looks like a private person, answer role person and category unknown, and say nothing else about them.\n"
                  "Categories (group: categories):\n" + cats + "\n" +
                  "Each name is marked (debit) when the user paid it, (credit) when it paid the user; a credit from a business is pay, a "
                  "payout, a refund or a settlement, never the category of what the business sells.\n"
                  "Return every name exactly as given (without the debit/credit mark), one answer per name.\n"
                  'Answer JSON only: {"answers": [{"name": "<exact name>", "role": "<one role>", "category": "<one category or unknown>", '
                  '"evidence": "<under 15 words>"}]}')
        names = [n for n in llm_names.order_by_value(queue, qamt) if llm_names.sendable(n)]  # no account digits / handles leave the run
        answers = {}
        with log.node("N7 llm", "business names to role + category", os.path.basename(self.R)) as node:
            stopped = False
            for k in range(0, len(names), 40):
                batch = names[k:k + 40]
                for attempt in range(2):  # a second pass for names the first answer skipped (long batches drop rows)
                    todo = llm_names.unanswered(batch, answers)
                    if not todo:
                        break
                    try:
                        res, meta = llm.call("n7:names", SYSTEM, "Names:\n" + "\n".join(f"- {n} ({qdir.get(n, 'debit')})" for n in todo), model=self.model, max_tokens=6000)
                    except Exception as e:
                        node.problem(str(e))
                        print("stopped:", e)
                        stopped = True
                        break
                    for r in (res or {}).get("answers", []):
                        r = llm_names.clean_answer(r, CAT2G)
                        hit = llm_names.match_sent(r["name"], todo) if r else None
                        if hit:
                            answers[hit] = dict(r, name=hit)
                if stopped:
                    break
            miss = llm_names.unanswered(names, answers)
            if miss:
                node.problem(f"{len(miss)} of {len(names)} queued names got no usable LLM answer (left unresolved, highest value first: {miss[:5]})")
        added = 0
        with open(self.merchants_path, "a") as fh:
            for n, r in answers.items():
                cat = r.get("category")
                if r.get("role") in ("person", "unknown") or not llm_names.sendable(n):
                    continue  # people, non-answers and names carrying private fragments are never stored in the shared registry
                if cat not in CAT2G:
                    cat = "unknown"
                rec = dict(key=norm(n), name=n, role=r.get("role") or "unknown", category=cat, source="llm " + self.model, retried=norm(n) in self.merchants,
                           evidence=r.get("evidence"), status="unreviewed", added=time.strftime("%Y-%m-%d"))
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self.merchants[norm(n)] = rec
                added += 1
        for o in out:
            if o["role"] == "unresolved" or o["step"].startswith("1 code: business-looking"):
                r = answers.get(o["counterparty"])
                if r and r.get("role") == "person":
                    o.update(role="person", category="transfers to people (unknown purpose)" if o["direction"] == "debit" else "transfers from people (unknown purpose)",
                             counterparty=self.pcode(o["counterparty"]), step="3 LLM: looks like a person")
                elif r:
                    cat = r.get("category") if r.get("category") in CAT2G else "unknown"
                    if o["direction"] == "credit" and CAT2G.get(cat, ("", ""))[1] not in ("income", "transfer"):
                        cat = "unknown"  # money from a business is not the category of what it sells
                    o.update(role=r.get("role"), category=cat, step="3 LLM (unreviewed)", evidence=r.get("evidence"))
                o["group"], o["nature"] = CAT2G.get(o["category"], ("Unknown", "unknown"))
        log.finish(f"LLM ${llm.STATE['cost']:.3f} in {llm.STATE['calls']} call(s); {added} merchants added")

    def code_event_parties(self):
        """Payees named outside the ledger (mandate set-up messages, N5 events): a person gets a code like any ledger payee, so no
        later node prints a private name. The name -> code map stays in _private (names never leave it)."""
        party_codes = {}
        _evp = os.path.join(self.R, "n5", "events.jsonl")
        for e in (json.loads(l) for l in open(_evp)) if os.path.exists(_evp) else []:
            pt = (e.get("party") or "").strip()
            if not pt or pt in party_codes or e.get("kind") not in ("mandate_update", "upcoming_debit", "failed_debit", "counterpart_notice_unlinked"):
                continue
            known = self.person_code(pt)
            if known:
                party_codes[pt] = known
            elif self.merchant_rec(pt) or BUSINESS.search(pt) or self.lender_of(pt, "", ""):
                continue  # a business keeps its name
            elif re.fullmatch(r"[A-Za-z .]+", pt) and len(pt.split()) >= 2:
                party_codes[pt] = self.pcode(pt)
        os.makedirs(os.path.join(self.R, "_private"), exist_ok=True)
        json.dump(party_codes, open(os.path.join(self.R, "_private", "party_codes.json"), "w"), indent=1, ensure_ascii=False)

    def write(self, out, queue):
        with open(os.path.join(self.O, "ledger_categorised.jsonl"), "w") as fh:
            for o in out:
                fh.write(json.dumps(o, ensure_ascii=False) + "\n")
        json.dump(dict(names=sorted(queue), counts=queue), open(os.path.join(self.O, "llm_queue.json"), "w"), indent=1, ensure_ascii=False)
        tot = sum(o["amount"] for o in out)
        known = sum(o["amount"] for o in out if o["category"] != "unknown" and o["role"] not in ("unresolved", "payer not stated", "payee not stated"))
        cov = dict(rows=len(out), rupees_known_counterparty_and_category=round(100 * known / tot, 1) if tot else None,
                   by_step=dict(collections.Counter(o["step"].split(":")[0] for o in out)),
                   rupees_by_step={k: round(sum(o["amount"] for o in out if o["step"].split(":")[0] == k), 2) for k in {o["step"].split(":")[0] for o in out}},
                   roles=dict(collections.Counter(o["role"] for o in out).most_common()), llm_queue=len(queue))
        json.dump(cov, open(os.path.join(self.O, "coverage.json"), "w"), indent=1)
        json.dump(dict(node="N7", secs=round(time.time() - self.t0, 1), **cov), open(os.path.join(self.O, "n7_log.json"), "w"), indent=1)
        print(json.dumps(cov, indent=1))


def run(ctx: NodeContext, *, merchants="data/smart-human/registry/merchants_v0.jsonl",
        registry="data/smart-human/registry/senders_registry_v1.jsonl") -> None:
    """Entry point. ctx.run_dir is relative to the working directory (the runner chdirs there). The LLM budget and model
    are configured by the runner (llm.configure) before this runs."""
    r = _Run(ctx.run_dir, ctx.llm, ctx.model, merchants, registry)
    out, queue, qdir, qamt = r.classify()
    if r.llm and queue:
        r.ask_llm(out, queue, qdir, qamt)
    r.code_event_parties()
    r.write(out, queue)
