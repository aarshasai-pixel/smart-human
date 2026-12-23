"""IDs (00_SYSTEM §5.1): every citable object has a stable, deterministic ID.

Raw IDs come from the data's own stable keys (the same input gives the same ID on a rerun, P12). Run IDs (calc:, count:,
find:, q:) are counters within one run; ref: IDs are global because the reference cache is shared across runs.
Prefixes added over §5.1 by the closed specs: txn: (T3 §4), count: and chk: (T6 check 2), q: (T1 query ids).
"""
import hashlib
import re
import threading

RAW_PREFIXES = ("sms", "email", "doc", "bureau", "app")
ALL_PREFIXES = RAW_PREFIXES + ("txn", "fact", "page", "user", "calc", "count", "ref", "howto", "find", "chk", "q")


def prefix(any_id):
    return str(any_id).split(":", 1)[0] if ":" in str(any_id) else ""


def short_hash(s, n=12):
    return hashlib.sha1(str(s).encode()).hexdigest()[:n]


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-") or "x"


def sms_id(user, seq):
    return f"sms:{user}:{seq:06d}"


def email_id(user, message_id):
    return f"email:{user}:{short_hash(message_id)}"


def doc_id(file_hash, page):
    return f"doc:{file_hash}#p{page}"


def bureau_id(report_key, lender, last4, n):
    return f"bureau:{slug(report_key)}/{slug(lender)}-{last4 or 'na'}-{n}"


def app_id(table, key):
    return f"app:{table}/{slug(key)}"


def txn_id(row_id):
    return f"txn:{row_id}"


class Counter:
    """Per-run counters for run-scoped IDs: calc:<run>/<n>, count:<run>/<n>, q:<user>:<nnnn>.

    tag: set when several processes serve one run at once (the HTTP service). Each process numbers its own IDs under a
    random tag (calc:<run>/<tag>-<n>, q:<user>:<tag>-<nnnn>), so two processes never hand out the same ID."""

    def __init__(self, run_id, user_id, start=None, tag=""):
        self.run_id, self.user_id, self.tag = run_id, user_id, tag
        self.n = dict(start or {})
        self.lock = threading.Lock()

    def next(self, kind):
        with self.lock:
            self.n[kind] = self.n.get(kind, 0) + 1
            n = self.n[kind]
        t = f"{self.tag}-" if self.tag else ""
        if kind == "q":
            return f"q:{self.user_id}:{t}{n:04d}"
        return f"{kind}:{self.run_id}/{t}{n}"

    def state(self):
        return dict(self.n)
