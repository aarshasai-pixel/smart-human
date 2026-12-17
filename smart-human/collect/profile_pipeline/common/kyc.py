"""The user's identity: one private store for every node, <user>/_private/kyc.json (N6 v1 spec, 2.1).

Every node reads and writes it through this module, never by opening the file. A value is normalised, then merged: a value already there gains the
new source and is never duplicated; its tier can only rise (candidate -> holder); a node never overwrites or deletes a value.

Tiers:
  holder     the user's identity: from the GoodScore APIs, or from a document whose holder is the user. holder() returns only these.
  candidate  seen in the user's mail but not shown to be his (a spouse's statement prints the spouse's date of birth). Used only to try PDF passwords.

Fields (lists of {value, tier, sources[], ...}):
  names, pans, dobs (ISO), emails, mobiles (10 digits), national_ids, passwords (with scope)
  customer_ids, account_numbers: {issuer: [entry]}
  pdf_unlock: the consent block a user gave (kept as given).
  family: the people a document names beside the user (nominee, father, spouse, joint holder, co-borrower ...):
          [{name, relations[], tier, sources[], dobs[], mobiles[], pans[]}]; holder tier when stated in the user's own document. Never the user's
          identity (holder() leaves them out); their names, dates of birth and mobiles are tried as PDF passwords (a statement sent for a spouse).
  password_rules: how an issuer builds its PDF password, as components (no values): [{issuer, components[], status (stated | worked),
          count, sources[]}]. Read from an email's own words ("last five digits of the mobile and DOB in DDMMYY") or learned from a password
          that opened a file; tried first for that issuer's next file.

Writers, with their source tags: N1 (api:user_details, api:registered_phones, consent:pdf_unlock), N6 (doc:<id>:p<page>:l<line>, sms:<id>,
email_body:<id>); later N8/N5A (bureau:..., ledger:...) and the app (user).
Values never reach a log or a report: callers report counts().

The store replaces _private/kyc_api.json. A folder that has only kyc_api.json is read through it (its values become holder-tier api:user_details),
and the first save writes kyc.json; kyc_api.json itself is left in place.
"""
import hashlib, json, os, re, tempfile

from profile_pipeline.ingest.n1_user_details import EMAIL_RE, PAN_RE, norm_dob, norm_phone

VERSION = 1
LISTS = ("names", "pans", "dobs", "emails", "mobiles", "national_ids", "passwords")
OTHER = ("family", "password_rules")
FAMILY_FIELDS = ("dobs", "mobiles", "pans")
BY_ISSUER = ("customer_ids", "account_numbers")
TIERS = ("candidate", "holder")  # in rising order


def path(udir):
    return os.path.join(str(udir), "_private", "kyc.json")


def legacy_path(udir):
    return os.path.join(str(udir), "_private", "kyc_api.json")


def norm(field, value):
    """The stored form of a value, or None when it is not a valid value of that field."""
    if value is None or isinstance(value, bool):
        return None
    s = re.sub(r"\s+", " ", str(value)).strip()
    if not s:
        return None
    if field == "mobiles":
        return norm_phone(s)
    if field == "dobs":
        return norm_dob(s)
    if field == "pans":
        s = s.upper()
        return s if PAN_RE.fullmatch(s) else None
    if field == "emails":
        s = s.lower()
        return s if EMAIL_RE.match(s) else None
    if field == "names":
        return s if not re.search(r"\d", s) else None
    if field in ("national_ids", "customer_ids", "account_numbers"):
        return re.sub(r"\s", "", s)
    return s


def empty():
    return dict(version=VERSION, **{k: [] for k in LISTS + OTHER}, **{k: {} for k in BY_ISSUER})


def _from_legacy(old):
    """kyc_api.json (n1_pull / n1_ingest format) as a store."""
    st = Store.__new__(Store)
    st.data, st.changed = empty(), False
    src = "api:user_details"
    for f in ("names", "pans", "dobs", "emails"):
        for v in old.get(f) or []:
            st.add(f, v, "holder", src)
    if old.get("pdf_unlock"):
        st.data["pdf_unlock"] = old["pdf_unlock"]
    return st.data


class Store:
    """A user's store in memory: add() as often as needed, then save() once."""

    def __init__(self, udir):
        self.udir, self.changed = str(udir), False
        p, lp = path(udir), legacy_path(udir)
        if os.path.exists(p):
            self.data = json.load(open(p))
        elif os.path.exists(lp):
            self.data, self.changed = _from_legacy(json.load(open(lp))), True
        else:
            self.data = empty()
        for k in LISTS + OTHER:
            self.data.setdefault(k, [])
        for k in BY_ISSUER:
            self.data.setdefault(k, {})

    def _entries(self, field, issuer=None):
        if field in BY_ISSUER:
            if not issuer:
                raise ValueError(f"{field} needs an issuer")
            return self.data[field].setdefault(issuer, [])
        if field not in LISTS:
            raise ValueError(f"unknown field {field}")
        return self.data[field]

    def add(self, field, value, tier, source, issuer=None, **extra):
        """Merge one value. Returns 'new', 'raised' (candidate -> holder), 'source' (a new source only), 'known' or 'invalid'."""
        if tier not in TIERS:
            raise ValueError(f"unknown tier {tier}")
        v = norm(field, value)
        if v is None:
            return "invalid"
        entries = self._entries(field, issuer)
        key = (v, extra.get("scope")) if field == "passwords" else v
        e = next((e for e in entries if ((e["value"], e.get("scope")) if field == "passwords" else e["value"]) == key), None)
        if e is None:
            entries.append(dict(value=v, tier=tier, sources=[source], **{k: x for k, x in extra.items() if x is not None}))
            self.changed = True
            return "new"
        out = "known"
        if TIERS.index(tier) > TIERS.index(e["tier"]):
            e["tier"], out = tier, "raised"
        if source not in e["sources"]:
            e["sources"].append(source)
            out = "source" if out == "known" else out
        for k, x in extra.items():
            if x is not None and k not in e:
                e[k] = x
        self.changed = self.changed or out != "known"
        return out

    def _family_entry(self, name):
        n = norm("names", name)
        key = " ".join(sorted(n.upper().split())) if n else None
        return n, key, next((f for f in self.data["family"] if " ".join(sorted(f["name"].upper().split())) == key), None)

    def add_family(self, name, relation, tier, source):
        """A person a document names beside the user. The same name (same words, any order) is one person; a relation and a source are added."""
        if tier not in TIERS:
            raise ValueError(f"unknown tier {tier}")
        n, key, f = self._family_entry(name)
        if not n:
            return "invalid"
        if f is None:
            self.data["family"].append(dict(name=n, relations=[relation] if relation else [], tier=tier, sources=[source], **{k: [] for k in FAMILY_FIELDS}))
            self.changed = True
            return "new"
        out = "known"
        if relation and relation not in f["relations"]:
            f["relations"].append(relation); out = "source"
        if source not in f["sources"]:
            f["sources"].append(source); out = "source"
        if TIERS.index(tier) > TIERS.index(f["tier"]):
            f["tier"], out = tier, "raised"
        self.changed = self.changed or out != "known"
        return out

    def add_family_value(self, name, field, value, source):
        """A date of birth, mobile or PAN of a family member (added as a person first when needed)."""
        if field not in FAMILY_FIELDS:
            raise ValueError(f"unknown family field {field}")
        v = norm(field, value)
        if v is None:
            return "invalid"
        n, key, f = self._family_entry(name)
        if f is None:
            if self.add_family(name, None, "candidate", source) == "invalid":
                return "invalid"
            n, key, f = self._family_entry(name)
        if v in f[field]:
            return "known"
        f[field].append(v)
        if source not in f["sources"]:
            f["sources"].append(source)
        self.changed = True
        return "new"

    def add_rule(self, issuer, components, status, source):
        """How `issuer` builds a PDF password, as an ordered list of components. A rule seen again counts +1; 'worked' outranks 'stated'."""
        comps = [c for c in components if c]
        if not issuer or not comps or status not in ("stated", "worked"):
            return "invalid"
        r = next((r for r in self.data["password_rules"] if r["issuer"] == issuer and r["components"] == comps), None)
        if r is None:
            self.data["password_rules"].append(dict(issuer=issuer, components=comps, status=status, count=1, sources=[source]))
            self.changed = True
            return "new"
        if source in r["sources"] and not (status == "worked" and r["status"] != "worked"):
            return "known"  # the same email or file read again: nothing new
        if source not in r["sources"]:
            r["sources"].append(source)
            r["count"] += 1
        if status == "worked":
            r["status"] = "worked"
        self.changed = True
        return "source"

    def rules(self, issuer=None):
        """Password rules, worked before stated, most seen first; one issuer's only when given."""
        rs = [r for r in self.data["password_rules"] if issuer is None or r["issuer"] == issuer]
        return sorted(rs, key=lambda r: (r["status"] != "worked", -r["count"]))

    def set_consent(self, block):
        """The pdf_unlock consent block as the user gave it; its passwords also become password entries."""
        if not block or self.data.get("pdf_unlock") == block:
            return
        self.data["pdf_unlock"], self.changed = block, True
        for pw in (block.get("passwords") or []):
            self.add("passwords", pw, "holder", "consent:pdf_unlock", scope="consent")

    def values(self, field, tier=None, issuer=None):
        """The values of a field, holder tier first; only one tier when `tier` is given."""
        if field in BY_ISSUER:
            groups = [self.data[field].get(issuer, [])] if issuer else list(self.data[field].values())
            entries = [e for g in groups for e in g]
        else:
            entries = self.data[field]
        entries = [e for e in entries if tier is None or e["tier"] == tier]
        return [e["value"] for e in sorted(entries, key=lambda e: -TIERS.index(e["tier"]))]

    def holder(self):
        """The user's identity, holder tier only, in the shape the readers used from kyc_api.json: {names, pans, dobs, emails, mobiles, ...}."""
        out = {k: self.values(k, "holder") for k in ("names", "pans", "dobs", "emails", "mobiles", "national_ids")}
        out["customer_ids"] = {i: [e["value"] for e in es if e["tier"] == "holder"] for i, es in self.data["customer_ids"].items()}
        return out

    def counts(self):
        """Counts per field and tier: what reports may show."""
        out = {}
        for k in LISTS + BY_ISSUER:
            es = self.data[k] if k in LISTS else [e for g in self.data[k].values() for e in g]
            out[k] = {t: sum(1 for e in es if e["tier"] == t) for t in TIERS if any(e["tier"] == t for e in es)}
        out["family"] = {t: sum(1 for f in self.data["family"] if f["tier"] == t) for t in TIERS if any(f["tier"] == t for f in self.data["family"])}
        out["password_rules"] = {s: sum(1 for r in self.data["password_rules"] if r["status"] == s) for s in ("stated", "worked")
                                 if any(r["status"] == s for r in self.data["password_rules"])}
        return {k: v for k, v in out.items() if v}

    def fingerprint(self):
        """A hash of every value and tier: the unlock manifest retries a locked file only when this changes."""
        return hashlib.sha1(json.dumps({k: v for k, v in self.data.items() if k != "version"}, sort_keys=True).encode()).hexdigest()[:16]

    def save(self):
        """Atomic write, only when something changed. Returns the path written, or None."""
        if not self.changed:
            return None
        p = path(self.udir)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".kyc.", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, indent=1, ensure_ascii=False)
        os.replace(tmp, p)
        self.changed = False
        return p


def load(udir):
    return Store(udir)


def holder(udir):
    """The user's identity (holder tier) for readers: {names, pans, dobs, emails, mobiles, national_ids, customer_ids}."""
    return Store(udir).holder()


def exists(udir):
    return os.path.exists(path(udir)) or os.path.exists(legacy_path(udir))
