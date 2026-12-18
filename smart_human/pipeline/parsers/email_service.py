"""Deterministic parsers adapted from Arthvit/email-service.

The service itself searches Gmail and writes Firestore/GCS. This module keeps only the
text and PDF-text steps, so N4 and N6 can read known emails and documents before any LLM
fallback. Nothing here opens a network connection or a database.
"""
import re

from smart_human.pipeline.parsers import email_service_issuers as issuer_parsers

# --- shared text cleanup (loan closure + bureau HTML) ---

_LIGATURES = (
    ("\ufb00", "ff"), ("\ufb01", "fi"), ("\ufb02", "fl"), ("\ufb03", "ffi"),
    ("\ufb04", "ffl"), ("\ufb05", "st"), ("\ufb06", "st"),
)
_ACCOUNT_EDGE = '.,;:!?)(][}{<>"\'`'
PDF_CLOSURE_KEYWORD_RE = re.compile(
    r"("
    r"\bnocs?\b|"
    r"\bndc\b|"
    r"loan\s+closure|"
    r"closure\s+of\s+(?:the\s+)?loan(?:\s+account)?|"
    r"loan\s+account\s+clos(?:ure|ed)|"
    r"no[\s-]*objection\s+certificate|"
    r"no[\s-]*dues?\s+certificate|"
    r"no[\s-]*dues?\s+outstanding"
    r")",
    re.I,
)
LOAN_AGREEMENT_RE = re.compile(r"\b(?:loans?|agreements?)\b", re.I)
ACCOUNT_TOKEN_RE = re.compile(r"(?<!\S)(\S*\d{6,}\S*)(?!\S)")
LOAN_ACCOUNT_VICINITY_CHARS = 50

_CARD_LAST4 = r"(?:SBI\s+)?(?:Credit\s+)?Card(?:\s+no\.?)?\s+(?:ending(?:\s+with)?\s*)?(?:[Xx*]{1,12}\s*)?(\d{4})"
_SPENT_RE = re.compile(
    r"(?:Rs\.?|INR|₹|USD|EUR|GBP)\s*([\d,]+\.?\d*)\s+(?:was\s+)?spent\s+on\s+your\s+"
    + _CARD_LAST4
    + r"\s+at\s+(.+?)\s+on\s+"
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})"
    r"(?:\s+via\s+UPI\s*\(Ref\s*No\.?\s*(\d+)\))?",
    re.I,
)
_DECLINED_ATTEMPTED_RE = re.compile(
    r"transaction\s+of\s+(?:Rs\.?|INR|₹)\s*([\d,]+\.?\d*)\s+attempted\s+at\s+(.+?)\s+on\s+"
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\s+with\s+your\s+" + _CARD_LAST4,
    re.I,
)
_DECLINED_A_RE = re.compile(
    r"transaction\s+of\s+(?:Rs\.?|INR|₹)\s*([\d,]+\.?\d*)\s+on\s+(?:your\s+)?"
    + _CARD_LAST4
    + r"\s+at\s+(.+?)\s+(?:done\s+on\s+"
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\s+)?has\s+been\s+declined",
    re.I,
)
_DECLINED_B_RE = re.compile(
    r"transaction\s+done\s+at\s+(.+?)\s+for\s+(?:Rs\.?|INR|₹)?\s*([\d,]+\.?\d*)\s+on\s+"
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}).{0,200}?"
    r"(?:ending(?:\s+with)?\s*|Credit\s+Card\s+)(?:[Xx*]{1,12}\s*)?(\d{4})",
    re.I | re.S,
)
_GENERIC_SPENT_RE = re.compile(
    r"(?:Rs\.?|INR|₹)\s*([\d,]+\.?\d*)\s+(?:has been\s+|was\s+)?(?:spent|debited|charged)\b.{0,120}?"
    r"(?:credit card|card)(?:\s+no\.?)?(?:\s+ending(?:\s+with)?)?\s+(?:[Xx*]+\s*)?(\d{4})\b.{0,80}?"
    r"(?:\bat\s+|\bon\s+)([A-Za-z0-9][A-Za-z0-9 &*.'\-]{1,40}?)"
    r"(?:\s+on\s+(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4}))?",
    re.I | re.S,
)
_GENERIC_SPENT_CARD_FIRST_RE = re.compile(
    r"(?:credit card|card)(?:\s+no\.?)?(?:\s+ending(?:\s+with)?)?\s+(?:[Xx*]+\s*)?(\d{4})\b.{0,80}?"
    r"(?:Rs\.?|INR|₹)\s*([\d,]+\.?\d*).{0,60}?(?:\bat\s+)([A-Za-z0-9][A-Za-z0-9 &*.'\-]{1,40}?)"
    r"(?:\s+on\s+(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4}))?",
    re.I | re.S,
)
_TXN_LINE_RE = re.compile(
    r"^\s*(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4})\s+(.+?)\s+"
    r"((?:\d{1,3}(?:,\d{2,3})+|\d+)\.\d{2})\s*(CR|DR|Cr|Dr)?\s*$",
    re.I,
)
CRIF_ACCOUNT_RE = re.compile(
    r"Account Type:\s*(?P<account_type>.*?)\s*"
    r"Credit Grantor:\s*(?P<lender>.*?)\s*"
    r"Account #:\s*(?P<account_number>.*?)\s*"
    r"(?:Lender Type:|Info\. as of:)",
    re.S,
)


def clean_pdf_text(text):
    text = text or ""
    text = text.replace("\x00", "fi")
    for ligature, replacement in _LIGATURES:
        text = text.replace(ligature, replacement)
    text = text.replace("\xa0", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def html_to_text(text):
    raw = text or ""
    raw = re.sub(r"(?is)<script\b.*?>.*?</script>", " ", raw)
    raw = re.sub(r"(?is)<style\b.*?>.*?</style>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</p\s*>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = raw.replace("&nbsp;", " ").replace("&amp;", "&").replace("&#39;", "'")
    return re.sub(r"[ \t]+", " ", raw).strip()


def has_pdf_closure_keywords(text):
    return bool(PDF_CLOSURE_KEYWORD_RE.search(clean_pdf_text(text)))


def extract_loan_account_number(text):
    """Token with 6+ digits nearest a loan/agreement word, same rule as email-service."""
    if not text:
        return None
    best_account = None
    best_distance = None
    for keyword_match in LOAN_AGREEMENT_RE.finditer(text):
        start = max(0, keyword_match.start() - LOAN_ACCOUNT_VICINITY_CHARS)
        end = min(len(text), keyword_match.end() + LOAN_ACCOUNT_VICINITY_CHARS)
        window = text[start:end]
        keyword_center = (keyword_match.start() + keyword_match.end()) // 2
        for account_match in ACCOUNT_TOKEN_RE.finditer(window):
            account_start = start + account_match.start()
            account_end = start + account_match.end()
            account_center = (account_start + account_end) // 2
            distance = abs(account_center - keyword_center)
            if best_distance is None or distance < best_distance:
                token = account_match.group(1).strip().strip(_ACCOUNT_EDGE)
                if not token:
                    continue
                best_distance = distance
                best_account = token
    return best_account


def _last4(value):
    digits = re.sub(r"\D", "", value or "")
    return digits[-4:] if len(digits) >= 4 else None


def _number(value):
    if value is None:
        return None
    try:
        num = float(str(value).replace(",", "").strip())
    except ValueError:
        return None
    return int(num) if num.is_integer() else num


def _first(text, patterns):
    for pattern in patterns:
        match = re.search(pattern, text, re.I | re.S)
        if match:
            return match.group(1).strip()
    return None


def _hit(template_id, message_class, labels, facts=None, institution=None, sender_type=None):
    hit = dict(template_id=template_id, message_class=message_class, labels=labels, facts=facts)
    if institution:
        hit["institution"] = institution
    if sender_type:
        hit["sender_type"] = sender_type
    return hit


def _card_labels(declined):
    return dict(event_type="transaction", account_type="credit_card", direction="debit",
                payment_mode="card", status="failed" if declined else "completed")


def _card_facts(card, amount, merchant, date, ref, declined):
    facts = {"account_number": card}
    if amount is not None:
        facts["amt_transaction"] = amount
    if merchant:
        facts["party_name"] = re.sub(r"\s+", " ", merchant).strip(" .")
    if date:
        facts["date_transaction"] = date
    if ref:
        facts["ref_upi_ref"] = ref
    if declined:
        facts["failure_reason"] = "declined"
    return facts


def parse_sbi_card_alert(plain):
    """SBI transaction and decline alerts. Same regexes as email_parser/credit_card_parser/sbi_card.py."""
    plain = plain or ""
    match = _SPENT_RE.search(plain)
    if match:
        return _card_facts(match.group(2), match.group(1), match.group(3), match.group(4), match.group(5), False)
    match = _DECLINED_ATTEMPTED_RE.search(plain)
    if match:
        return _card_facts(match.group(4), match.group(1), match.group(2), match.group(3), None, True)
    match = _DECLINED_A_RE.search(plain)
    if match:
        return _card_facts(match.group(2), match.group(1), match.group(3), match.group(4), None, True)
    match = _DECLINED_B_RE.search(plain)
    if match:
        return _card_facts(match.group(4), match.group(2), match.group(1), match.group(3), None, True)
    extra = issuer_parsers.sbi_declined_c(plain)
    if extra and extra.get("card") and extra.get("amount"):
        return _card_facts(extra["card"], extra["amount"], extra["merchant"], extra["date"], None, True)
    return None


def parse_generic_card_alert(plain):
    plain = plain or ""
    if not re.search(r"\b(spent|debited|charged|declined)\b", plain, re.I):
        return None
    if re.search(r"\bdebit\s*card\b", plain, re.I) and not re.search(r"\bcredit\s*card\b", plain, re.I):
        return None  # a debit-card spend is a bank debit; the bank's own message carries it (a card row would double count)
    declined = bool(re.search(r"\bdeclined\b", plain, re.I))
    match = _GENERIC_SPENT_RE.search(plain)
    if match and not declined:
        return _card_facts(match.group(2), match.group(1), match.group(3), match.group(4), None, False)
    match = _GENERIC_SPENT_CARD_FIRST_RE.search(plain)
    if match and not declined:
        return _card_facts(match.group(1), match.group(2), match.group(3), match.group(4), None, False)
    return None


def parse_cibil_enquiry(html, plain):
    """CIBIL 'date of enquiry' mail: bank, purpose, date. Regexes from cibil_enquiry_parser.py."""
    source = html or ""
    bank = re.search(r"Bank Name\s*:\s*(.+?)(?=<)", source, re.I)
    purpose = re.search(r"Enquiry Purpose\s*:\s*(.+?)(?=<)", source, re.I)
    date = re.search(r"Date of Enquiry\s*:\s*(.+?)(?=<)", source, re.I)
    if not (bank and purpose and date):
        bank = re.search(r"Bank Name\s*:\s*(.+)", plain)
        purpose = re.search(r"Enquiry Purpose\s*:\s*(.+)", plain)
        date = re.search(r"Date of Enquiry\s*:\s*(.+)", plain)
    if not (bank and purpose and date):
        return None
    bank_name = re.sub(r"\s+", " ", bank.group(1)).strip()
    purpose_name = re.sub(r"\s+", " ", purpose.group(1)).strip()
    date_value = date.group(1).strip().split(" ")[0]
    if not bank_name or not purpose_name or not date_value:
        return None
    return _hit(
        "ES-CIBIL-ENQUIRY",
        "fact",
        dict(event_type="credit_update", account_type="credit_profile", direction="none"),
        dict(party_name=bank_name, product_name=purpose_name, date_enquiry=date_value),
    )


def parse_dispute_email(plain):
    """CRIF dispute mail body. Status phrases from dispute_status/crif_dispute.py."""
    if not re.search(r"IO Comments|Disputed Information", plain or "", re.I):
        return None
    comments = ""
    for pattern in (r"IO Comments-\s*“([^”]*)”", r"IO Comments-\s*'([^']+)'", r'IO Comments-\s*"([^"]+)"'):
        match = re.search(pattern, plain, re.I)
        if match:
            comments = match.group(1).strip()
            break
    status = "SUCCESS NO CHANGES" if "no changes are required to the records" in (plain or "").lower() else "PENDING"
    info = reason = ""
    match = re.search(r"Disputed Information\s*Reason\s*(.+)\n(.+)", plain or "")
    if match:
        info, reason = match.group(1).strip(), match.group(2).strip()
    facts = {"product_name": status}
    if comments:
        facts["failure_reason"] = comments[:180]
    if info:
        facts["party_name"] = info[:80]
    if reason:
        facts["ref_unknown"] = reason[:80]
    return _hit(
        "ES-CRIF-DISPUTE",
        "fact",
        dict(event_type="case_update", account_type="credit_profile", direction="none", alert_type="other"),
        facts,
    )


# Sender catalog from email-service: credit-card issuer domains (cc_utils.LENDER_CONFIG),
# loan-parser Gmail "from:" queries, and golden_profile institution tokens.
# A hit requires one of these senders. Body text alone never selects an institution.
_SENDER_CATALOG = (
    ("sbicard.com", "SBI Card", "card_issuer", "card"),
    ("bobcard.co.in", "BOB Card", "card_issuer", "card"),
    ("hdfcbank.", "HDFC", "bank", None),
    ("icicibank.com", "ICICI", "bank", None),
    ("axisbank.com", "Axis", "bank", None),
    ("idfcfirstbank.com", "IDFC", "bank", None),
    ("idfcfirst", "IDFC", "bank", None),
    ("kotak.com", "Kotak", "bank", None),
    ("yes.bank.in", "Yes Bank", "bank", None),
    ("yesbank.in", "Yes Bank", "bank", None),
    ("canarabank.com", "Canara", "bank", None),
    ("sbmbank.co.in", "SBM", "bank", None),
    ("rblbank.com", "RBL", "bank", None),
    ("indusind.com", "IndusInd", "bank", None),
    ("aubank.in", "AU Bank", "bank", None),
    ("federalbank.co.in", "Federal", "bank", None),
    ("bajajfinanceloans.in", "Bajaj", "lender", "loan"),
    ("bajajfinserv.in", "Bajaj", "lender", "loan"),
    ("kreditbee", "Krazybee", "lender", "loan"),
    ("kbnb", "Krazybee", "lender", "loan"),
    ("dmifinance", "DMI Finance", "lender", "loan"),
    ("mpokket", "mPokket", "lender", "loan"),
    ("navi.com", "Navi", "lender", "loan"),
    ("northernarc", "Northern Arc", "lender", "loan"),
    ("payufin.com", "PayU", "lender", "loan"),
    ("lazypay", "LazyPay", "lender", "loan"),
    ("chola.murugappa.com", "Cholamandalam", "lender", "loan"),
    ("iifl.com", "IIFL", "lender", "loan"),
    ("moneyview", "Moneyview", "lender", "loan"),
    ("piramal", "Piramal", "lender", "loan"),
    ("tvscredit", "TVS Credit", "lender", "loan"),
    ("herofincorp", "Hero FinCorp", "lender", "loan"),
    ("paytm.com", "Paytm", "lender", "loan"),
    ("cibil.com", "CIBIL", "bureau", None),
    ("crifhighmark.com", "CRIF", "bureau", None),
    ("experian.in", "Experian", "bureau", None),
)

_PROMO_RE = re.compile(
    r"\b(pre-approved|preapproved|apply now|limited period|offer valid|"
    r"congratulations|new offer|waiting in your account|instant disbursal)\b",
    re.I,
)
_TXN_AMOUNT_RE = re.compile(
    r"(?:has been |was )?(?:debited|credited|spent|charged|disbursed|paid)"
    r"(?:\s+(?:by|for|of|with))?\s*(?:rs\.?|inr|₹)?\s*([\d,]+\.?\d*)"
    r"|(?:rs\.?|inr|₹)\s*([\d,]+\.?\d*)\s+(?:has been\s+|was\s+)?(?:debited|credited|spent|charged|disbursed)",
    re.I,
)
_DUE_AMOUNT_RE = re.compile(
    r"(?:total\s+(?:amount\s+)?due|minimum\s+(?:amount\s+)?due|amount\s+due|emi(?:\s+of)?|premium(?:\s+of)?)"
    r"\s*[:\-]?\s*(?:rs\.?|inr|₹)?\s*([\d,]+\.?\d*)"
    r"|(?:rs\.?|inr|₹)\s*([\d,]+\.?\d*)\s+(?:is\s+)?due",
    re.I,
)
_BAL_RE = re.compile(
    r"(?:avl\.?\s*bal(?:ance)?|available\s+balance|clear\s+balance|new\s+balance)"
    r"\s*(?:is\s*)?[:\-]?\s*(?:rs\.?|inr|₹)?\s*([\d,]+\.?\d*)",
    re.I,
)
_ACCT_MASK_RE = re.compile(
    r"(?:\ba/?c\b|\baccount\b)(?:\s*(?:no\.?|number))?\s*[:\-]?\s*([xX*]{2,}\d{2,8}|\d{6,})",
    re.I,
)
_ACCT_ENDING_RE = re.compile(r"\baccount\s+ending(?:\s+with)?\s+(\d{2,4})\b", re.I)
_CARD_ENDING_RE = re.compile(
    r"\bcard(?:\s+no\.?|\s+number)?(?:\s+ending(?:\s+with)?)?\s+(?:[xX*]+\s*)?(\d{4})\b",
    re.I,
)
_ON_DATE_RE = re.compile(
    r"\bon\s+(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4})",
    re.I,
)
_DUE_DATE_RE = re.compile(
    r"(?:due\s*(?:date|on|by)?|pay\s+by|payment\s+due)\s*[:\-]?\s*"
    r"(\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4})",
    re.I,
)
_REF_RE = re.compile(r"\b(?:utr|rrn|ref(?:erence)?(?:\s*no\.?)?|upi\s*ref)\s*[:\-]?\s*([A-Z0-9]{6,})", re.I)
_PARTY_RE = re.compile(
    r"\b(?:towards|info\s*:)\s*([A-Za-z][A-Za-z0-9 &.'*/\-]{1,40}?)(?=\s+on\b|\s+ref\b|\s+utr\b|[.,]|$)",
    re.I,
)
_PARTY_SKIP = re.compile(r"^(your|the|a|an|account|bank|upi|inr|rs)\b", re.I)


def match_sender(sender):
    """Known email-service sender, or None. Matching is on the From address, not the body."""
    blob = (sender or "").lower()
    if not blob:
        return None
    for token, institution, sender_type, hint in _SENDER_CATALOG:
        if token in blob:
            return dict(institution=institution, sender_type=sender_type, hint=hint)
    return None


def _classify_signal(text):
    """Same priority as golden_profile.signals.classify_text, without the SMS-only phrases."""
    compact = " ".join((text or "").lower().split())
    if not compact:
        return None
    money_moved = bool(re.search(r"\b(credited|debited|overdue|past due|spent|disbursed)\b", compact))
    if _PROMO_RE.search(compact) and not money_moved:
        return None
    if re.search(r"\b(overdue|past due)\b", compact) and not re.search(r"\b(avoid|prevent) overdue\b", compact):
        return "overdue"
    if re.search(r"\b(thank you for your payment|payment received|payment has been received)\b", compact):
        return "payment_received"
    if re.search(r"\bloan payment\b", compact) and re.search(r"\bdue\b", compact):
        return "emi_due"
    if re.search(r"\bemi\b", compact) and re.search(r"\b(due|payable|will be debited|pay now)\b", compact) and not re.search(r"\bhas been debited\b", compact):
        return "emi_due"
    if re.search(r"\bemi\b", compact) and re.search(r"\b(debited|emi paid|has been paid)\b", compact) and not re.search(r"\bwill be debited\b", compact):
        return "emi_paid"
    if re.search(r"\b(instalment is due|installment is due)\b", compact):
        return "emi_due"
    if re.search(r"\b(has been disbursed|amount disbursed|loan disbursed|disbursed to your)\b", compact):
        return "loan_disbursal"
    if re.search(r"\bsalary\b", compact) and re.search(r"\b(credited|deposited)\b", compact) and "loan" not in compact:
        return "salary_credit"
    if re.search(r"\b(credit card)\b", compact) and re.search(
        r"\b(statement|total amount due|minimum amount due|payment due|your bill)\b", compact
    ):
        return "credit_card_bill"
    if re.search(r"\b(airtel|jio|vodafone|bsnl)\b", compact) and re.search(r"\b(bill|due)\b", compact):
        return "telecom_bill"
    if re.search(r"\b(electricity|water bill|gas bill|bescom|mseb)\b", compact) and re.search(r"\bbill\b", compact):
        return "utility_bill"
    if re.search(r"\b(premium due|insurance premium)\b", compact):
        return "insurance_premium"
    if re.search(r"\b(payment successful|successfully paid|paid successfully)\b", compact):
        return "bank_debit"
    if re.search(r"\b(bill of rs|your bill)\b", compact) and re.search(r"\bdue\b", compact):
        return "bill_due"
    if re.search(r"\b(bill generated|statement generated)\b", compact):
        return "bill_generated"
    if re.search(r"\b(credited|credit of)\b", compact):
        return "bank_credit"
    if re.search(r"\b(debited|debit of|spent|purchase of)\b", compact):
        return "bank_debit"
    return None


def _amount_token(match):
    if not match:
        return None
    raw = next((g for g in match.groups() if g), None)
    return raw.strip() if raw else None


def _account_last4(text):
    match = _ACCT_MASK_RE.search(text or "")
    if match:
        return _last4(match.group(1))
    match = _ACCT_ENDING_RE.search(text or "")
    if match:
        return _last4(match.group(1))
    match = _CARD_ENDING_RE.search(text or "")
    if match:
        return match.group(1)
    return None


def _account_type_for(signal, text, sender_info):
    if signal in ("emi_due", "emi_paid", "loan_disbursal", "overdue"):
        return "loan"
    if signal == "credit_card_bill":
        return "credit_card"
    if signal in ("telecom_bill", "utility_bill"):
        return "utility"
    if signal == "insurance_premium":
        return "insurance"
    if signal in ("bill_due", "bill_generated"):
        return "loan" if (sender_info or {}).get("hint") == "loan" else "utility"
    blob = text or ""
    if re.search(r"\bcredit card\b", blob, re.I) or _CARD_ENDING_RE.search(blob):
        return "credit_card"
    if re.search(r"\b(a/?c|account|savings)\b", blob, re.I):
        return "bank_account"
    if (sender_info or {}).get("hint") == "card":
        return "credit_card"
    if (sender_info or {}).get("hint") == "loan":
        return "loan"
    return "bank_account"


def parse_sender_email(subject, plain, sender):
    """Facts for a catalogued sender. Unknown senders stay unread so the LLM fallback still sees them."""
    who = match_sender(sender)
    if not who or who["sender_type"] == "bureau":
        return None
    text = ((subject or "") + "\n" + (plain or "")).strip()
    signal = _classify_signal(text)
    if not signal:
        return None
    payable = signal in (
        "emi_due", "bill_generated", "bill_due", "credit_card_bill", "overdue",
        "utility_bill", "telecom_bill", "insurance_premium",
    )
    amount = _amount_token(_DUE_AMOUNT_RE.search(text) if payable else None) or _amount_token(_TXN_AMOUNT_RE.search(text))
    if amount is None:
        return None
    account_type = _account_type_for(signal, text, who)
    if signal in ("bank_credit", "salary_credit", "loan_disbursal"):
        direction = "credit"
    elif signal == "payment_received" and account_type == "credit_card":
        direction = "credit"  # a payment INTO the card (the bill paid), not a card spend
    elif signal in ("bank_debit", "emi_paid", "payment_received"):
        direction = "debit"
    else:
        direction = "none"
    event = "transaction" if direction in ("debit", "credit") and signal not in ("overdue",) else (
        "alert" if signal == "overdue" else "bill" if payable else "transaction"
    )
    if payable:
        event = "alert" if signal == "overdue" else "bill"
        direction = "none"
    labels = dict(event_type=event, account_type=account_type, direction=direction)
    if event == "transaction":
        labels["status"] = "completed"
        if account_type == "credit_card":
            labels["payment_mode"] = "card"
        elif re.search(r"\bupi\b", text, re.I):
            labels["payment_mode"] = "upi"
        elif re.search(r"\bneft\b", text, re.I):
            labels["payment_mode"] = "neft"
        elif re.search(r"\bimps\b", text, re.I):
            labels["payment_mode"] = "imps"
    facts = {}
    if event == "transaction":
        facts["amt_transaction"] = amount
    else:
        facts["amt_due"] = amount
    account = _account_last4(text) or issuer_parsers.card_last4_from_text(text, sender)
    if account:
        facts["account_number"] = account
    balance = _BAL_RE.search(text)
    if balance:
        facts["amt_available_balance"] = balance.group(1)
    when = _ON_DATE_RE.search(text) or _DUE_DATE_RE.search(text)
    if when:
        facts["date_transaction" if event == "transaction" else "date_due"] = when.group(1)
    ref = _REF_RE.search(text)
    if ref:
        facts["ref_upi_ref" if labels.get("payment_mode") == "upi" else "ref_unknown"] = ref.group(1)
    party = _PARTY_RE.search(text)
    if party and not _PARTY_SKIP.match(party.group(1).strip()):
        facts["party_name"] = re.sub(r"\s+", " ", party.group(1)).strip(" .")
    slug = re.sub(r"[^A-Z0-9]+", "-", who["institution"].upper()).strip("-")
    return _hit(
        "ES-" + slug + "-" + signal.upper().replace("_", "-"),
        "fact",
        labels,
        facts,
        institution=who["institution"],
        sender_type=who["sender_type"],
    )


def parse_support_email(plain, sender):
    """A lender support reply. Thread storage stays in email-service; here we only classify the mail."""
    if not re.search(r"\b(ticket|case id|sr number|service request)\b", plain or "", re.I):
        return None
    if not re.search(r"bank|financ|card|lend|credit|loan", (sender or "") + " " + (plain or "")[:400], re.I):
        return None
    return _hit(
        "ES-LENDER-THREAD",
        "application_step",
        dict(event_type="case_update", account_type="loan", direction="none"),
        None,
    )


def parse_email(subject, body, sender):
    """Return a template-shaped hit for a known email, or None when the LLM/template loop should see it."""
    html = body or ""
    plain = issuer_parsers.strip_quoted_reply(html_to_text(subject or "") + "\n" + html_to_text(html))
    joined = ((subject or "") + "\n" + html)
    sender_l = (sender or "").lower()
    if "cibil" in sender_l or re.search(r"date of enquiry", joined, re.I):
        hit = parse_cibil_enquiry(joined, plain)
        if hit:
            return hit
    card = None
    if "sbicard" in sender_l or re.search(r"\bSBI\b", plain):
        card = parse_sbi_card_alert(plain)
    if card is None:
        card = parse_generic_card_alert(plain)
    if card and card.get("amt_transaction") and card.get("account_number"):
        declined = card.get("failure_reason") == "declined"
        return _hit("ES-CARD-ALERT", "fact", _card_labels(declined), card)
    dispute = parse_dispute_email(plain)
    if dispute:
        return dispute
    sender_hit = parse_sender_email(subject, plain, sender)
    if sender_hit:
        return sender_hit
    return parse_support_email(plain, sender)


def parse_experian_accounts(text):
    start = re.search(r"CREDIT ACCOUNT INFORMATION DETAILS", text)
    if not start:
        return []
    chunk_text = text[start.end():]
    end = re.search(r"CONTACTING US", chunk_text)
    if end:
        chunk_text = chunk_text[: end.start()]
    chunks = re.split(r"\bAcct\s+\d+", chunk_text)
    results = []
    for i in range(1, len(chunks)):
        chunk = chunks[i].strip()
        prev_lines = chunks[i - 1].strip().splitlines()
        lender = ""
        for line in reversed(prev_lines):
            if line.strip():
                lender = line.strip()
                break
        acct_number = re.search(r"Account Number\s+(\S+).*?Date Reported", chunk, re.S)
        acct_type = re.search(r"Loan Type(.*?)EMI", chunk, re.S)
        if not (acct_number and acct_type):
            continue
        account_number = acct_number.group(1).strip()
        account_type = " ".join(acct_type.group(1).strip().split())
        if "http://pd4ml.com" in lender:
            lender = lender.split("http://pd4ml.com", 1)[-1].strip()
        if lender.startswith(account_type):
            lender = lender[len(account_type):].strip()
        results.append(dict(lender=lender, account_last4=_last4(account_number), account_type=account_type))
    return results


def parse_crif_accounts(text):
    rows = []
    for match in CRIF_ACCOUNT_RE.finditer(text):
        rows.append(dict(
            lender=match.group("lender").strip(),
            account_type=match.group("account_type").strip(),
            account_last4=_last4(match.group("account_number")),
        ))
    return rows


def parse_credit_report(text):
    cleaned = clean_pdf_text(text)
    bureau = None
    if re.search(r"\bCRIF\b", cleaned, re.I):
        bureau = "CRIF"
    elif re.search(r"\bExperian\b", cleaned, re.I):
        bureau = "Experian"
    elif re.search(r"\b(CIBIL|TransUnion)\b", cleaned, re.I):
        bureau = "CIBIL"
    score = _first(cleaned, (
        r"300-900\s*(\d{3})",
        r"Credit Score\s*[:\-]?\s*(\d{3})",
        r"(\d{3})\s*Score",
    ))
    report_date = _first(cleaned, (
        r"Report Created\s*:?\s*(\d{2}-\d{2}-\d{4})",
        r"Date of Issue\s*:?\s*(\d{2}-\d{2}-\d{4})",
    ))
    accounts = parse_crif_accounts(cleaned) if bureau == "CRIF" else parse_experian_accounts(cleaned)
    if bureau == "CIBIL" or (bureau is None and re.search(r"Account Type:", cleaned)):
        accounts = accounts or parse_crif_accounts(cleaned)
    fields = {}
    if bureau:
        fields["bureau"] = bureau
    if report_date:
        fields["report_date"] = report_date
    if score:
        fields["score"] = _number(score)
    if accounts:
        fields["accounts_total"] = len(accounts)
        fields["accounts"] = accounts
    return fields or None


def _money_field(text, patterns):
    raw = _first(text, patterns)
    return _number(raw) if raw else None


def parse_card_transactions(text):
    rows = []
    for line in (text or "").splitlines():
        match = _TXN_LINE_RE.match(line.strip())
        if not match:
            continue
        desc = re.sub(r"\s+", " ", match.group(2)).strip(" -")
        if re.search(r"total|previous balance|credit limit|minimum amount|statement date", desc, re.I):
            continue
        marker = (match.group(4) or "")
        cr = marker.upper().startswith("CR") or bool(re.search(r"\b(payment|credit)\b", desc, re.I))
        rows.append(dict(date=match.group(1), description=desc[:80], amount=_number(match.group(3)),
                         cr_dr="CR" if cr else "DR"))
    return rows


def parse_card_statement(text):
    cleaned = clean_pdf_text(text)
    flat = re.sub(r"\s+", " ", cleaned)
    last4 = _first(flat, (
        r"(?:card (?:number|no\.?)|card ending(?: with)?)\s*[:#]?\s*(?:[Xx*\s]+)?(\d{4})\b",
        r"\b[Xx*]{2,}\s*(\d{4})\b",
    ))
    fields = {}
    if not last4:
        last4 = issuer_parsers.card_last4_from_text(cleaned, "")
    if last4:
        fields["card_last4"] = last4
    holder = _first(flat, (r"card\s*holder(?:\s*name)?\s*[:\-]\s*([A-Za-z][A-Za-z .]{2,40}?)(?:\s{2}|card|statement)",))
    if holder:
        fields["card_holder_name"] = holder.strip()
    for key, patterns in (
        ("statement_date", (r"statement date\s*[:\-]?\s*(\d{1,2}[-/ ][A-Za-z0-9]{2,9}[-/ ]\d{2,4})",)),
        ("payment_due_date", (r"payment due date\s*[:\-]?\s*(\d{1,2}[-/ ][A-Za-z0-9]{2,9}[-/ ]\d{2,4})",)),
    ):
        value = _first(flat, patterns)
        if value:
            fields[key] = value
    for key, patterns in (
        ("total_amount_due", (r"total (?:amount )?due\s*[:\-]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+\.\d{2})",)),
        ("minimum_amount_due", (r"minimum (?:amount )?due\s*[:\-]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+\.\d{2})",)),
        ("credit_limit", (r"credit limit\s*[:\-]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+\.\d{2})",)),
        ("available_credit", (r"available credit(?: limit)?\s*[:\-]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+\.\d{2})",)),
        ("previous_balance", (r"previous balance\s*[:\-]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+\.\d{2})",)),
        ("payments_credits", (r"payments?\s*(?:/|and)\s*credits?\s*[:\-]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+\.\d{2})",)),
        ("purchases_charges", (r"purchases?\s*(?:/|and)\s*charges?\s*[:\-]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+\.\d{2})",)),
        ("fees_taxes", (r"fees?\s*(?:/|and)\s*taxes?\s*[:\-]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+\.\d{2})",)),
    ):
        value = _money_field(flat, patterns)
        if value is not None:
            fields[key] = value
    txns = parse_card_transactions(cleaned)
    if txns:
        fields["transactions"] = txns
    issuer = _first(cleaned[:1500], (r"\b(SBI Card|HDFC Bank|ICICI Bank|Axis Bank|Kotak Mahindra Bank|YES BANK|IDFC FIRST Bank)\b",))
    if issuer:
        fields["issuer"] = issuer
    return fields or None


def _id_last4(token):
    """Last 4 of a loan number as the bureau prints it: alphanumeric IDs ('KB260820FNIHF', bureau 'LYBL') end in letters, so
    their last 4 characters, not the last 4 digits (which would be a date inside the ID)."""
    t = re.sub(r"[^A-Za-z0-9]", "", token or "")
    if not t:
        return None
    return t[-4:].upper() if re.search(r"[A-Za-z]", t[-4:]) else _last4(t)


_KFS_FREQ = r"(Monthly|Weekly|Fortnightly|Daily|Quarterly|Bullet)"


def parse_rbi_kfs(flat):
    """RBI Key Fact Statement (digital lending / KFS directions): every regulated lender prints the same numbered rows, so
    one reader serves all of them. Returns {} when the document is not a KFS."""
    if not re.search(r"Key Fact Statement|Sanctioned Loan Amount|Loan Proposal\s*/\s*Account No", flat, re.I):
        return {}
    f = {"document_subtype": "sanction (key fact statement)"}
    m = re.search(r"Loan Proposal\s*/\s*Account No\.?\s*:?\s*([A-Za-z0-9][A-Za-z0-9-]{5,})", flat, re.I)
    if m:
        f["loan_account_number"] = m[1]
        f["loan_account_last4"] = _id_last4(m[1])
    m = (re.search(r"Sanctioned Loan Amount\s*\((?:in Rupees|INR|Rs\.?)\).{0,120}?Total Amount\s*[-:]?\s*([\d,]+(?:\.\d+)?)", flat, re.I)
         or re.search(r"Sanctioned Loan Amount\s*\((?:in Rupees|INR|Rs\.?)\)\s*:?\s*(?:Rs\.?|INR|₹)?\s*([\d,]+(?:\.\d+)?)", flat, re.I))
    if m:
        f["sanctioned_amount"] = _number(m[1])
    m = re.search(r"\bDate\s*:\s*(\d{4}-\d{2}-\d{2})", flat)
    if m:
        f["sanction_date"] = m[1]
    m = re.search(r"Loan Term\s*\((?:in )?months\)\s*:?\s*(\d{1,3})", flat, re.I)
    if m:
        f["tenure_months"] = _number(m[1])
    # instalment row: '<frequency> <number of instalments> <instalment amount>'
    m = re.search(r"Instalment details.{0,400}?\b" + _KFS_FREQ + r"\s+(\d{1,3})\s+([\d,]+(?:\.\d+)?)\b", flat, re.I)
    if m:
        f["repayment_frequency"], f["instalments"] = m[1].lower(), _number(m[2])
        if m[1].lower() == "monthly":
            f["current_emi"] = _number(m[3])
        else:
            f["instalment_amount"] = _number(m[3])
    m = re.search(r"Interest rate \(%\) and type\s*(?:\([^)]*\))?\**\s*([\d.]+)\s*%", flat, re.I)
    if m and 0 < float(m[1]) < 100:
        f["rate_of_interest"] = float(m[1])
    m = re.search(r"Annual Percentage Rate\s*(?:\(APR\))?\s*\(%(?: Per Annum)?\)\s*\**\s*([\d.]+)\s*%", flat, re.I)
    if m and 0 < float(m[1]) < 500:
        f["apr"] = float(m[1])
    m = re.search(r"Net disbursed amount\s*(?:\([\d\s\-+]+\))?\s*\((?:in Rupees|INR)\)\s*:?\s*([\d,]+(?:\.\d+)?)", flat, re.I)
    if m:
        f["net_disbursed_amount"] = _number(m[1])
    # the first figure after the label that can be a total (not a row number: at least the sanctioned amount)
    for m in re.finditer(r"Total amount to be paid by the borrower\s*(?:\([^)]*\))?\s*(?:\((?:in Rupees|INR)\))?\s*:?\s*([\d,]{3,}(?:\.\d+)?)", flat, re.I):
        v = _number(m[1])
        if v and (not f.get("sanctioned_amount") or v >= f["sanctioned_amount"]):
            f["total_repayable"] = v
            break
    # cross-checks: the instalments must roughly add up to the total repayable; an EMI at or above the loan is misread
    if f.get("current_emi") and f.get("sanctioned_amount") and f["current_emi"] >= f["sanctioned_amount"]:
        f.pop("current_emi")
    if f.get("current_emi") and f.get("instalments") and f.get("total_repayable"):
        if abs(f["current_emi"] * f["instalments"] - f["total_repayable"]) > max(50, 0.03 * f["total_repayable"]):
            f["kfs_check"] = f"EMI x instalments {f['current_emi'] * f['instalments']:.0f} != total repayable {f['total_repayable']:.0f}"
    return f


def parse_loan_document(text, issuer=None):
    flat = re.sub(r"\s+", " ", clean_pdf_text(text))
    kfs = parse_rbi_kfs(flat)
    account = _first(flat, (
        r"LOAN ID\s*/\s*SERIAL ID\s*(\S+)",
        r"\b(DMI\s*\d{6,})\b",
        r"loan account (?:number|no\.?)\s*[:\-]?\s*([A-Za-z0-9-]{6,})",
    ))
    if not account:
        account = extract_loan_account_number(flat)
    fields = {}
    lender = issuer
    if re.search(r"KRAZYBEE|KREDITBEE|KBNBFC", flat, re.I):
        lender = lender or "KRAZYBEE"
    if re.search(r"\bDMI\b", flat):
        lender = lender or "DMI FINANCE"
    if lender:
        fields["lender"] = lender
    if re.search(r"sanction|key fact|loan agreement", flat, re.I):
        fields["document_subtype"] = "sanction"
    elif re.search(r"amorti[sz]ation", flat, re.I):
        fields["document_subtype"] = "amortization schedule"
    elif re.search(r"interest certificate", flat, re.I):
        fields["document_subtype"] = "interest certificate"
    if account:
        fields["loan_account_last4"] = _id_last4(account) or account
    fields.update({k: v for k, v in kfs.items() if v not in (None, "")})  # the KFS rows are the authority when present
    amount = None if kfs.get("sanctioned_amount") else _money_field(flat, (
        r"Loan Amount INR\s*([\d,]+(?:\.\d+)?)",
        r"Sanction(?:ed)? Amount\s*[:\-]?\s*(?:INR|Rs\.?)?\s*([\d,]+(?:\.\d+)?)",
        r"principal amount\s*[:\-]?\s*(?:INR|Rs\.?)?\s*([\d,]+(?:\.\d+)?)",
    ))
    if amount is not None and "sanctioned_amount" not in fields:
        fields["sanctioned_amount"] = amount
    emi = _money_field(flat, (
        r"Amount of EMI Payable INR\s*([\d,]+(?:\.\d+)?)",
        # 'EMI: Rs 4,500' / 'EMI Amount INR 4500', never 'No. of EMI 24' or 'EMI 12 of 24' (counts, not amounts)
        r"(?<!no\. of )(?<!number of )(?<!no of )\bEMI\b(?:\s*amount)?\s*[:\-]?\s*(?:INR|Rs\.?|₹)\s*([\d,]+(?:\.\d+)?)",
        r"(?<!no\. of )(?<!number of )(?<!no of )\bEMI\b(?:\s*amount)?\s*[:\-]\s*([\d,]{3,}(?:\.\d+)?)(?!\s*(?:of|/)\s*\d)",
    ))
    if emi is not None and "current_emi" not in fields and (fields.get("sanctioned_amount") is None or emi < fields["sanctioned_amount"]):
        fields["current_emi"] = emi  # an EMI at or above the loan amount was misread
    tenure = _first(flat, (
        r"Tenure of Loan\s*\(In Months\)\s*(\d+)",
        r"Tenor\s*\(Months\)\s*(\d+)",
        r"\btenure\s*[:\-]?\s*(\d+)\s*months",
    ))
    if tenure and "tenure_months" not in fields:
        fields["tenure_months"] = _number(tenure)
    rate = _money_field(flat, (
        r"Annualized Fixed Rate of Interest\s*:?\s*([\d.]+)\s*%",
        r"(?:rate of interest|interest rate|ROI)\s*[:\-]?\s*([\d.]+)\s*%",
    ))
    if rate is not None and "rate_of_interest" not in fields and 0 < rate < 100:
        fields["rate_of_interest"] = rate
    apr = _money_field(flat, (
        r"Annual Percentage Rate\s*% Per Annum\s*([\d.]+)",
        r"\bAPR\b\s*[:\-]?\s*([\d.]+)\s*%",
    ))
    if apr is not None and "apr" not in fields and 0 < apr < 500:  # a percentage, never a year
        fields["apr"] = apr
    fees = _money_field(flat, (r"Processing Fees?\s*(?:INR|Rs\.?)?\s*([\d,]+(?:\.\d+)?)",))
    if fees is not None and fees >= 10:  # '1' is a row number or a footnote mark, not a fee
        fields["processing_fees"] = fees
    issuer_parsers.apply_lender_fields(flat, fields, issuer)
    for k, lo, hi in (("apr", 0, 500), ("rate_of_interest", 0, 100), ("processing_fees", 10, None)):
        v = fields.get(k)
        if isinstance(v, (int, float)) and (v <= lo or (hi and v >= hi)):
            fields.pop(k)  # a lender rule read a year or a row number
    return fields or None


def parse_closure_document(text, issuer=None):
    cleaned = clean_pdf_text(text)
    if not has_pdf_closure_keywords(cleaned):
        return None
    account = extract_loan_account_number(cleaned)
    fields = dict(document_kind="loan closure", document_subtype="closure / noc")
    if issuer:
        fields["issuer"] = issuer
    lender = _first(cleaned[:800], (r"\b([A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+){0,3} (?:Bank|Finance|Limited))\b",))
    if lender and "issuer" not in fields:
        fields["issuer"] = lender
    if account:
        fields["loan_account_last4"] = _last4(account)
    return fields


def parse_document(kind, text, issuer=None, subtype=None):
    """Fields for one already-extracted document. None when this parser has nothing to say."""
    if not text:
        return None
    closure = parse_closure_document(text, issuer) if (
        subtype == "loan closure" or has_pdf_closure_keywords(text)
    ) else None
    if kind == "credit_report":
        return parse_credit_report(text)
    if kind == "card_statement":
        return parse_card_statement(text)
    if kind == "loan_document":
        fields = parse_loan_document(text, issuer) or {}
        # a key fact statement or sanction letter mentions NOCs and closure in its terms; it is not a closure letter
        if closure and not str(fields.get("document_subtype") or "").startswith("sanction"):
            fields["document_subtype"] = "closure / noc"
            for key, value in closure.items():
                fields.setdefault(key, value)
        return fields or None
    if closure and kind in ("other", "loan_document"):
        return closure
    return None


def merge_fields(parsed, llm_fields):
    """Union of the code-parsed fields and the LLM's. Code wins on a conflict (it read the text by rule);
    for a list the longer one wins (the LLM often reads more statement lines than a partial parser).
    Lets a half-parsed document keep what code already found, and lets the LLM fill only the gaps."""
    out = dict(llm_fields or {})
    for k, v in (parsed or {}).items():
        if v in (None, "", [], {}):
            continue
        if isinstance(v, list) and isinstance(out.get(k), list) and len(out[k]) > len(v):
            continue
        out[k] = v
    return out


def _txn_like_lines(text):
    return sum(1 for line in (text or "").splitlines() if _TXN_LINE_RE.match(line.strip()))


def document_is_complete(kind, text, fields):
    """True when the deterministic fields are enough to skip the LLM for this document."""
    fields = fields or {}
    if kind == "credit_report":
        return fields.get("score") is not None and bool(fields.get("report_date") or fields.get("bureau"))
    if kind == "card_statement":
        if not fields.get("card_last4") or fields.get("total_amount_due") is None:
            return False
        if fields.get("payment_due_date") in (None, "") or fields.get("minimum_amount_due") is None:
            return False  # the two fields a due reminder needs: without them the LLM reads the statement
        found = _txn_like_lines(text)
        got = fields.get("transactions") or []
        if found >= 3 and len(got) < min(3, found):
            return False
        return True
    if kind == "loan_document":
        keys = [k for k in ("loan_account_last4", "sanctioned_amount", "current_emi", "rate_of_interest", "apr")
                if fields.get(k) not in (None, "")]
        if fields.get("document_subtype") == "closure / noc" and (fields.get("loan_account_last4") or fields.get("issuer")):
            return True
        return len(keys) >= 2
    if fields.get("document_kind") == "loan closure":
        return bool(fields.get("loan_account_last4") or fields.get("issuer"))
    return False
