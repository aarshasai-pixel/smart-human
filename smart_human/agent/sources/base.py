"""The DataSource interface. Read-only; every method returns normalised plain dicts with stable IDs (00_SYSTEM §5.1).

items()        every raw item T1 indexes, before masking (run prep masks them):
               {id, source: sms|email|doc|bureau|app, event_date, seen_date, sender, subject, text,
                sender_type, msg_type, msg_class, entity, counterparty, payee_type, direction, amounts: [{value, role}],
                doc: {file, page, doc_type, subtype} | None, locked, text_quality, raw_key}
ledger()       money movements, copies removed: {id: txn:<row>, row_id, date, ts, amount, direction, payee_type, group, role,
               counterparty, entity, lender, account, owner, message_ids: [item ids], grade}
events()       non-money notices with their kind: {item_id, kind, date, amounts, party}
bureau()       the credit report as N8 wrote it (or {} when missing), plus item ids per tradeline under "_ids"
accounts()     the account registry (N5)
loans()        the loan dossier (N8)
documents()    the document inventory (N6)
profile()      (profile dict | None, {contract, file, built_at, window})
party_names()  third-party names to mask (private; never returned by any tool)
dedupe()       the copy-removal report (N3)
identity()     the household summary (codes, not names)
freshness()    {source: newest event_date}
is_fixture     True for made-up users (the privacy guard lets LLM steps run only on these)
"""


class DataSource:
    user_id = ""
    is_fixture = False
    name = ""

    def items(self):
        raise NotImplementedError

    def ledger(self):
        raise NotImplementedError

    def events(self):
        return []

    def facts(self):
        """v3 pipeline facts for the ordered fact rules (steps/fact_rules.py): one dict per fact with fact_id, item_id,
        label, fact_type, status, account_type, sender_type, document_type, company, fields, payee_type, payment_id,
        in_ledger, ts, text. Empty when the source has no fact rows (older runs, stage tables): the area step then uses
        the item lookups."""
        return []

    def bureau(self):
        return {}

    def accounts(self):
        return {}

    def loans(self):
        return {}

    def documents(self):
        return []

    def profile(self):
        return None, {}

    def party_names(self):
        return []

    def dedupe(self):
        return {}

    def identity(self):
        return {}

    def freshness(self):
        out = {}
        for it in self.items():
            d = it.get("event_date")
            if d and d > out.get(it["source"], ""):
                out[it["source"]] = d
        return out
