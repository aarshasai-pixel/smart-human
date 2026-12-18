"""N4 Label senders and message types (code part; the LLM learning loop is n4_loop.py).

A pipeline node (run(ctx)); it runs twice: as n4_label, and as n4_label_after_loop once the template loop has added
learned and one-off templates.
Reads  <run_dir>/n3/messages.jsonl
Writes <run_dir>/n4/labelled_messages.jsonl   one row per clean message: sender, language, money flags, marketing
                                              signals, template match + facts, message class, anchor, credit product
       <run_dir>/n4/registry_proposals.json   senders the shared registry does not know, with structure evidence
       <run_dir>/n4/loop_queue.jsonl          money messages no template read, grouped by sender + masked shape
                                              (input to the LLM learning loop; masked, no personal text)
       <run_dir>/n4/coverage.json, n4_log.json

Order for each SMS (decision N4.5): active templates -> candidate templates -> (generic reader: N5) -> learning loop.
The team library is all `candidate` until reviewed: facts from it carry grade `unreviewed`.
Class (decision N8.11, nomenclature): fact / application_step / offer / marketing / ambiguous; plus `none`
for messages with no money or credit content. A fact needs an anchor (principle 8).
"""
import collections, html, json, os, re, time
import regex

from smart_human.pipeline.context import NodeContext
from smart_human.pipeline.parsers import email_service as email_service_parsers

# frozen rc1.9 (full regexes); its copy of a template wins
RC19_PATH = "data/smart-human/templates/library/templates_rc1.9.jsonl"
SRC_RANK = {"team": 0, "learned": 1, "one_off": 2}


# 'rs' only as its own token ('hours 10', 'orders 50%' are not money); foreign-currency card spends count too
MONEY = re.compile(r"(?:(?<![a-z])(?:rs\.?|inr|usd|eur|gbp|aed|sgd)|₹|\$|€|£|रु\.?|रू\.?|రూ\.?|ரூ\.?|ರೂ\.?|രൂ\.?|টাকা|ਰੁ\.?|રૂ\.?|\bamount of|\bamt\.?)\s*:?\s*[0-9][0-9,]*|\b[0-9][0-9,]*(?:\.[0-9]{1,2})?\s*/-", re.I)
MONEY_WORD = re.compile(r"\b(debit(?:ed)?|credit(?:ed)?|paid|payment|received|refund|due|emi|loan|bal(?:ances?)?|withdrawn|deposit|txn|transaction|recharge|bill|premium|salary|mandate|auto-?pay|overdue|outstanding|limit|spent|sent|purchase|transferred|deducted|charged)\b", re.I)
# one-time passwords: an OTP naming an amount and a card is a payment about to be approved, not a payment made
OTP = re.compile(r"\b(otp|one[- ]time password|verification code|secure code)\b", re.I)
CREDIT_PRODUCT = re.compile(r"\b(personal loan|home loan|gold loan|business loan|car loan|two.?wheeler loan|loan|credit card|card|emi card|insta ?emi|overdraft|credit line|line of credit|pay ?later|limit|advance)\b", re.I)
OFFER = re.compile(r"\b(pre-?approved|pre-?qualified|eligible for|you are eligible|up ?to\s*(?:rs\.?|inr|₹)|get (?:an? )?(?:instant )?(?:loan|cash|credit)|apply now|avail (?:now|your)|offer|limit is ready|special rate|lowest (?:interest|rate)|instant (?:loan|approval|cash)|t&c|tnc|click to (?:apply|avail|get))\b", re.I)
APPLICATION = re.compile(r"\b(loan application (?:accepted|approved|received|in process|rejected|sanctioned|submitted)|consent (?:code|otp)\b.{0,80}\b(?:loan|application)|your (?:loan |card |credit card |pf |advance )?application|application (?:no\.?|number|id|ref|status|received|submitted|is|has been|for)|applied amount|you (?:have )?applied|otp\b.{0,60}\b(?:loan|application|emi|finance|kyc|mandate|agreement|e-?sign)|kyc (?:is )?(?:pending|incomplete|verified|completed)|not eligible|could not (?:approve|process)|(?<!pre-)(?<!pre )(?<!pre)approved\b|sanction(?:ed)?|rejected|forwarded|under process|disbursement (?:request|initiated|is in process)|e-?sign|e-?mandate (?:registered|setup|successful)|loan agreement)", re.I)
ANCHOR_ACCT = re.compile(r"(?:a/?c|acct|account|card|loan(?: a/?c| no\.?| account)?)\s*(?:no\.?|number|ending(?: with)?)?\s*[:#]?\s*(?:[x*.]+\s*)?\d{3,}|\b\d{0,8}[Xx*]{2,}\d{3,4}\b", re.I)
# a masked account: 'A/c XX1234', 'A/c ...1234', 'A/c XX-1234', 'Acct. XX1234', 'account ending 1234', 'A/c no. ending with 1234'
# (a mask or the word 'ending' is required, so a plain number after 'account' is not taken)
GEN_ACCT = re.compile(r"(?:a/?c(?:count)?|acct)\.?(?:\s*no\.?)?\s*(?:(?:ending(?:\s+with)?|[:#-])\s*)?(?:\d{0,8}[Xx*]+[-\s]?|\.{2,}\s*|(?<=ending )|(?<=ending with ))(\d{3,4})\b", re.I)
ANCHOR_EVENT = re.compile(r"\b(debited|credited|paid|received|disbursed|deducted|withdrawn|transferred|sent|spent|charged|bounced|returned|dishonou?red|failed|declined|reversed|refunded|recovered|released|sanctioned)\b", re.I)
ANCHOR_DUE = re.compile(r"\b(due|payable|overdue|outstanding|position)\b.{0,80}\b(\d{1,2}[-/. ](?:\d{1,2}|[a-z]{3})|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s*\d{2,4}|upto)", re.I)
# generic reader (decision N4.5, step 3): fills the available balance when a template matched but did not capture it
# (the team library leaves balances out of ~1,900 templates; spec step 8 fixes the templates, this covers the gap meanwhile)
GEN_BAL = re.compile(r"(?:(?:avl\.?|avbl\.?|avlbl\.?|available|avail\.?|a/c|clr|clear|ledger|total)\s*\.?\s*bal(?:ance)?|bal(?:ance)?\s*(?:available|avl\.?)|\bbal(?:ance)?(?=\s*[:-]))"
                     r"\.?\s*(?:is|:|-|of)?\s*(?:(?:(?:rs|inr)\.?|₹)\s*)*(-?[0-9][0-9,]*(?:\.[0-9]{1,2})?)(?:\s*(dr|cr)\b)?(?!\s*(?:lmt|limit))", re.I)
# generic reader for the counterparty in standard bank narrations, when the template left it out
GEN_PARTY = [re.compile(r"NACH DR INW\s*-\s*([A-Za-z][A-Za-z0-9 .&]*?)(?:\s+on\s+\d|\s*\.\s*|\s+avl|\s*$)", re.I),
             re.compile(r"NEFT ?INWARD\s*\S*?/([A-Za-z0-9][^./]*?)\s*\.?\s*avl", re.I),
             re.compile(r"debited\s*\(trf\)\s*([A-Za-z][A-Za-z0-9 .\-]*?)(?:\s+in your|\s+from|\s*/|\s+for\b)", re.I),
             re.compile(r"credited\s*\(trf\)\s*([A-Za-z][A-Za-z .]*?)(?:\s+in your|\s+from|\s*/|\s+for\b)", re.I),
             re.compile(r"\b(pension)\s+credited", re.I),
             # 'Info: NEFT/AXNF1234567890/RESILIENT INNOVATIONS PVT' (bank credit alerts that quote the transfer narration)
             re.compile(r"\b(?:NEFT|IMPS|RTGS)/[A-Z0-9]{6,}/([A-Za-z][A-Za-z0-9 .&]{2,40}?)(?:/|\.\s|\s*$)", re.I),
             # 'credited to <bank> A/c X123 via UPI from <payer>; Ref-...' (payer before the reference)
             re.compile(r"\bvia\s+(?:upi|imps|neft)\s+from\s+([A-Za-z0-9][A-Za-z0-9 .&@_-]{1,40}?)\s*;\s*ref", re.I),
             # card spend: '... spent using <bank> Card XX1234 on 13-Aug-26 on <merchant>. Avl Limit ...'
             re.compile(r"\bon\s+\d{1,2}[-/ ][A-Za-z]{3}[-/ ]\d{2,4}\s+(?:on|at)\s+([A-Za-z0-9][^.]{1,40}?)\s*\.\s*(?:avl|available)", re.I),
             # a transfer credit whose narration is only a UPI reference ('Credited(TRF)F06UPI/<ref>/<n>/REF'): no payer, a bank posting
             re.compile(r"credited\s*\(trf\)\s*\S*?(UPI)/\d+/\d+/REF\b", re.I),
             # 'UPI/P2M/634512345678/SWIGGY', 'IMPS/P2A/634512345678/RAVIKUMAR/HDFC', 'UPI/CR/<ref>/<name>/...'
             re.compile(r"\b(?:UPI|IMPS|NEFT)/(?:P2[AMP]|CR|DR)/\d{6,}/([A-Za-z][A-Za-z0-9 .&]{1,40}?)(?:/|\.\s|\s*$|\s+(?:on|avl|ref)\b)", re.I),
             # HDFC 'Info: UPI-SWIGGY.' / 'Info: IMPS-RAVI KUMAR'
             re.compile(r"\bInfo:?\s*(?:UPI|IMPS|NEFT)[-/]([A-Za-z][A-Za-z0-9 .&]{1,40}?)(?:\.|/|\s+avl|\s*$)", re.I),
             # 'to VPA abc@okicici' / 'from VPA abc@ybl' (the UPI ID; N7 reads what it says)
             re.compile(r"\b(?:to|from|by)\s+(?:a/c linked to\s+)?VPA\s+([a-z0-9._-]+@[a-z][a-z0-9.]*)", re.I)]
REF = re.compile(r"\b(?:ref(?:erence)?|utr|rrn|txn ?id|upi ref)\b", re.I)


# English gloss for Indian-language loanwords (the words are borrowed from English and written in the local script), in the
# order they appear. Used only by the class tests (application, credit, money), never by templates or fact fields.
GLOSS = {"te": [("లోన్", "loan"), ("అప్లికేషన్", "application"), ("దరఖాస్తు", "application"), ("ఈఎంఐ", "EMI"), ("అంగీకరించబడింది", "accepted"),
                ("ఆమోదించబడింది", "approved"), ("సమ్మతి", "consent"), ("కోడ్", "code"), ("ఓటిపి", "OTP"), ("ట్రాన్సాక్షన్", "transaction"), ("డౌన్ పేమెంట్", "down payment"),
                ("చెల్లించాలి", "payment due"), ("చెల్లింపు", "payment"), ("ఖాతా", "account"), ("క్రెడిట్ కార్డ్", "credit card"), ("కార్డ్", "card"),
                ("రూ.", "Rs."), ("రూ ", "Rs. "), ("డెబిట్", "debited"), ("క్రెడిట్", "credited")],
         "hi": [("लोन", "loan"), ("ऋण", "loan"), ("आवेदन", "application"), ("ईएमआई", "EMI"), ("स्वीकृत", "approved"), ("मंजूर", "approved"),
                ("खाता", "account"), ("खाते", "account"), ("भुगतान", "payment"), ("क्रेडिट कार्ड", "credit card"), ("रु.", "Rs."), ("रुपये", "Rs."),
                ("डेबिट", "debited"), ("क्रेडिट", "credited"), ("ओटीपी", "OTP")]}


# kinds of application step: borrowing from one's own provident fund is not credit seeking; an approval/disbursal is an outcome
OWN_FUND = re.compile(r"\b(pf|provident fund|gpf|epf)\b.{0,40}\b(application|advance|loan|withdrawal)|\b(pf|gpf) (?:loan )?application", re.I)
OUTCOME = re.compile(r"\b(transaction|loan)\b.{0,30}\b(approved|disbursed|sanctioned|booked)\b|\b(approved|disbursed|sanctioned)\b.{0,60}\bloan\b", re.I)


def signed_by(t):
    """The sign-off at the end of an SMS ('... do not share OTP - Reliance Retail Finance'): the sender's own name for itself."""
    m_ = re.search(r"[-–]\s*([A-Z][A-Za-z&.]+(?: [A-Z][A-Za-z&.]+){0,4})\s*\.?\s*$", t.strip())
    return m_.group(1) if m_ and not re.search(r"\d", m_.group(1)) else None


def gloss(t, lg):
    hits = sorted((t.find(w), e) for w, e in GLOSS.get(lg, []) if w in t)
    return " ".join(e for _, e in hits)


def lang(t):
    if re.search(r"[ఀ-౿]", t): return "te"
    if re.search(r"[ऀ-ॿ]", t): return "hi"
    if re.search(r"[஀-௿ಀ-೿ഀ-ൿঀ-৿਀-੿઀-૿଀-୿]", t): return "other_indic"
    return "en"


def anchor(t):
    kinds = []
    has_amt = bool(MONEY.search(t))
    if ANCHOR_ACCT.search(t): kinds.append("account_or_loan_id")
    if has_amt and ANCHOR_EVENT.search(t): kinds.append("past_event_with_amount")
    if has_amt and ANCHOR_DUE.search(t): kinds.append("due_amount_with_date")
    if REF.search(t) and has_amt: kinds.append("reference")
    return kinds


# bulk-SMS gateways and hosting companies registered as the TRAI entity of headers they send for: never the institution
GATEWAY = re.compile(r"acl mobile|route mobile|gupshup|valuefirst|value first|kaleyra|solutions infini|tanla|karix|sinch|infobip|"
                     r"national informatics|\bnic\b|mgage|netcore|pinnacle teleservices|airtel iq|jio platforms", re.I)


def email_entity(m):
    return (m.get("sender_entity") or "").lower()


GENERIC = {"bank", "state", "india", "first", "the", "national", "central", "union", "small", "finance", "credit", "capital"}
CREDIT_STRICT = re.compile(r"\b(loan|emi|credit card|overdraft|credit line|pay ?later|pf|provident fund|advance|finance do|delivery order|consumer durable|financed)\b", re.I)
# a credit OFFER puts a product on the table (amount, pre-approval, eligibility, a limit, an invitation to apply);
# card perks, rewards and fee waivers sent to an existing customer are marketing (reference: lender marketing kept apart)
OFFER_CREDIT = re.compile(r"\b(pre-?approved|already approved|you(?:'|’)re approved|pre-?qualified|eligible|limit (?:is ready|increased|enhanced|of)|loan (?:of|up ?to|offer|amount)|up ?to\s*(?:rs\.?|inr|₹)\s*[0-9]|get (?:an? |your )?(?:instant |personal |home |gold |business )?loan|(?:personal|home|gold|business|car|instant) loan|apply (?:now |today )?for (?:a |an |the )?(?:\w+ )?(?:loan|credit card|card)|lifetime free (?:credit )?card|new credit card|credit card (?:offer|for you)|top-?up loan)\b", re.I)
CREDIT_SENDER = re.compile(r"bank|financ|fin\b|credit|loan|lend|capital|nbfc|card", re.I)


class _Labeller:
    """One run's libraries (sender registry, templates in reading order, the holder's names) and its results."""

    def __init__(self, run_dir, registry, templates, learned):
        out_dir = os.path.join(run_dir, "n4")
        self.reg = {}
        for l in open(registry):
            r = json.loads(l)
            self.reg[(r["channel"], r["entity"])] = r
        rc19 = {}
        if os.path.exists(RC19_PATH):
            rc19 = {t["template_id"]: dict(t, **t.get("labels", {})) for t in (json.loads(l) for l in open(RC19_PATH))}
        self.tpl = collections.defaultdict(list)
        # reading order (decision N4.5): team library, then learned library, then this user's one-off templates
        sources = [(RC19_PATH, "team"), (templates, "team"), (learned, "learned"), (os.path.join(out_dir, "one_off_templates.jsonl"), "one_off")]
        seen_ids = set()
        for _i, (path, src) in enumerate(sources):
            rank = SRC_RANK[src]
            if not os.path.exists(path):
                continue
            for l in open(path):
                t = json.loads(l)
                if t["template_id"] in seen_ids or (t.get("lifecycle") or {}).get("status") in ("rejected", "retired"):
                    continue
                seen_ids.add(t["template_id"])
                t["_src"], t["_rank"] = src, rank
                rc_ = rc19.get(t["template_id"]) if src == "team" else None
                if rc_:  # rc1.9 (frozen, reviewed on 4,620 train users) overrides the labels of the team copy and ranks first
                    lab = dict(t.get("labels") or {})
                    for k in ("event_type", "direction", "account_type", "payment_mode"):
                        if rc_.get(k) and rc_[k] != "unknown":
                            lab[k] = rc_[k]
                    t["labels"], t["rc19"] = lab, True
                    if rc_.get("message_class"):
                        t["message_class"] = rc_["message_class"]
                    # same rank as the rest of the team library: the template that reads more (anchor, fields) still wins
                if t.get("channel") == "email":
                    e = (t.get("sender") or "").lower()
                else:
                    e = re.sub(r"^[A-Z]{2}-|-[PSTG]$", "", (t.get("sender") or "").upper())
                self.tpl[e].append(t)
        # senders the registry cannot name: take the institution the learned templates of that sender agree on (proposed),
        # so every message of the sender carries the same name, read by a template or not
        self.tpl_inst = {}
        for e, ts in self.tpl.items():
            names = collections.Counter(t.get("institution") for t in ts if t["_src"] != "team" and t.get("institution"))
            if names:
                self.tpl_inst[e] = (names.most_common(1)[0][0], collections.Counter(t.get("sender_type") for t in ts if t["_src"] != "team").most_common(1)[0][0])
        for e in self.tpl:  # by source, then strong anchors first, then by volume
            self.tpl[e].sort(key=lambda t: (t["_rank"], {"strong": 0, "medium": 1}.get((t.get("anchor") or {}).get("strength"), 2), not t.get("rc19"),
                                          -((t.get("volume") or {}).get("sms") or (t.get("volume") or {}).get("messages") or 0)))
        self._rx = {}
        # headers of one institution share wording ('ICICIT' / 'ICICIB' / 'ICICIO'): a header with no template hit borrows the templates
        # of its sibling headers (team regexes are anchored and name the bank, so a sibling's template cannot read another sender)
        self.siblings = collections.defaultdict(list)
        for (ch_, ent_), r_ in self.reg.items():
            if ch_ == "sms" and r_.get("institution"):
                self.siblings[r_["institution"].lower()].append(ent_)
        # names of the holder and household, masked in every shape (the queue goes to the LLM)
        id_path = os.path.join(run_dir, "_private", "identity.json")
        name_toks = set()
        if os.path.exists(id_path):
            for p_ in json.load(open(id_path)).get("people", []):
                for n_ in (p_.get("names_as_written") or {}):
                    name_toks.update(w.lower() for w in re.split(r"[^A-Za-z]+", n_) if len(w) >= 3)
        self.name_rx = re.compile(r"\b(" + "|".join(sorted(map(re.escape, name_toks))) + r")\b", re.I) if name_toks else None
        self.trai_canon = collections.defaultdict(collections.Counter)  # TRAI entity -> institution names other headers of it carry
        for r_ in self.reg.values():
            if r_.get("trai_entity") and r_.get("institution"):
                self.trai_canon[r_["trai_entity"].lower()][r_["institution"]] += 1
        self.inst, self.instn = {}, collections.Counter()  # institution -> type, and how many sender entities use it
        for r in self.reg.values():
            if r.get("institution"):
                self.inst.setdefault(r["institution"], r.get("type"))
                self.instn[r["institution"]] += 1
        self.tstats = collections.Counter()
        self.out = []
        self.props = collections.defaultdict(lambda: dict(n=0, money=0, alert_structure=0, signoffs=collections.Counter()))

    def rx(self, t):
        k = t["template_id"]
        if k not in self._rx:
            try:
                self._rx[k] = regex.compile(t["regex"], regex.I | regex.S)
            except Exception:
                self._rx[k] = None
        return self._rx[k]

    def match_templates(self, entity, texts, _sib=True):
        """First source that matches, then the template that captures the most fields; then the sibling headers' templates."""
        hits = []
        for tp in self.tpl.get(entity, []):
            if hits and tp["_rank"] != hits[0][0]["_rank"]:
                break
            c = self.rx(tp)
            if not c:
                continue
            g = None
            for candidate in texts:
                try:
                    g = c.search(candidate, timeout=0.01)
                except TimeoutError:
                    self.tstats["regex_timeout"] += 1
                    g = None
                if g:
                    break
            if g:
                hits.append((tp, {k: v for k, v in g.groupdict().items() if v is not None}))
        if not hits:
            inst_ = ((self.reg.get(("sms", entity)) or {}).get("institution") or "").lower()
            if _sib and inst_:
                for sib in self.siblings.get(inst_, []):
                    if sib != entity and self.tpl.get(sib):
                        tp_, f_ = self.match_templates(sib, texts, _sib=False)
                        if tp_:
                            return dict(tp_, _src=tp_["_src"] + "_sibling", sibling_of=sib), f_
            return None, None
        return max(hits, key=lambda h: (len(h[1]), bool(h[0].get("rc19")), -hits.index(h)))

    def shape(self, t):
        s = t.lower()
        if self.name_rx:
            s = self.name_rx.sub("<name>", s)
        s = re.sub(r"\b(dear|hi|hello|mr\.?|mrs\.?|ms\.?)\s+[a-z]+(?:\s+[a-z](?=[\s,.]))?", r"\1 <name>", s)
        s = re.sub(r"https?://\S+|www\.\S+", "<url>", s)
        s = re.sub(r"[a-z0-9._-]+@[a-z][a-z0-9.]*", "<vpa>", s)
        s = re.sub(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b", "<mon>", s)  # month names vary, wording doesn't
        s = re.sub(r"\d", "9", s)
        s = re.sub(r"\b[a-z]*9[a-z9]*\b", "<n>", s)
        return re.sub(r"\s+", " ", s).strip()[:200]

    def trai_name(self, reg):
        """The institution for a header the registry did not name: the name other headers of its TRAI entity carry ('ICICI BANK
        LIMITED' -> 'ICICI Bank', so one bank is one institution), else the TRAI name; never a bulk-SMS gateway's name."""
        te = (reg or {}).get("trai_entity") or ""
        if not te or GATEWAY.search(te):
            return None
        c_ = self.trai_canon.get(te.lower())
        return c_.most_common(1)[0][0] if c_ else te.title()

    def email_reg(self, dom):
        """Email sender -> institution: registry row, else a known institution whose name (joined, or a distinctive first
        word) is in the domain, else the domain's own name. Everything here is `proposed` until reviewed."""
        r = self.reg.get(("email", dom))
        if r: return r
        labels = [x for x in dom.split(".") if x not in ("com", "in", "co", "net", "org", "bank", "mail", "email", "alerts", "www", "info", "mailer", "e", "m", "em", "news", "notify", "service", "services")]
        best = None
        for inst, typ in self.inst.items():
            joined = re.sub(r"[^a-z]", "", inst.lower())
            first = inst.split()[0].lower()
            if (len(joined) >= 6 and any(joined in l for l in labels)) or (len(first) >= 4 and first not in GENERIC and any(l == first for l in labels)):
                exact = len(joined) >= 6 and any(joined in l for l in labels)
                score = (exact, self.instn[inst])
                if not best or score > best[2]:
                    best = (inst, typ, score)
        typ = (best[1] if best else None) or ("bank" if dom.endswith(".bank.in") else None)
        how = "institution name in domain" if best else ("domain under .bank.in (RBI-reserved)" if dom.endswith(".bank.in") else "domain name")
        return dict(entity=dom, channel="email", institution=best[0] if best else (labels[-1] if labels else dom), type=typ,
                    status="proposed", how=how)

    def label(self, m):
        """Labels one clean message: appends its row to self.out and counts unknown SMS senders in self.props."""
        sms = m["kind"] == "sms"
        if not sms and re.search(r"<(?:html|body|div|td|tr|table|p|br|span)\b|&#\d+;|&nbsp;", m.get("text") or "", re.I):
            # HTML bodies: the class rules, the money test and shapes read text, not tags ('Rs.</td><td>500', '&#8377;500')
            m = dict(m, text=html.unescape(email_service_parsers.html_to_text(m.get("text") or "")))
        raw_email = "" if sms else ((m.get("subject") or "") + "\n" + (m.get("text") or ""))
        # emails: subject + the first 600 characters of the body, links removed (the message's own content, not footer banners).
        # Known email-service parsers and learned email templates see the full body; the class rules stay on this shorter text.
        t = (m.get("text") or "") if sms or m.get("subject_only") else ((m.get("subject") or "") + " \n " + re.sub(r"\s+", " ", re.sub(r"<?https?://\S+>?", "", m.get("text") or ""))[:600])
        ent = m["sender_entity"]
        reg = self.reg.get(("sms", ent)) if sms else self.email_reg(email_entity(m))
        # the money test reads the whole email body (an amount often sits below a banner or greeting); class rules keep the short text
        full = t if sms else re.sub(r"\s+", " ", re.sub(r"<?https?://\S+>?", "", raw_email))
        money = bool(MONEY.search(full))
        mword = bool(MONEY_WORD.search(full))
        lg = lang(t)
        # marketing signals (decision N4.6): channel signals are strong, never proof
        mk = []
        if sms and m.get("dlt_suffix") == "P": mk.append("dlt_promotional")
        if sms and re.fullmatch(r"\d{6}", ent or ""): mk.append("numeric_promotional_header")
        if not sms and any(str(x).upper() == "CATEGORY_PROMOTIONS" for x in (m.get("labels") or [])): mk.append("gmail_promotions")
        if OFFER.search(t): mk.append("offer_wording")
        # template match: SMS library first; emails use the email-service parsers, then email templates (channel=email)
        hit = facts = None
        if sms:
            low = re.sub(r"\s+", " ", t).strip().lower()
            hit, facts = self.match_templates(ent, (low, t))
        else:
            parsed = email_service_parsers.parse_email(m.get("subject") or "", m.get("text") or "", ent)
            if parsed:
                hit = dict(template_id=parsed["template_id"], message_class=parsed["message_class"], _src="email_service",
                           labels=parsed.get("labels") or {}, lifecycle={"status": "candidate"},
                           institution=parsed.get("institution"), sender_type=parsed.get("sender_type"))
                facts = parsed.get("facts")
            else:
                hit, facts = self.match_templates(ent, (raw_email, t))
        generic = []
        if hit and facts:
            # a template that captured the bank's own words as the counterparty ('credited to USFB A/c ... from <payer>' read as
            # 'usfb a'): the value is dropped and the generic reader below looks for the payer
            for k_ in [k for k in facts if k.split("__")[-1] in ("party_name",)]:
                v_ = str(facts[k_]).strip().lower()
                if re.fullmatch(r"(?:usfb|a/?c|ac|acct|account|your|the|bank|upi)(?:\s+(?:a|a/c|ac|no))?\.?", v_) or v_ in str((reg or {}).get("institution") or "").lower().split():
                    facts.pop(k_)
        if hit and facts is not None and not any(k.split("__")[-1].startswith("account_number") for k in facts):
            ga = {m_.group(1) for m_ in GEN_ACCT.finditer(t)}
            if len(ga) == 1:  # exactly one masked account in the text: unambiguous
                facts["g__account_number"] = "xx" + ga.pop()
                generic.append("account_number")
        if hit and facts is not None and not any(k.split("__")[-1] in ("party_name", "party_upi_id") for k in facts):
            for gp in GEN_PARTY:
                mp = gp.search(t)
                if mp and mp.group(1).strip():
                    facts["g__party_name"] = mp.group(1).strip()
                    generic.append("party_name")
                    break
        if hit and facts is not None and not any(k.split("__")[-1] in ("amt_available_balance", "amt_ledger_balance") for k in facts):
            gb = list(GEN_BAL.finditer(t))
            if len(gb) == 1:  # exactly one stated balance: unambiguous ('... Dr' is an overdrawn balance: negative)
                facts["g__amt_available_balance"] = ("-" if (gb[0].group(2) or "").lower() == "dr" and not gb[0].group(1).startswith("-") else "") + gb[0].group(1)
                generic.append("amt_available_balance")
        if lg in GLOSS:  # class tests read the English gloss too (digits and amounts stay as written)
            t = t + " || " + gloss(t, lg)
        anc = anchor(t)
        cp = CREDIT_PRODUCT.search(t)
        credit_sender = bool(reg and (reg.get("type") in ("bank", "lender", "lender_nbfc", "card_issuer", "nbfc") or CREDIT_SENDER.search(str(reg.get("institution") or "") + " " + ent)))
        # class
        if hit:
            cls, why = hit.get("message_class") or "ambiguous", "template " + hit["template_id"]
            if cls == "fact" and not anc and not facts:
                cls, why = "ambiguous", "template says fact but no anchor in text"
        elif APPLICATION.search(t if sms else (m.get("subject") or "")) and CREDIT_STRICT.search(t) and not OFFER_CREDIT.search(t if sms else (m.get("subject") or "")) and not ("past_event_with_amount" in anc and re.search(r"\b(debited|credited)\b", t, re.I)):
            cls, why = "application_step", "application wording + credit product"
        elif OFFER_CREDIT.search(t) and credit_sender and not ({"past_event_with_amount", "due_amount_with_date"} & set(anc)):
            cls, why = "offer", "offer wording + credit product, no anchor"
        elif mk and not anc and not (money and mword):
            cls, why = "marketing", "+".join(mk)
        elif OTP.search(t) and not re.search(r"\b(debited|credited|spent|paid|received)\b", t, re.I):
            cls, why = "none", "one-time password (a payment not yet made)"
        elif anc and (money or mword):
            cls, why = "fact", "anchor: " + ", ".join(anc)
        elif money or (mword and cp):
            cls, why = "ambiguous", "money or credit words without an anchor"
        else:
            cls, why = "none", "no money or credit content"
        rec = dict(msg_id=m["msg_id"], kind=m["kind"], ts_iso=m["ts_iso"], sender_entity=ent, dlt_suffix=m.get("dlt_suffix"),
                   institution=(reg or {}).get("institution") or (self.tpl_inst.get(ent) or (None,))[0] or (hit or {}).get("institution") or self.trai_name(reg)
                               or (signed_by(m.get("text") or "") if sms else None) or None,
                   sender_type=(reg or {}).get("type") or (self.tpl_inst.get(ent) or (None, None))[1] or (hit or {}).get("sender_type"),
                   sender_status=(reg or {}).get("status") if (reg or {}).get("institution") else ("from_learned_templates" if ent in self.tpl_inst else ((reg or {}).get("status") or "unknown")), whose=m.get("whose"), language=lg,
                   money_like=money, money_words=mword, credit_product=(cp[0].lower() if cp else None), marketing_signals=mk,
                   credit_step=(("own_fund_withdrawal" if OWN_FUND.search(t) else "outcome" if OUTCOME.search(t) else "application") if cls == "application_step" else None),
                   step_status=((re.search(r"\b(rejected|declined|sanctioned|approved|disbursed|forwarded|accepted|in process|received|submitted)\b", t, re.I) or [None])[0] or "").lower() or None if cls == "application_step" else None,
                   anchor=anc, message_class=cls, class_why=why,
                   template_id=hit["template_id"] if hit else None, template_status=(hit or {}).get("lifecycle", {}).get("status"),
                   template_labels=(hit or {}).get("labels"), facts=facts, grade=("unreviewed" if hit else None), template_source=(hit or {}).get("_src"), generic_fields=generic or None,
                   read_by=(hit["_src"] if hit else ("not_read" if ((sms or m["kind"] == "email") and (money or cls in ("fact", "ambiguous"))) else None)),
                   shape=self.shape(t if sms else raw_email) if ((sms or m["kind"] == "email") and not hit and (money or cls in ("fact", "ambiguous"))) else None)
        self.out.append(rec)
        # registry proposals from structure (no personal text: only counts and pattern names)
        if sms and (not reg or not reg.get("institution")):
            p = self.props[ent]
            p["n"] += 1
            p["money"] += money
            if re.search(r"a/?c\w*.{0,20}[x*]+\d{3,4}.{0,80}\b(debited|credited)\b", t, re.I) and re.search(r"\b(avl|available|a/c) ?bal", t, re.I):
                p["alert_structure"] += 1
            so = re.search(r"[-–]\s*([A-Z][A-Za-z&.]*(?:\s+[A-Za-z&.]+){0,5}\s+(?:Bank|Finance|Ltd|Limited|Insurance|Society|Railways))\.?\s*$", t)
            if so:
                p["signoffs"][so[1].strip()] += 1


def _write_proposals(out_dir, props):
    proposals = []
    for e, p in sorted(props.items(), key=lambda kv: -kv[1]["n"]):
        inst = p["signoffs"].most_common(1)[0][0] if p["signoffs"] else None
        typ = "bank" if p["alert_structure"] >= 2 else None
        proposals.append(dict(entity=e, messages=p["n"], money_messages=p["money"], proposed_institution=inst,
                              proposed_type=typ, evidence=dict(account_alert_structure=p["alert_structure"],
                                                               signoff=dict(p["signoffs"].most_common(3))),
                              next_step="trai_header_list" if re.fullmatch(r"[A-Z0-9]{6}", e) else "llm"))
    json.dump(proposals, open(os.path.join(out_dir, "registry_proposals.json"), "w"), indent=1, ensure_ascii=False)


def _write_loop_queue(out_dir, out):
    """Learning-loop queue: unread money SMS and emails, grouped by channel + sender + masked shape. Returns the groups."""
    groups = collections.defaultdict(list)
    for r in out:
        if r["read_by"] == "not_read":
            groups[(r["kind"], r["sender_entity"], r["shape"])].append(r["msg_id"])
    with open(os.path.join(out_dir, "loop_queue.jsonl"), "w") as fh:
        for (kind, e, s), ids in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            fh.write(json.dumps(dict(kind=kind, sender_entity=e, shape=s, count=len(ids), msg_ids=ids,
                                     language=next(x["language"] for x in out if x["msg_id"] == ids[0]))) + "\n")
    return groups


def _coverage(out, groups, tstats):
    sms_out = [r for r in out if r["kind"] == "sms"]
    money_sms = [r for r in sms_out if r["money_like"]]
    cov = dict(
        sms=len(sms_out), emails=len(out) - len(sms_out),
        sms_sender_entities=len({r["sender_entity"] for r in sms_out}),
        sms_senders_unknown=len({r["sender_entity"] for r in sms_out if r["sender_status"] == "unknown"}),
        sms_senders_unknown_money=len({r["sender_entity"] for r in sms_out if r["sender_status"] == "unknown" and r["message_class"] not in ("none", "marketing")}),
        sms_senders_no_institution=len({r["sender_entity"] for r in sms_out if not r["institution"]}),
        sms_from_senders_no_institution=sum(1 for r in sms_out if not r["institution"]),
        money_sms=len(money_sms), money_sms_read=dict(collections.Counter(r["read_by"] for r in money_sms)),
        money_sms_read_by_template=sum(1 for r in money_sms if r["read_by"] not in (None, "not_read")),
        fact_or_ambiguous_sms_not_read=sum(1 for r in sms_out if r["read_by"] == "not_read"),
        money_sms_not_read=sum(1 for r in money_sms if r["read_by"] == "not_read"),
        loop_groups=len(groups), loop_groups_single=sum(1 for v in groups.values() if len(v) == 1),
        non_english_sms=sum(1 for r in sms_out if r["language"] != "en"),
        non_english_money_sms_not_read=sum(1 for r in money_sms if r["language"] != "en" and r["read_by"] == "not_read"),
        classes=dict(collections.Counter((r["kind"], r["message_class"]) for r in out).most_common()),
        regex_timeouts=tstats["regex_timeout"])
    cov["classes"] = {f"{k[0]}:{k[1]}": v for k, v in cov["classes"].items()}
    return cov


def run(ctx: NodeContext, *, registry="data/smart-human/registry/senders_registry_v1.jsonl",
        templates="data/smart-human/templates/library/templates_team_v1.jsonl",
        learned="data/smart-human/templates/library/templates_learned_v1.jsonl") -> None:
    """Entry point. ctx.run_dir is relative to the working directory (the runner chdirs there)."""
    O = os.path.join(ctx.run_dir, "n4")
    os.makedirs(O, exist_ok=True)
    t0 = time.time()
    lab = _Labeller(ctx.run_dir, registry, templates, learned)
    msgs = [json.loads(l) for l in open(os.path.join(ctx.run_dir, "n3", "messages.jsonl"))]
    for m in msgs:
        lab.label(m)
    out = lab.out

    with open(os.path.join(O, "labelled_messages.jsonl"), "w") as fh:
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    _write_proposals(O, lab.props)
    groups = _write_loop_queue(O, out)
    cov = _coverage(out, groups, lab.tstats)
    json.dump(cov, open(os.path.join(O, "coverage.json"), "w"), indent=1)
    json.dump(dict(node="N4", part="label", secs=round(time.time() - t0, 1), registry=registry, templates=templates,
                   templates_status="candidate (team library not yet reviewed; facts graded unreviewed)", coverage=cov),
              open(os.path.join(O, "n4_log.json"), "w"), indent=1)
    print(json.dumps(cov, indent=1))
