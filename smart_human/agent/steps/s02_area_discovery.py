"""Step 2 · Area discovery (docs/agent-v1/W2_02_area_discovery.md). Pure code, no LLM; reads rules only from
assets/area_rules_v1.json and the area list from assets/areas_v1.json.

v3 pipeline runs (n4/n6 facts.jsonl) go fact by fact through the ordered fact rules (steps/fact_rules.py, built from
the Rules tab of the area-rules sheet): first match wins, the labels are used as they are, and every fact keeps its
area and the rule number (fact_areas.jsonl). An item with facts takes the union of its facts' areas.
Items without facts (older runs, stage tables, bureau, app, document pages with no fact row) keep the lookups:
message items arrive in the rules' vocabulary (sources/crosswalk.py); bureau, app and document items go through
assets/area_rules_sources_v1.json. Every item lands in one or more areas, `noise`, or `unmapped` (A8).
The mapping logic is the handover's area_of (steps/reference/area_map_reference.py), reading every table from the
rules file.
"""
import re
from collections import Counter, defaultdict

from smart_human.agent.core.assets import AREAS
from smart_human.agent.model.objects import AreaEntry
from smart_human.agent.steps import fact_rules as FR

SAMPLES_PER_AREA = 5
SAMPLES_UNMAPPED = 10
BAD_STATUS = {"written_off", "settled", "suit_filed", "wilful_default", "doubtful", "loss", "sub_standard"}


def _num(v):
    """Parse a bureau or app amount. Credit-report figures often arrive as comma-grouped strings."""
    if v in (None, "", "no data") or isinstance(v, bool):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").strip()
    try:
        return float(s)
    except (TypeError, ValueError):
        m = re.search(r"-?\d+(?:\.\d+)?", s)
        try:
            return float(m.group(0)) if m else 0.0
        except ValueError:
            return 0.0


def _status_key(s):
    return re.sub(r"[^a-z0-9]+", "_", str(s or "").lower()).strip("_")


def _open_account(rec):
    closed = rec.get("closed")
    return closed in (None, "", "no data")


class Rules:
    def __init__(self, r, sources=None):
        self.r = r
        self.noise = set(r.get("noise_types") or [])
        self.by_type = r.get("lookup_1_type") or {}
        self.pairs = {(p["sender_type"], p["msg_type"]): list(p["areas"]) for p in r.get("lookup_2a_pair") or []}
        self.bill_types = set(r.get("generic_bill_types") or [])
        self.bill_area = list(r.get("generic_bill_area") or ["due_soon"])
        self.payees = {(p["direction"], p["payee_type"]): list(p["areas"]) for p in r.get("lookup_3_payee") or []}
        self.by_sender = r.get("lookup_2b_sender") or {}
        self.offer_types = set(r.get("offer_types") or [])
        self.word_only = set(r.get("word_only_areas") or [])
        words = r.get("lookup_4_words_classify") or {}
        self.word_pats = [(a, t, re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])"))
                          for a, ts in words.items() for t in ts]
        fw, mw = r.get("fact_words") or "", r.get("money_words") or ""
        self.fact_rx = re.compile(fw) if fw else None
        self.money_rx = re.compile(mw) if mw else None
        self.sources = (sources or {}).get("rows") or []
        self.unmapped_reasons = r.get("unmapped_reasons") or {}

    def word_areas(self, txt):
        hits = {}
        for a, t, p in self.word_pats:
            if p.search(txt):
                hits[a] = max(hits.get(a, 0), len(t))
        return [a for a, _ in sorted(hits.items(), key=lambda x: -x[1])[:2]]

    def source_row(self, it):
        rec = it.get("record") or {}
        if isinstance(rec, str):
            rec = {}
        doc = it.get("doc") or {}
        if isinstance(doc, str):
            doc = {}
        src = it.get("source")
        msg = it.get("msg_type")
        doc_type = (doc.get("doc_type") if isinstance(doc, dict) else None) or msg
        overdue = _num(rec.get("overdue") if rec else None)
        if src == "app" and not overdue:
            overdue = _num((rec or {}).get("overdue") or 0)
        max_dpd = _num(rec.get("max_dpd") if rec else 0)
        outstanding = _num(rec.get("outstanding") if rec else 0)
        status = _status_key(rec.get("status") if rec else "")
        typ = str(rec.get("type") or "").lower()
        opened = _open_account(rec) if rec else True
        closed = not opened
        for row in self.sources:
            if row.get("source") not in (src, "any"):
                continue
            m = row.get("match") or {}
            if m.get("msg_type") and m["msg_type"] != msg:
                continue
            if m.get("doc_type") and m["doc_type"] != doc_type:
                continue
            if m.get("doc_type_any") and doc_type not in m["doc_type_any"]:
                continue
            if m.get("overdue_or_dpd_or_bad_status"):
                if not (overdue > 0 or max_dpd > 0 or status in BAD_STATUS):
                    continue
            if m.get("type_contains") and m["type_contains"] not in typ:
                continue
            if m.get("type_contains_any") and not any(x in typ for x in m["type_contains_any"]):
                continue
            if m.get("open") is True and not opened:
                continue
            if m.get("closed") is True and not closed:
                continue
            if m.get("outstanding_gt") is not None and not (outstanding > float(m["outstanding_gt"])):
                continue
            if m.get("overdue_gt") is not None and not (overdue > float(m["overdue_gt"])):
                continue
            areas = list(row.get("areas") or [])
            how = row.get("how") or "source"
            return areas, how
        return None, None

    def classify_item(self, it):
        """-> (areas, how, klass, tag). klass is fact|offer|noise; unmapped uses klass fact and tag."""
        if it.get("source") in ("bureau", "app", "doc"):
            areas, how = self.source_row(it)
            if not areas:
                return ["unmapped"], "label_gap", "fact", "label_gap"
            if areas == ["noise"]:
                return ["noise"], how, "noise", None
            return areas, how, "fact", None

        text = (it.get("norm") or "").lower()
        et, ty = it.get("sender_type") or "unknown", it.get("msg_type")
        direction, cc = it.get("direction") or "", it.get("payee_type") or ""
        amount = bool(it.get("money") or it.get("amounts") or it.get("first_amount") not in (None, "", 0, 0.0))
        a, how = None, "none"
        if ty in self.noise:
            a, how = ["noise"], "noise_type"
        elif ty in self.by_type:
            a, how = list(self.by_type[ty]), "type"
        elif (et, ty) in self.pairs:
            a, how = list(self.pairs[(et, ty)]), "pair"
        elif ty in self.bill_types and et not in self.by_sender:
            a, how = list(self.bill_area), "type"
        elif direction and cc and (direction, cc) in self.payees:
            a, how = list(self.payees[(direction, cc)]), "payee"
        elif et in self.by_sender:
            got = list(self.by_sender[et])
            if got == ["noise"] and ty in ("debit", "credit"):
                a, how = None, "none"
            else:
                a, how = got, "sender"
        unknown_promo = et in ("unknown", None, "") and ty in self.offer_types
        if a is None or unknown_promo:
            w = self.word_areas(text)
            if w:
                a, how = w, "words"
            elif unknown_promo and not (self.fact_rx and self.fact_rx.search(text)):
                a, how = ["noise"], "noise_unverified"
            else:
                a = None
        tag = None
        if a is None:
            money = ty in ("debit", "credit") or amount or bool(self.money_rx and self.money_rx.search(text))
            a, how = ["unmapped"], ("money_no_payee" if money else "label_gap")
            tag = how
        if how not in ("words", "none", "money_no_payee", "label_gap", "noise_unverified", "noise_type") and a != ["noise"]:
            extra = [x for x in self.word_areas(text) if x in self.word_only and x not in a]
            if extra:
                a = a + extra[:1]
        klass = "offer" if (ty in self.offer_types and not (self.fact_rx and self.fact_rx.search(text))) else "fact"
        if a == ["noise"]:
            klass = "noise"
        return a, how, klass, tag


def _sample(rows, n):
    """§8: one per distinct template (msg_type x sender_type) first, then newest, oldest, different senders; facts and
    items with amounts before offers."""
    if not rows:
        return []
    pri = sorted(rows, key=lambda r: (r["kind"] != "fact", not r["amounts"], r["event_date"] or "", r["id"]))
    out = []

    def add(r):
        if r["id"] not in out and len(out) < n:
            out.append(r["id"])
    seen_t = set()
    for r in pri:
        t = (r.get("msg_type"), r.get("sender_type"))
        if t not in seen_t:
            seen_t.add(t)
            add(r)
    by_date = sorted(rows, key=lambda r: (r["event_date"] or "", r["id"]))
    add(by_date[-1])
    add(by_date[0])
    seen_s = set()
    for r in pri:
        if r.get("sender") not in seen_s:
            seen_s.add(r.get("sender"))
            add(r)
    for r in pri:
        add(r)
    return out


def _status(entry, counts, missing_srcs):
    if set(entry.get("required_sources") or []) & missing_srcs:
        return "partial"
    if entry.get("derived"):
        return "derived"
    if counts["fact"]:
        return "has_signal"
    if counts["offer"]:
        return "promo_only"
    return "no_data"


def render(user, cutoff, entries):
    """The one-page AreaMap the investigator reads (§3)."""
    lines = [f"AreaMap · {user} · cut-off {cutoff}", f"{'area':26} {'status':11} {'items':>6} {'with ₹':>7}  dates                 samples"]
    for e in entries:
        dr = " → ".join(d[:7] for d in e["date_range"]) if e["date_range"] else ""
        s = ", ".join(e["sample_ids"][:2]) + (f" (+{len(e['sample_ids']) - 2})" if len(e["sample_ids"]) > 2 else "")
        note = ""
        if e["status"] == "partial":
            note = "  source missing → ask, don't conclude"
        elif e["status"] == "promo_only":
            note = "  only offers: \"checked, nothing\" allowed"
        if e["area"] == "unmapped":
            note = f"  label gap {e['extra'].get('label_gap', 0)} · money, payee unknown {e['extra'].get('money_no_payee', 0)}"
        lines.append(f"{e['area']:26} {e['status']:11} {e['evidence_count']:>6} {e['amount_count']:>7}  {dr:21} {s}{note}")
    words = [f"{e['area']} → {', '.join(e['search_words'][:12])}" for e in entries if e["search_words"]]
    if words:
        lines.append("words: " + " | ".join(words))
    return "\n".join(lines)


def _classify_facts(ctx, R, item_ids):
    """v3 facts through the ordered fact rules. -> ({item_id: (areas, how, klass, tag)}, coverage report or None).
    Writes fact_areas.jsonl: one row per fact with its area, the rule number and step that chose it (no message text)."""
    src = getattr(ctx, "source", None)
    facts = list(src.facts()) if src is not None and hasattr(src, "facts") else []
    if not facts:
        return {}, None
    facts = [f for f in facts if f.get("item_id") in item_ids or f.get("item_id") is None]
    rules = FR.FactRules(R.r, R.word_areas)
    res = FR.classify_all(rules, facts)
    ctx.write_rows("fact_areas.jsonl", [
        dict(fact_id=f["fact_id"], item_id=f.get("item_id"), node=f.get("node"), label=f.get("label"),
             payee_type=f.get("payee_type"), areas=res[f["fact_id"]]["areas"], rule=res[f["fact_id"]]["rule"],
             step=res[f["fact_id"]]["step"], outcome=res[f["fact_id"]]["outcome"], reason=res[f["fact_id"]]["reason"],
             not_spent=res[f["fact_id"]]["not_spent"]) for f in facts])
    per_item = defaultdict(list)
    for f in facts:
        if f.get("item_id"):
            per_item[f["item_id"]].append((f, res[f["fact_id"]]))
    out = {}
    for iid, pairs in per_item.items():
        areas = []
        for _, r in pairs:
            areas += [a for a in r["areas"] if a not in areas]
        labels = {str(f.get("label") or "") for f, _ in pairs}
        if areas:
            klass = "offer" if labels == {"offer"} else "fact"
            out[iid] = (areas, "fact_rule", klass, None)
        elif all(r["outcome"] == "none" for _, r in pairs):
            out[iid] = (["noise"], "fact_rule_no_area", "noise", None)
        elif any(r["outcome"] == "unknown_payee" for _, r in pairs):
            out[iid] = (["unmapped"], "fact_rule", "fact", "money_no_payee")
        else:
            out[iid] = (["unmapped"], "fact_rule", "fact", "label_gap")
    return out, FR.coverage(facts, res)


def render_facts(cov):
    if not cov:
        return ""
    lines = ["", f"Facts {cov['facts']}: with an area {cov['with_area']}, no area on purpose {cov['no_area_on_purpose']}, "
                 f"unknown payee {cov['unknown_payee']}, no area {cov['no_area']}",
             f"No area: {cov['pct_no_area']}% · not counting unknown payees: {cov['pct_no_area_excluding_unknown_payee']}% "
             f"(target under {cov['target_pct']}%)"]
    for row in cov["no_area_by_label"][:15]:
        lines.append(f"  no area · {row['label']:28} {row['n']:>5}  e.g. {', '.join(row['examples'])}")
    if cov["unknown_payee_examples"]:
        lines.append(f"  unknown payee e.g. {', '.join(cov['unknown_payee_examples'])}")
    return "\n".join(lines) + "\n"


def run(ctx):
    R = Rules(ctx.assets.json("area_rules_v1.json"), ctx.assets.json("area_rules_sources_v1.json"))
    areas_doc = ctx.assets.json(AREAS)
    areas = areas_doc["areas"]
    known = {a["id"]: a for a in areas}
    idx = ctx.t1
    rows = []
    for r in idx.db.execute("select * from items order by event_date asc, id asc"):
        d = dict(r)
        d["amounts"] = d["amounts"] not in (None, "", "[]")
        extra = {}
        if d.get("extra"):
            import json
            try:
                extra = json.loads(d["extra"]) if isinstance(d["extra"], str) else (d["extra"] or {})
            except ValueError:
                extra = {}
        d["record"] = extra.get("record") or {}
        d["doc"] = extra.get("doc") or (json.loads(d["doc"]) if d.get("doc") else {})
        rows.append(d)
    mapping, per_area, unmapped, noise = {}, defaultdict(list), [], []
    rule_hits, gaps, unknown_area = Counter(), Counter(), Counter()
    known_gap_notes = []
    by_item, fact_cov = _classify_facts(ctx, R, {it["id"] for it in rows})
    for it in rows:
        a, how, klass, tag = by_item.get(it["id"]) or R.classify_item(it)
        rule_hits[how] += 1
        it["kind"] = klass
        if klass == "noise" or a == ["noise"]:
            noise.append(it)
            mapping[it["id"]] = ["noise"]
            continue
        if a == ["unmapped"] or tag:
            it["tag"] = tag or "label_gap"
            unmapped.append(it)
            mapping[it["id"]] = ["unmapped"]
            gaps[(it.get("sender_type"), it.get("msg_type"), it.get("payee_type") if it.get("money") or it.get("amounts") else None)] += 1
            continue
        good = [x for x in a if x in known]
        for x in a:
            if x not in known and x not in ("noise", "unmapped"):
                unknown_area[x] += 1
        if not good:
            it["tag"] = "label_gap"
            unmapped.append(it)
            mapping[it["id"]] = ["unmapped"]
            continue
        mapping[it["id"]] = good
        for x in good:
            per_area[x].append(it)
    idx.set_areas(mapping)

    missing_srcs = {m["source"] for m in ctx.run.missing_sources}
    outline = {}
    if ctx.t2 is not None:
        outline = {s["section"]: s["status"] for s in ctx.t2.outline()["sections"]}
    word_guide = R.r.get("word_guide") or {}
    entries = []

    def entry_for(area, items, meta, n):
        c = Counter(i["kind"] for i in items)
        dates = sorted(i["event_date"] for i in items if i.get("event_date"))
        st = Counter(i.get("sender_type") for i in items)
        ent = Counter(i.get("entity") for i in items if i.get("entity"))
        prof = [s for s in meta.get("profile_sections") or [] if outline.get(s) not in (None, "not_built", "no_data")]
        words = list(dict.fromkeys(list(meta.get("search_words") or []) + list(word_guide.get(area) or [])))
        status = _status(meta, c, missing_srcs)
        e = AreaEntry(area=area, status=status, evidence_count=len(items),
                      amount_count=sum(1 for i in items if i["amounts"]), fact_vs_offer=dict(fact=c["fact"], offer=c["offer"]),
                      date_range=[dates[0], dates[-1]] if dates else [], senders=[dict(sender_type=k, n=v) for k, v in st.most_common(5)]
                      + [dict(entity=ctx.masker.text(k), n=v) for k, v in ent.most_common(5)],
                      sample_ids=_sample(items, n), required_sources=list(meta.get("required_sources") or []),
                      in_profile=bool(prof), profile_facts=[f"fact:{s}" for s in prof],
                      search_words=words, derived=bool(meta.get("derived")))
        d = e.to_dict()
        d.update(group=meta.get("group") or "cross", risk_tier=meta.get("risk_tier") or "",
                 counts=dict(fact=c["fact"], offer=c["offer"]), top_senders=d.get("senders") or [],
                 has_signal=status == "has_signal")
        if e.status == "partial":
            d.setdefault("extra", {})["missing"] = sorted(set(meta.get("required_sources") or []) & missing_srcs)
        return d

    for a in areas:
        entries.append(entry_for(a["id"], [] if a.get("derived") else per_area.get(a["id"], []), a, SAMPLES_PER_AREA))
    um = entry_for("unmapped", unmapped, dict(id="unmapped", group="cross"), SAMPLES_UNMAPPED)
    tags = Counter(i["tag"] for i in unmapped)
    um["extra"] = dict(label_gap=tags["label_gap"], money_no_payee=tags["money_no_payee"],
                       unmapped_reasons=R.unmapped_reasons)
    if not unmapped:
        um["status"] = "no_data"
        um["has_signal"] = False
    entries.append(um)

    total = len(rows)
    counted = len(noise) + len(unmapped) + sum(1 for i in rows if i["kind"] in ("fact", "offer") and mapping[i["id"]] != ["unmapped"])
    st = Counter(e["status"] for e in entries if e["area"] != "unmapped")
    report = (f"{len(entries) - 1} areas: {st['has_signal']} with signal, {st['promo_only']} offers only, {st['partial']} partial, "
              f"{st['no_data']} no data, {st['derived']} derived; unmapped {len(unmapped)} (label gap {tags['label_gap']}, "
              f"money with unknown payee {tags['money_no_payee']}); noise {len(noise)}")
    label_gaps = [dict(sender_type=k[0], msg_type=k[1], payee_type=k[2], n=v) for k, v in gaps.most_common(30)]
    if fact_cov:
        report += (f"; facts {fact_cov['facts']}: no area {fact_cov['pct_no_area']}%, not counting unknown payees "
                   f"{fact_cov['pct_no_area_excluding_unknown_payee']}% (target under 5%), unknown payee {fact_cov['unknown_payee']}, "
                   f"no area on purpose {fact_cov['no_area_on_purpose']}")
    out = dict(user=ctx.run.user_id, cutoff=ctx.run.data_cutoff, rules_version=R.r.get("version"),
               areas_version=areas_doc.get("version"),
               areas=entries, counts=dict(total=total, noise=len(noise), unmapped=len(unmapped), mapped=total - len(noise) - len(unmapped),
                                         adds_up=counted == total),
               rule_hits=dict(rule_hits), labels_no_rule_covers=label_gaps, unknown_areas_in_rules=dict(unknown_area),
               known_gaps=known_gap_notes, fact_coverage=fact_cov, report=report)
    ctx.put("area_map.json", out)
    ctx.runs.put_text(ctx.key("area_map.txt"), render(ctx.run.user_id, ctx.run.data_cutoff, entries) + render_facts(fact_cov))
    ctx.trace.event(tool="step:area_discovery", report=report, adds_up=out["counts"]["adds_up"], rule_hits=dict(rule_hits),
                    label_gaps=label_gaps, fact_coverage={k: v for k, v in (fact_cov or {}).items() if k != "rule_hits"})
    return dict(status="done", report=report)
