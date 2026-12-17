"""Helpers for the N7 'who is this business' LLM fallback: order the queue by money, vet answers."""

ROLES = {"merchant", "lender", "bank", "biller", "insurer", "investment platform", "payment aggregator", "platform", "government", "employer", "person", "unknown"}


def order_by_value(counts, rupees):
    """Names sorted so the budget is spent where the money is: most rupees first, then most rows, then name."""
    return sorted(counts, key=lambda n: (-(rupees.get(n) or 0), -(counts.get(n) or 0), n))


def clean_answer(r, known_categories):
    """One LLM answer -> a safe record, or None when it is unusable. An unknown role or a category outside the
    taxonomy is downgraded to 'unknown' rather than written into the shared merchant registry."""
    if not isinstance(r, dict) or not str(r.get("name") or "").strip():
        return None
    role = str(r.get("role") or "").strip().lower()
    cat = r.get("category")
    return dict(name=r["name"], role=role if role in ROLES else "unknown",
                category=cat if cat in known_categories else "unknown", evidence=(str(r.get("evidence") or "")[:300] or None))


_PRIVATE = __import__("re").compile(r"\d{3,}|/|@|\bx{2,}\d", __import__("re").I)


def sendable(name):
    """Names that may go to the LLM and into the shared registry: no account digits, handles or narration fragments."""
    return bool(name) and not _PRIVATE.search(name)


def match_sent(answer_name, sent):
    """The sent name an answer refers to: exact, else the same letters ignoring case and punctuation."""
    if answer_name in sent:
        return answer_name
    k = "".join(ch for ch in str(answer_name).lower() if ch.isalnum())
    return next((n for n in sent if "".join(ch for ch in n.lower() if ch.isalnum()) == k), None)


def unanswered(batch, answers):
    return [n for n in batch if n not in answers]
