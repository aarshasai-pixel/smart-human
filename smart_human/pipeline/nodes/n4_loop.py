"""N4 template learning loop: an LLM writes a template for each group of unread money SMS; code validates it.

A pipeline node (run(ctx)); runs only when the LLM is on, between n4_label and n4_label_after_loop.
Reads   <run_dir>/n4/loop_queue.jsonl, <run_dir>/n3/messages.jsonl, <run_dir>/_private/identity.json,
        the team library (for overlap), n4_template_spec.md sections 6.1-6.3 (field rules, given to the LLM verbatim)
Writes  data/smart-human/templates/library/templates_learned_v1.jsonl   groups of 2+ messages that pass every hard check
        <run_dir>/n4/one_off_templates.jsonl   single-message groups: used to read this user only, never shared (decision N4.3.6)
        <run_dir>/n4/loop_report.json          per group: status, checks, attempts, cost
Every LLM call is logged in full under <run_dir>/logs/llm/ (smart_human/llm/client.py); budget cap ctx.max_usd.
What the LLM sees: masked examples only (holder and household names -> NAME, every digit -> 9, UPI/email local parts -> xxxx).
Validation (spec section 7): 1 compiles, 2 matches all examples (real text), 3 values appear in the text, 4 balance is not the
amount, 5 labels in value lists, 6 no personal text, 7 fact needs an anchor, 8 no overlap with team templates of the sender,
9 speed (2 ms); soft: 11 single_user, 12 language, 13 class consistency. A failed template gets 2 more attempts with the
reasons, then is recorded as rejected. Status is always `candidate` (a person reviews before `active`).
"""
import collections, hashlib, json, os, re, time
import regex

from smart_human.llm import client as llm
from smart_human.llm import runlog
from smart_human.pipeline.context import NodeContext

# the template build specification; sections 6.1-6.4 are given to the LLM verbatim
SPEC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "n4_template_spec.md")

# ---------------- value lists (spec 6.2/6.3) for check 5
VL = dict(
    event_type={"transaction", "bill", "balance", "account_update", "mandate_update", "application_update", "offer", "alert",
                "document_update", "credit_update", "case_update", "unknown"},
    account_type={"bank_account", "credit_card", "loan", "wallet", "investment", "insurance", "utility", "subscription",
                  "credit_profile", "other", "unknown"},
    direction={"debit", "credit", "unknown", "none"},
    payment_mode={"upi", "imps", "neft", "rtgs", "nach", "ecs", "card", "cash", "cheque", "wallet", "unknown"},
    bill_category={"electricity", "water", "gas", "mobile", "broadband", "dth", "fastag", "rent", "tax", "traffic_challan",
                   "insurance_premium", "education_fee", "other", "unknown"},
    alert_type={"overdue", "bounce", "collections", "legal_notice", "fraud_warning", "margin_call", "kyc", "low_balance",
                "limit_breach", "other", "unknown"},
    message_class={"fact", "application_step", "offer", "marketing", "ambiguous"},
    sender_type={"bank", "card_issuer", "lender_nbfc", "loan_app", "cooperative_society", "insurer", "telecom", "utility_biller",
                 "merchant", "payment_app", "wallet", "broker_investment", "government", "employer", "credit_bureau", "other", "unknown"})
OFFER_RX = re.compile(r"pre-?approved|apply now|eligible for|get up to|offer|click (?:here|to)|limited period", re.I)
GROUP_OK = re.compile(r"^(?:f\d+__)?(?:amt_[a-z_]+|ref_[a-z_]+|date_[a-z_]+|rate_[a-z_]+|tenure_[a-z_]+|qty_[a-z_]+|link_[a-z_]+|"
                      r"account_number|event_time|due_date|party_name|failure_reason|days_past_due|funding_ref|product_name|"
                      r"credit_score|discount_percentage|relief_duration_months|financial_year|assessment_year|party_upi_id)(?:_\d+)?$")
MOVE_ROLES = ("amt_transaction", "amt_refund", "amt_cashback", "amt_adjustment", "amt_disbursed_amount", "amt_net_amount")


def num(s):
    return re.sub(r"[,\s]", "", s or "")


def _gid(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return v


# ---------------- prompts
SYSTEM_TEMPLATE = """You write SMS templates for GoodScore's money agent, following the specification below exactly.
You get groups of masked SMS from one sender. In the masked text every digit was replaced by 9, holder and household
names by NAME, and UPI/email local parts by xxxx. Your regex runs on the REAL text, so:
- write digit parts as digit classes ([0-9], \\d), never literal 9s; names as [A-Za-z .]+; never literal numbers;
- the regex must match every example in its group; use (?P<name>...) groups named per section 6.3; Python `regex` module, case-insensitive, DOTALL;
- capture every amount, account, date and reference the wording states; the available balance is never the transaction amount;
- read the wording exactly: "upto/up to" is a maximum, a reminder is not a payment, "will be debited" is status scheduled;
- message_class: fact (needs an anchor: account/loan number, past event with an amount, or due amount with date), application_step,
  offer, marketing (no facts), or ambiguous if you cannot decide. Offers and application steps never become account or loan facts.
- Society or co-operative position SMS listing loan heads: one balance fact per loan head (account_type loan, product_name = the
  head as written, amt_outstanding); deposit heads use account_type other and amt_asset_value; never expand abbreviations.
- Telugu/Hindi: write the regex against the original script. Never guess: use unknown for an unclear category.

{SPEC_FIELDS}
{EXAMPLE}
Answer with JSON only: {{"templates": [{{"group": <id>, "institution": ..., "sender_type": ..., "template_text": ..., "regex": ...,
"facts": [...], "message_class": ..., "suspected_scam": false, "anchor": {{"fields": [...], "strength": ...}}, "language": ...,
"notes": "<one line: anything unclear>"}}]}}. One entry per group given."""


class _Loop:
    """One run's inputs (messages, labels, the holder's names, the team library, the spec) and the checks and prompts
    built from them."""

    def __init__(self, run_dir, team, spec):
        self.msg = {m["msg_id"]: m for m in (json.loads(l) for l in open(os.path.join(run_dir, "n3", "messages.jsonl")))}
        names = set()
        pid = os.path.join(run_dir, "_private", "identity.json")
        if os.path.exists(pid):
            for p in json.load(open(pid)).get("people", []):
                for n in p.get("names_as_written") or {}:
                    names.update(w.lower() for w in re.split(r"[^A-Za-z]+", n) if len(w) >= 3)
        self.name_rx = re.compile(r"\b(" + "|".join(sorted(map(re.escape, names))) + r")\b", re.I) if names else None
        spec_text = open(spec).read()
        s0, s1 = spec_text.index("### 6.1 Template fields"), spec_text.index("### 6.4 Example entry")
        spec_fields = spec_text[s0:s1]
        example = spec_text[s1:spec_text.index("## 7. Validation checks")]
        self.system = SYSTEM_TEMPLATE.format(SPEC_FIELDS=spec_fields, EXAMPLE=example)
        self.team = collections.defaultdict(list)
        for l in open(team):
            t = json.loads(l)
            self.team[re.sub(r"^[A-Z]{2}-|-[PSTG]$", "", (t.get("sender") or "").upper())].append(t)
        self.lab = {m["msg_id"]: m for m in (json.loads(l) for l in open(os.path.join(run_dir, "n4", "labelled_messages.jsonl")))}

    def mask(self, t):
        s = self.name_rx.sub("NAME", t) if self.name_rx else t
        # names after a greeting or title are masked even when identity found nobody (third-party payees, family)
        s = re.sub(r"\b(Dear|Hi|Hello|Mr\.?|Mrs\.?|Ms\.?|Shri|Smt\.?)\s+(?!(?:Customer|Sir|Madam|Member|User|Cardholder|Valued|Investor|Subscriber|Policyholder|Applicant)\b)[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]*\.?){0,2}", r"\1 NAME", s)
        s = re.sub(r"[A-Za-z0-9._-]+@([A-Za-z][A-Za-z0-9.-]*)", r"xxxx@\1", s)
        return re.sub(r"\d", "9", s)

    def validate(self, tp, real_texts, sender, team_key=None):
        """Returns (hard_fail_reasons, review_codes, checks dict)."""
        team_key = sender if team_key is None else team_key
        fails, review, chk = [], [], {}
        try:
            c = regex.compile(tp.get("regex") or "", regex.I | regex.S)
            chk["compiles"] = "pass"
        except Exception as e:
            return [f"1 compiles: {e}"], review, dict(compiles="fail")
        ms = []
        for t in real_texts:
            try:
                m = c.search(t, timeout=0.05)
            except TimeoutError:
                m = None
            ms.append(m)
        hit = sum(1 for m in ms if m)
        chk["examples_matched"] = f"{hit}/{len(real_texts)}"
        if hit < len(real_texts):
            miss_ex = [self.mask(t)[:300] for t, m in zip(real_texts, ms) if not m][:3]  # the group has more messages than the 8 shown
            fails.append(f"2 matches its examples: only {hit} of {len(real_texts)} (regex must match the masked shapes shown, where every digit may be any digit and NAME any name)"
                         + ("; messages it did not match: " + " || ".join(miss_ex) if miss_ex else ""))
        vt = "pass"
        for t, m in zip(real_texts, ms):
            if not m:
                continue
            for g, v in m.groupdict().items():
                if v and v.strip() and num(v) not in num(t):
                    vt = "fail"
                    fails.append(f"3 value of group {g} not in text")
            for g in MOVE_ROLES:
                for gg, v in m.groupdict().items():
                    if gg.split("__")[-1].startswith(g) and v and re.search(r"(?:bal(?:ance)?|avl|available|limit)\W{0,12}(?:rs\.?|inr|₹)?\s*" + re.escape(v.strip()) + r"(?![0-9,])(?:\.[0-9]+)?(?![0-9])", t, re.I) \
                            and not any(m.start(gg) == mm.start(1) for mm in re.finditer(r"(?:debited|credited|paid|spent|sent|received)\W{0,12}(?:rs\.?|inr|₹)?\s*([0-9][0-9,.]*)", t, re.I)):
                        fails.append(f"4 balance taken as amount in {gg}")
            for gg, v in m.groupdict().items():  # captured values must be usable as what their group name says
                b_ = gg.split("__")[-1]
                if v and b_.startswith("amt_") and not re.fullmatch(r"-?[0-9][0-9,]*(?:\.[0-9]{1,2})?", v.strip()):
                    fails.append(f"3 {gg} captured '{v.strip()[:20]}', not a plain number (capture the digits only)")
                if v and b_.startswith("account_number") and not re.search(r"[0-9]{3,4}$", v.strip()):
                    fails.append(f"3 {gg} does not end in the account's last digits")
        chk["values_in_text"] = vt
        bad_groups = [g for g in c.groupindex if not GROUP_OK.match(g)]
        if bad_groups:
            fails.append(f"5 group names not in section 6.3: {bad_groups}")
        for f in tp.get("facts") or []:
            for k in ("event_type", "account_type", "direction", "payment_mode", "bill_category", "alert_type"):
                if f.get(k) is not None and k in VL and f[k] not in VL[k]:
                    fails.append(f"5 label {k}={f[k]} not in value list")
        if tp.get("sender_type") not in (None, "") and tp.get("sender_type") not in VL["sender_type"]:
            fails.append(f"5 sender_type={tp.get('sender_type')} not in value list")
        for f in tp.get("facts") or []:
            if not isinstance(f, dict):
                fails.append("5 each fact must be an object with labels and groups")
                continue
            gs_ = [x for x in (f.get("groups") or []) if isinstance(x, str)]
            if [x for x in gs_ if x not in c.groupindex]:
                fails.append(f"7 fact groups are not groups of the regex: {[x for x in gs_ if x not in c.groupindex]}")
            if str(f.get("event_type") or "").startswith("transaction") and f.get("status") not in ("failed", "cancelled", "scheduled", "conditional"):
                if f.get("direction") not in ("debit", "credit"):
                    fails.append("7 a transaction fact needs direction debit or credit (else the ledger cannot use it)")
                if gs_ and not any(x.split("__")[-1].startswith(MOVE_ROLES) for x in gs_):
                    fails.append("7 a transaction fact needs its amount group among its groups")
        af = [x for x in ((tp.get("anchor") or {}).get("fields") or []) if isinstance(x, str)]
        if [x for x in af if x not in c.groupindex]:
            fails.append(f"7 anchor fields are not groups of the regex: {[x for x in af if x not in c.groupindex]}")
        inst = re.sub(r"[^a-z]", "", str(tp.get("institution") or "").lower())
        if inst and inst not in ("unknown", "none") and not any(re.sub(r"[^a-z]", "", t.lower()).find(inst[:6]) >= 0 for t in real_texts) \
                and inst[:6] not in re.sub(r"[^a-z]", "", (sender or "").lower()):
            review.append("institution_not_in_text")  # named from memory, not from the messages or sender: a person checks it
        if tp.get("message_class") == "fact" and real_texts and all(OFFER_RX.search(t) for t in real_texts):
            review.append("class_fact_but_offer_wording")
        if tp.get("message_class") not in VL["message_class"]:
            fails.append(f"5 message_class={tp.get('message_class')} not in value list")
        lit = (tp.get("regex") or "") + " " + (tp.get("template_text") or "")
        if self.name_rx and self.name_rx.search(lit):
            fails.append("6 a holder or household name is written literally")
        if re.search(r"(?<![\\{,\d])\d{4,}(?![\d,}])", re.sub(r"\[[^\]]*\]|\{\d+(?:,\d*)?\}", "", tp.get("regex") or "")):
            fails.append("6 a literal number of 4+ digits in the regex")
        if tp.get("message_class") == "fact":
            st = (tp.get("anchor") or {}).get("strength") if isinstance(tp.get("anchor"), dict) else None
            if st not in ("strong", "medium", "weak"):
                fails.append("7 fact without an anchor")
        if tp.get("message_class") in ("marketing",) and tp.get("facts"):
            fails.append("7 marketing must have no facts")
        over = 0
        for other in self.team.get(team_key, []):
            try:
                oc = regex.compile(other["regex"], regex.I | regex.S)
            except Exception:
                continue
            for t in real_texts:
                try:
                    if oc.search(t, timeout=0.01) or oc.search(t.lower(), timeout=0.01):
                        over += 1
                except TimeoutError:
                    pass
        chk["no_overlap"] = "pass" if not over else f"fail ({over})"
        if over:
            fails.append("8 overlaps an existing team template of this sender")
        slow = 0
        for t in [m.get("text") or "" for m in self.msg.values() if m.get("sender_entity") == sender][:200]:
            t0 = time.time()
            try:
                c.search(t, timeout=0.02)
            except TimeoutError:
                slow += 1
                continue
            if time.time() - t0 > 0.002:
                slow += 1
        if regex.search(r"\((?:[^()]*[+*])\)[+*]", tp.get("regex") or ""):
            slow += 1
        chk["speed"] = "pass" if not slow else f"fail ({slow})"
        if slow:
            fails.append("9 slow or nested unbounded quantifiers")
        review.append("single_user")
        lang = "te" if any(re.search(r"[ఀ-౿]", t) for t in real_texts) else ("hi" if any(re.search(r"[ऀ-ॿ]", t) for t in real_texts) else "en")
        if tp.get("language") != lang:
            review.append("language_mismatch")
        if tp.get("message_class") in ("offer", "marketing") and "account_number" in c.groupindex:
            review.append("offer_captures_account")
        return fails, review, chk

    def example_text(self, msg):
        text = msg.get("text") or ""
        if msg.get("kind") == "email":
            text = ((msg.get("subject") or "") + "\n" + text)[:2000]
        return self.mask(text)

    def user_prompt(self, sender, groups, feedback=None, kind="sms"):
        lines = [f"Channel: {kind}", f"Sender: {sender}"]
        if kind == "email":
            lines.append("These examples are emails (subject and body), not SMS. Write the regex against that wording.")
        for g in groups:
            ex = [self.example_text(self.msg[i]) for i in g["msg_ids"][:8]]
            lines.append(f"\n### group {g['gid']} ({g['count']} messages, showing {len(ex)})")
            lines += [f"- {e}" for e in ex]
            if feedback and g["gid"] in feedback:
                lines.append("Your previous template for this group failed these checks; fix them: " + "; ".join(feedback[g["gid"]]))
        return "\n".join(lines)

    def worth(self, g):
        m = self.lab.get(g["msg_ids"][0]) or {}
        if m.get("message_class") in ("offer", "marketing"):
            return False
        if re.fullmatch(r"\d{6}", g.get("sender_entity") or "") and m.get("message_class") != "fact":
            return False
        return True

    def learn_batch(self, kind, sender, gs, node, model, max_tokens, report, learned, one_off):
        """Templates for one batch of groups (one sender): up to 3 attempts, failed checks fed back. Appends to report,
        learned (groups of 2+ messages) and one_off."""
        pending, feedback = {g["gid"]: g for g in gs}, {}
        for attempt in range(3):
            if not pending:
                break
            try:
                out, meta = llm.call(f"n4_loop:{kind}:{sender}", self.system, self.user_prompt(sender, list(pending.values()), feedback, kind), model=model, max_tokens=max_tokens)
            except llm.BudgetExceeded as e:
                node.problem(str(e))
                print("stopped:", e)
                pending = {}
                break
            except RuntimeError as e:  # an API error on one batch: record it; stop only if nothing has worked yet
                node.problem(f"{sender}: {e}")
                print(f"API error on {sender}: {str(e)[:200]}")
                if llm.STATE["calls"] == 0:
                    raise
                for gid, g in pending.items():
                    report.append(dict(gid=gid, sender=sender, count=g["count"], status="api_error", attempts=attempt + 1, fails=[str(e)[:200]]))
                pending = {}
                break
            got = {_gid(t.get("group")): t for t in (out or {}).get("templates", []) if isinstance(t, dict)}
            if out is None and len(pending) > 1:  # answer cut off or not JSON: retry the groups one by one
                node.problem(f"{sender}: answer not parsed for {len(pending)} groups; retrying one group per call")
                for gid, g in list(pending.items()):
                    try:
                        o1, _ = llm.call(f"n4_loop:{kind}:{sender}:g{gid}", self.system, self.user_prompt(sender, [g], kind=kind), model=model, max_tokens=max_tokens)
                    except (llm.BudgetExceeded, RuntimeError) as e:
                        node.problem(f"{sender} g{gid}: {e}")
                        continue
                    for t in (o1 or {}).get("templates", []):
                        if isinstance(t, dict):
                            got[_gid(t.get("group"))] = t
            feedback = {}
            for gid, g in list(pending.items()):
                tp = got.get(gid)
                if not tp:
                    feedback[gid] = ["no template returned for this group"]
                    continue
                real = [((self.msg[i].get("subject") or "") + "\n" + (self.msg[i].get("text") or ""))[:2000] if kind == "email" else self.msg[i]["text"] for i in g["msg_ids"]]
                try:
                    fails, review, chk = self.validate(tp, real, sender, team_key="" if kind == "email" else sender)
                except Exception as e:  # a malformed answer (wrong types) is a failed check, never a crash that loses the run
                    fails, review, chk = [f"0 answer not in the required shape: {type(e).__name__}: {str(e)[:120]}"], [], {}
                if fails and attempt < 2:
                    feedback[gid] = fails
                    continue
                prefix = "TE" if kind == "email" else "T"
                rec = dict(template_id="%s-%s-%s" % (prefix, re.sub(r"[^A-Za-z0-9]", "", sender)[:24], hashlib.md5((tp.get("regex") or "").encode()).hexdigest()[:6].upper()),
                           channel=kind, sender=sender, institution=tp.get("institution"), sender_type=tp.get("sender_type"),
                           template_text=tp.get("template_text"), regex=tp.get("regex"), facts=tp.get("facts") or [],
                           message_class=tp.get("message_class"), suspected_scam=bool(tp.get("suspected_scam")),
                           anchor=tp.get("anchor"), language=tp.get("language"),
                           volume=dict(messages=g["count"], users=1), validation=chk,
                           lifecycle=dict(source="learned", workstream="n4_loop_" + time.strftime("%Y-%m-%d"), version=1,
                                          status="rejected" if fails else "candidate", replaces=None, reviewed_by=None,
                                          model=model, attempts=attempt + 1),
                           review=review + (["rejected:" + f for f in fails] if fails else []), llm_note=tp.get("notes"))
                report.append(dict(gid=gid, sender=sender, count=g["count"], status=rec["lifecycle"]["status"],
                                   attempts=attempt + 1, fails=fails, message_class=rec["message_class"], template_id=rec["template_id"]))
                if not fails:
                    (learned if g["count"] >= 2 else one_off).append(rec)
                del pending[gid]
        for gid, g in pending.items():
            report.append(dict(gid=gid, sender=sender, count=g["count"], status="no_answer", attempts=3, fails=feedback.get(gid)))


def _batches(queue, per_call):
    """Numbers the groups and splits them into calls: one sender per call, at most per_call groups each."""
    for i, g in enumerate(queue):
        g["gid"] = i + 1
    by_sender = collections.defaultdict(list)
    for g in queue:
        by_sender[(g.get("kind") or "sms", g["sender_entity"])].append(g)
    batches = []
    for (kind, s), gs in by_sender.items():
        for k in range(0, len(gs), per_call):
            batches.append((kind, s, gs[k:k + per_call]))
    return batches


def _estimate(lp, batches, groups, model):
    est_in = len(lp.system) / 3.5 * (1.25 + 0.1 * (len(batches) - 1)) + sum(len(lp.user_prompt(s, gs, kind=kind)) / 3.5 for kind, s, gs in batches)  # system prompt cached
    est_out = sum(350 * len(gs) for kind, s, gs in batches)
    (pin, pout), _ = llm.price(model)
    estimate = dict(calls=len(batches), groups=groups, tokens_in=int(est_in), tokens_out=est_out,
                    usd=round(est_in / 1e6 * pin + est_out / 1e6 * pout, 2), retries_extra="up to 2 retries on failed groups")
    return estimate


def _save_templates(out_dir, learned_path, learned, one_off):
    # learned templates are shared: append, replacing any earlier copy of the same template_id
    old = [json.loads(l) for l in open(learned_path)] if os.path.exists(learned_path) else []
    ids = {t["template_id"] for t in learned}
    with open(learned_path, "w") as fh:
        for t in [t for t in old if t["template_id"] not in ids] + learned:
            fh.write(json.dumps(t, ensure_ascii=False) + "\n")
    oop = os.path.join(out_dir, "one_off_templates.jsonl")  # merge with earlier runs, never overwrite them
    old1 = [json.loads(l) for l in open(oop)] if os.path.exists(oop) else []
    ids1 = {t["template_id"] for t in one_off}
    with open(oop, "w") as fh:
        for t in [t for t in old1 if t["template_id"] not in ids1] + one_off:
            fh.write(json.dumps(t, ensure_ascii=False) + "\n")


def run(ctx: NodeContext, *, per_call=6, max_tokens=16000,
        team="data/smart-human/templates/library/templates_team_v1.jsonl",
        learned="data/smart-human/templates/library/templates_learned_v1.jsonl",
        spec=SPEC_PATH, dry_run=False) -> None:
    """Entry point. ctx.run_dir is relative to the working directory (the runner chdirs there). max_tokens is the answer
    cap per call (long multi-fact formats, society positions, need room); dry_run builds the prompts and cost estimate
    and makes no calls."""
    model = ctx.model
    O = os.path.join(ctx.run_dir, "n4")
    queue = [json.loads(l) for l in open(os.path.join(O, "loop_queue.jsonl"))]
    lp = _Loop(ctx.run_dir, team, spec)

    # ---------------- what is worth a template
    # Templates are for facts. Offers and marketing never become facts, so their groups are not sent (they keep their class);
    # nor are groups from numeric promotional headers (6-digit) unless code saw a fact anchor. Counted in the log, not hidden.
    skipped = [g for g in queue if not lp.worth(g)]
    queue = [g for g in queue if lp.worth(g)]
    print("not sent (offer/marketing/promotional header):", json.dumps(dict(groups=len(skipped), messages=sum(g["count"] for g in skipped))))

    # ---------------- run
    batches = _batches(queue, per_call)
    estimate = _estimate(lp, batches, len(queue), model)
    print("estimate", json.dumps(estimate))
    if dry_run:
        kind0, sender0, groups0 = batches[0] if batches else ("sms", "", [])
        json.dump(dict(estimate=estimate, system_prompt_chars=len(lp.system), first_user_prompt=lp.user_prompt(sender0, groups0, kind=kind0) if batches else ""),
                  open(os.path.join(O, "loop_dryrun.json"), "w"), indent=1, ensure_ascii=False)
        return

    log = runlog.RunLog(ctx.run_dir, "N4 template learning loop")
    report, new_learned, one_off = [], [], []
    with log.node("N4 loop", "LLM writes a template per unread group; code validates (spec section 7)", os.path.basename(ctx.run_dir)) as node:
        for kind, sender, gs in batches:
            lp.learn_batch(kind, sender, gs, node, model, max_tokens, report, new_learned, one_off)
        node.done(f"{len(new_learned)} learned, {len(one_off)} one-off, {sum(1 for r in report if r['status'] != 'candidate')} not accepted")

    _save_templates(O, learned, new_learned, one_off)
    if os.path.exists(os.path.join(O, "loop_report.json")):  # keep the earlier run's report next to this one
        os.replace(os.path.join(O, "loop_report.json"), os.path.join(O, "loop_report_%s.json" % time.strftime("%H%M%S")))
    summ = dict(estimate=estimate, cost_usd=round(llm.STATE["cost"], 3), calls=llm.STATE["calls"], groups=len(queue),
                accepted_learned=len(new_learned), accepted_one_off=len(one_off),
                messages_covered=sum(r["count"] for r in report if r["status"] == "candidate"),
                not_accepted=collections.Counter(r["status"] for r in report if r["status"] != "candidate"), groups_detail=report)
    json.dump(summ, open(os.path.join(O, "loop_report.json"), "w"), indent=1, default=str)
    log.finish(f"LLM ${llm.STATE['cost']:.3f} in {llm.STATE['calls']} call(s)")
    print(json.dumps({k: v for k, v in summ.items() if k != "groups_detail"}, default=str))
