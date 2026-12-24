"""Step 5 · Cards engine (`investigator_mode = cards`).

Breadth is single JSON calls over a cached dossier. Depth is one short tool loop per card, with T6
checks on every commit. Sessions mode is unchanged and stays the default.
"""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from smart_human.agent.dossier.calc import CalcError, evaluate
from smart_human.agent.dossier.prepare import load_run
from smart_human.agent.dossier.query_guard import query_problem
from smart_human.agent.tools.t6_propose import propose as t6_propose

LEDGER = ("ledger_and_unexplained", "cash_flow_by_month", "spending", "obligations", "income",
          "accounts_and_balances", "ledger", "cash_flow")
GROUPS = ("debt", "bureau", "income", "fees", "insurance", "bills", "legal", "savings", "lifestyle", "synthesis")
MSTOP = set("the a an of to and or in on for is are was be by with your you their this that it as at from has have not no".split())
_LOCK = threading.RLock()


def cfg_of(ctx):
    return ctx.assets.json("investigator_cards_v1.json")


def _prompt(ctx, name):
    common, _ = ctx.assets.prompt("cards/common")
    body, _ = ctx.assets.prompt(f"cards/{name}")
    return common, body


def _ask(ctx, role, prompt_name, user, require=(), cache=None, prefix=""):
    common, body = _prompt(ctx, prompt_name)
    system = common
    tail = f"# YOUR TASK FOR THIS STEP\n{body}\n\n---\n# INPUT\n{user}"
    thinking = cfg_of(ctx).get("thinking") or "medium"
    try:
        if cache and cache in (getattr(ctx.llm, "caches", None) or {}):
            return ctx.llm.call_json(role, system, tail, require=require, cache=cache, thinking=thinking)
        full = (prefix + "\n\n" + tail) if prefix else tail
        return ctx.llm.call_json(role, system + "\n\n" + body, full, require=require, thinking=thinking)
    except Exception as exc:  # noqa: BLE001
        ctx.trace.event(tool=f"llm:{role}", error=str(exc)[:300])
        return None


def _pmap(fn, items, n):
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=max(1, n)) as ex:
        return list(ex.map(fn, items))


def _brief_text(brief):
    b = brief or {}
    lines = ["## Brief (from a first full read)", b.get("summary", "")]
    for t in b.get("tensions") or []:
        lines.append(f"- tension: {t.get('tension')} {t.get('evidence_ids', '')}")
    for i in b.get("interactions") or []:
        lines.append(f"- interaction: {i.get('entities')} — {i.get('how_they_interact')} {i.get('evidence_ids', '')}")
    for s in b.get("stands_out") or []:
        lines.append(f"- stands out: {s}")
    return "\n".join(lines)


def _hunches(ctx):
    rows = (ctx.assets.json("hunches_v1.json") or {}).get("hunches") or []
    return [h for h in rows if not h.get("merged_into") and h.get("source") != "v2_catalogue"]


def _hunch_lines(rows):
    out = []
    for h in rows:
        bits = [f"- {h['id']}: {h['question']}"]
        if h.get("confirms"):
            bits.append(f"confirms: {h['confirms']}")
        if h.get("kills"):
            bits.append(f"kills: {h['kills']}")
        out.append(" | ".join(bits))
    return "\n".join(out)


def _playbook(ctx, group):
    try:
        text, _ = ctx.assets.prompt(f"cards/playbooks/{group}")
        return text
    except Exception:
        return ""


def _words(text):
    return {x for x in re.findall(r"[a-z0-9]+", (text or "").lower()) if x not in MSTOP and len(x) > 2}


def _jac(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def _area_ids(ctx):
    am = ctx.get("area_map.json") or {}
    ids = {a["area"] for a in am.get("areas") or []} | {"unmapped"}
    return ids


def _pick_area(ctx, cand, card):
    ids = _area_ids(ctx)
    for key in (cand.get("area"), card.get("area"), card.get("group")):
        if key in ids:
            return key
    hunches = {h["id"]: h for h in (ctx.assets.json("hunches_v1.json") or {}).get("hunches") or []}
    hid = cand.get("catalogue_id") or card.get("hunch_id")
    if hid in hunches and hunches[hid].get("area") in ids:
        return hunches[hid]["area"]
    return "unmapped"


def candidate_to_finding(ctx, cand, card):
    """Map a cards-engine candidate onto the T6 finding shape. Does not invent an action."""
    as_of = (ctx.run.data_cutoff or "")[:10]
    ids = [i for i in (cand.get("evidence_ids") or card.get("evidence_ids") or []) if isinstance(i, str)]
    if not ids:
        ids = [r["fid"] for r in (load_run(ctx) or {}).get("facts").rows[:1]] if load_run(ctx) else []
    steps = cand.get("steps") or []
    action = cand.get("action") or ""
    if isinstance(action, dict):
        action = action.get("text") or ""
    if steps and not str(action).strip():
        action = "\n".join(str(s) for s in steps)
    elif steps and not re.search(r"(?m)^\s*1[\.\)]", str(action)):
        action = str(action).rstrip() + "\n" + "\n".join(str(s) for s in steps)
    ask = cand.get("ask_first") or cand.get("question") or ""
    questions = []
    if str(ask).strip():
        questions = [dict(text=str(ask).strip(), why="check first", answers_expected=[])]
    kind = cand.get("kind") or ("question" if questions and not str(action).strip() else "act")
    formula = cand.get("money_formula")
    money = {}
    if formula:
        money = dict(formula=formula, unit="INR", period=cand.get("money_period") or "",
                     kind=cand.get("money_kind") or "")
    finding = dict(
        area=_pick_area(ctx, cand, card),
        subject=str(cand.get("subject") or "general"),
        kind=kind,
        person=cand.get("person") or "holder",
        depth=cand.get("depth") or "D3",
        title=cand.get("title") or card.get("title") or "Review this item",
        claims=[dict(text=cand.get("claim") or cand.get("title") or card.get("question") or "",
                     type="data", support=ids, as_of=as_of,
                     strength="likely" if cand.get("needs_data") else "is")],
        action=action,
        questions=questions,
        produced_by=dict(step="investigator", procedure="cards"),
        money_formula=formula,
        money_kind=cand.get("money_kind"),
        unpriced_reason=cand.get("unpriced_reason"),
        ask_first=ask,
        aha=cand.get("aha"),
        steps=steps,
    )
    if money:
        finding["money_at_stake"] = money
    return finding


class Engine:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lim = cfg_of(ctx)
        self.dossier = load_run(ctx) or {}
        self.facts = self.dossier.get("facts")
        self.derived = self.dossier.get("derived")
        self.text = self.dossier.get("text") or ""
        self.state_block = ((ctx.get("dossier/state.json") or {}).get("block") or "")
        self.brief = {}
        self.cands = {}
        self.cards = []
        self.errors = []
        self.t0 = time.time()

    def add_candidate(self, c, source, **trail):
        if not isinstance(c, dict) or not (c.get("claim") or c.get("title")):
            return None
        with _LOCK:
            cid = f"c{len(self.cands) + 1:03d}"
            rec = dict(c, id=cid, source=source, trail=trail, status="live")
            rec.setdefault("evidence_ids", [])
            self.cands[cid] = rec
            return cid

    def understand(self):
        user = f"{self.text}\n\n---\nWrite the situation brief now."
        self.brief = _ask(self.ctx, "understand", "understand", "Write the situation brief now.",
                          require=("summary",), cache="profile", prefix=self.text) or {
            "summary": "", "tensions": []}
        self.ctx.put("cards/brief.json", self.brief)

    def sweep(self):
        catalogue = (self.ctx.assets.json("catalogue.json") or {}).get("entries") or []
        size = int(self.lim.get("sweep_batch_size") or 10)
        batches = [catalogue[i:i + size] for i in range(0, len(catalogue), size)]
        brief = _brief_text(self.brief)

        def one(batch):
            user = (f"{brief}\n\n## Catalogue patterns to check (answer every one)\n"
                    f"{json.dumps(batch, ensure_ascii=False, indent=1)}")
            return _ask(self.ctx, "sweep", "sweep", user, require=("items",), cache="profile", prefix=self.text)

        log = []
        for res in _pmap(one, batches, int(self.lim.get("parallel") or 8)):
            for item in (res or {}).get("items") or []:
                ids = []
                if item.get("verdict") == "applies":
                    for c in item.get("candidates") or ([item["candidate"]] if item.get("candidate") else []):
                        c = dict(c)
                        c.setdefault("catalogue_id", item.get("catalogue_id"))
                        cid = self.add_candidate(c, "sweep", catalogue_id=item.get("catalogue_id"))
                        if cid:
                            ids.append(cid)
                log.append(dict(catalogue_id=item.get("catalogue_id"), verdict=item.get("verdict"),
                                why=item.get("why"), evidence_ids=item.get("evidence_ids"), candidates=ids))
        self.ctx.put("cards/sweep.json", {"items": log})

    def explore(self):
        lenses = (self.ctx.assets.json("lenses.json") or {}).get("lenses") or []
        brief = _brief_text(self.brief)

        def one(lens):
            user = f"{brief}\n\n## Your lens: {lens['id']}\n{lens['question']}"
            return lens["id"], _ask(self.ctx, f"explore:{lens['id']}", "explore", user, require=("candidates",),
                                    cache="profile", prefix=self.text)

        log = {}
        for lens_id, res in _pmap(one, lenses, int(self.lim.get("parallel") or 8)):
            ids = []
            for c in (res or {}).get("candidates") or []:
                c = dict(c, lens=lens_id)
                cid = self.add_candidate(c, "explore", lens=lens_id)
                if cid:
                    ids.append(cid)
            log[lens_id] = ids
        self.ctx.put("cards/explore.json", {"by_lens": log})

    def breadth_merged(self):
        catalogue = (self.ctx.assets.json("catalogue.json") or {}).get("entries") or []
        lenses = (self.ctx.assets.json("lenses.json") or {}).get("lenses") or []
        brief = _brief_text(self.brief)
        by_lens = {}
        for e in catalogue:
            by_lens.setdefault(e.get("lens"), []).append(e)
        known = {l["id"] for l in lenses}
        leftovers = [e for k, v in by_lens.items() if k not in known for e in v]
        jobs = [(lens, by_lens.get(lens["id"], []) + (leftovers if i == 0 else [])) for i, lens in enumerate(lenses)]

        def one(job):
            lens, pats = job
            user = (f"{brief}\n\n## Your lens: {lens['id']}\n{lens['question']}\n\n"
                    f"## Checklist for this lens (answer every one)\n{json.dumps(pats, ensure_ascii=False, indent=1)}")
            return lens["id"], _ask(self.ctx, f"lens:{lens['id']}", "lens_scan", user, require=("candidates",),
                                    cache="profile", prefix=self.text)

        sweep_log, explore_log = [], {}
        for lens_id, res in _pmap(one, jobs, int(self.lim.get("parallel") or 8)):
            res = res or {}
            for item in res.get("items") or []:
                ids = []
                if item.get("verdict") == "applies":
                    for c in item.get("candidates") or ([item["candidate"]] if item.get("candidate") else []):
                        c = dict(c, catalogue_id=item.get("catalogue_id"), lens=lens_id)
                        cid = self.add_candidate(c, "sweep", catalogue_id=item.get("catalogue_id"), lens=lens_id)
                        if cid:
                            ids.append(cid)
                sweep_log.append(dict(catalogue_id=item.get("catalogue_id"), verdict=item.get("verdict"),
                                      candidates=ids))
            ids = []
            for c in res.get("candidates") or []:
                cid = self.add_candidate(dict(c, lens=lens_id), "explore", lens=lens_id)
                if cid:
                    ids.append(cid)
            explore_log[lens_id] = ids
        self.ctx.put("cards/sweep.json", {"items": sweep_log})
        self.ctx.put("cards/explore.json", {"by_lens": explore_log})

    def specialists(self):
        hunches = _hunches(self.ctx)
        by = {}
        for h in hunches:
            by.setdefault(h.get("library_group") or "synthesis", []).append(h)
        brief = _brief_text(self.brief)
        live = [c for c in self.cands.values() if c.get("status") != "dropped"]
        findings = "\n".join(f"- {c['id']}: {c.get('title') or str(c.get('claim', ''))[:140]}" for c in live)
        leads = self.ctx.get("checker_findings.json") or []
        lead_txt = "\n".join(f"- {r.get('id')} {r.get('text')}" for r in leads) or "- none"

        def one(gid):
            lib = by.get(gid, [])
            user = (f"{brief}\n\n## Your area group: {gid}\n\n## Specialist notes\n{_playbook(self.ctx, gid)}\n\n"
                    f"## Known hunches for this area ({len(lib)})\n{_hunch_lines(lib) or '- none'}\n\n"
                    f"## Checks code ran\n{lead_txt}\n\n"
                    f"## Findings so far from the broad sweep and lenses ({len(live)})\n{findings or '- none'}")
            return gid, _ask(self.ctx, f"hunch:{gid}", "hunch_deep", user, require=("cards",), cache="profile",
                             prefix=self.text)

        log = {}
        for gid, res in _pmap(one, list(GROUPS), int(self.lim.get("parallel") or 8)):
            got = []
            for card in (res or {}).get("cards") or []:
                if not isinstance(card, dict) or not card.get("question"):
                    continue
                card = dict(card, id=f"h{len(self.cards) + 1:03d}", group=gid)
                self.cards.append(card)
                got.append(card["id"])
            screen = [s for s in (res or {}).get("screen") or [] if isinstance(s, dict)]
            have = {c.get("hunch_id") for c in self.cards if c.get("group") == gid}
            lib = {h["id"]: h for h in by.get(gid, [])}
            for s in screen:
                h = lib.get(s.get("hunch_id"))
                if s.get("verdict") == "applies" and h and h["id"] not in have:
                    card = dict(id=f"h{len(self.cards) + 1:03d}", group=gid, hunch_id=h["id"], area=h.get("area"),
                                title=(h.get("question") or "")[:90], question=h["question"], why=h.get("why"),
                                confirms=h.get("confirms"), kills=h.get("kills"),
                                evidence_ids=[e for e in s.get("evidence_ids") or [] if isinstance(e, str)],
                                ask_first=h.get("ask") or "")
                    self.cards.append(card)
                    got.append(card["id"])
                    have.add(h["id"])
            log[gid] = dict(cards=got, screen=len(screen), library=len(by.get(gid, [])))
        self.ctx.put("cards/specialists.json", {"by_group": log, "cards": self.cards})

    def finding_cards(self, sources=("sweep", "explore")):
        have = {c.get("finding_id") for c in self.cards}
        made = []
        n = len(self.cards)
        for c in list(self.cands.values()):
            if c.get("status") == "dropped" or c.get("source") not in sources or c["id"] in have:
                continue
            n += 1
            made.append(dict(id=f"h{n:03d}", group="findings", finding_id=c["id"],
                             hunch_id=c.get("catalogue_id") or c.get("lens"),
                             title=c.get("title"),
                             question=("Is this finding true for this person now? If yes, take it as deep as the facts allow: "
                                       "the cause, where it goes in 3-12 months, and the priced move."),
                             why=c.get("why_it_matters"), evidence_ids=c.get("evidence_ids") or [],
                             confirms="the cited facts hold on the latest rows",
                             money_formula=c.get("money_formula"),
                             kills=c.get("kill_condition") or "a later or other fact shows it does not apply",
                             finding=dict(id=c["id"], title=c.get("title"), claim=c.get("claim"),
                                          evidence_ids=c.get("evidence_ids"))))
        return made

    def merge_cards(self, cards):
        kept, merges = [], []
        for card in cards:
            ev = {e for e in card.get("evidence_ids") or [] if isinstance(e, str)}
            tw = _words(card.get("title"))
            hit = None
            for k in kept:
                kev = {e for e in k.get("evidence_ids") or [] if isinstance(e, str)}
                if _jac(ev, kev) < 0.8:
                    continue
                tj = _jac(tw, _words(k.get("title")))
                cut = 0.75 if card.get("finding_id") else 0.9
                if tj >= cut:
                    hit = (k, tj, _jac(ev, kev))
                    break
            if not hit:
                kept.append(card)
                continue
            k, tj, ej = hit
            k["also_covers"] = (k.get("also_covers") or []) + [card.get("title")]
            k["evidence_ids"] = list(dict.fromkeys((k.get("evidence_ids") or []) + (card.get("evidence_ids") or [])))
            merges.append(dict(kept=k["id"], merged=card["id"], title_sim=round(tj, 2), evidence_sim=round(ej, 2),
                               merged_finding=card.get("finding_id")))
        self.ctx.put("cards/merges.json", {"before": len(cards), "after": len(kept), "merges": merges})
        return kept

    def account_coverage(self):
        if not self.facts:
            return []
        live = [c for c in self.cands.values() if c.get("status") != "dropped"]
        blob = " ".join(f"{c.get('title') or ''} {c.get('claim') or ''}" for c in live).lower()
        cited = {e for c in live for e in c.get("evidence_ids") or [] if isinstance(e, str)}
        cards = []
        for (section, item), rows in (self.facts.entities or {}).items():
            if section not in ("loans_and_cards", "accounts_and_balances", "credit_report"):
                continue
            ids = [r["fid"] for r in rows]
            tail = re.findall(r"\d{2,4}", item or "")
            named = (item or "").lower() in blob or (tail and tail[-1] in blob) or (cited & set(ids))
            if named:
                continue
            cards.append(dict(id=f"a{len(cards) + 1:03d}", group="accounts",
                              title=f"Anything to act on for {item}?",
                              question=(f"Is there anything this person should act on for {item}: an overdue, a charge, "
                                        "a costly rate, a mandate on the wrong account, an account to close, a record to fix? "
                                        "Answer no if it is closed and clean or nothing would change."),
                              why="no finding so far covers this account", evidence_ids=ids[:12],
                              confirms="a concrete issue with a move",
                              kills="closed and clean, or nothing would change"))
        self.ctx.put("cards/account_cards.json", {"uncovered": len(cards), "cards": cards})
        return cards

    def checker_cards(self):
        leads = self.ctx.get("checker_findings.json") or []
        cited = {e for c in self.cards for e in c.get("evidence_ids") or []}
        cited |= {e for f in self.ctx.rows("findings.jsonl") for cl in f.get("claims") or [] for e in cl.get("support") or []}
        cards = []
        for lead in leads:
            ids = [i for i in lead.get("support") or [] if isinstance(i, str)]
            if ids and set(ids) & cited:
                continue
            cards.append(dict(id=f"k{len(cards) + 1:03d}", group="checkers", hunch_id=lead.get("checker"),
                              area=lead.get("area"), title=lead.get("text") or lead.get("id"),
                              question=f"Does this rule-check lead hold, and what should the person do? {lead.get('text')}",
                              evidence_ids=ids, confirms="the cited facts still hold",
                              kills="a newer fact shows it does not apply"))
        return cards

    def _tool(self, name, args):
        args = args or {}
        facts, derived = self.facts, self.derived
        try:
            if name in ("facts", "dossier_facts"):
                if not facts:
                    return {"facts": []}
                if args.get("ids"):
                    return {"facts": [facts.line(facts.get(i)) for i in args["ids"] if facts.get(i)]}
                return {"facts": [facts.line(r) for r in facts.search(args.get("search", ""))]}
            if name == "timeline":
                rows = facts.entity_rows(args.get("item", "")) if facts else []
                rows = sorted(rows, key=lambda r: r.get("as_of") or "")
                return {"item": rows[0]["item"] if rows else None, "facts": [facts.line(r) for r in rows]}
            if name == "ledger":
                hits = [r for r in (facts.search(args.get("search", ""), limit=60) if facts else [])
                        if r.get("section") in LEDGER]
                return {"facts": [facts.line(r) for r in hits[:30]]}
            if name == "calc":
                def resolve(ident):
                    if ident.startswith("f") and facts and facts.get(ident):
                        return facts.get(ident).get("number")
                    if ident.startswith("d") and derived and ident in derived.by_id:
                        return derived.by_id[ident].get("value")
                    if ident.startswith("r_"):
                        ref = self.ctx.assets.json("reference.json")
                        v = (ref.get("values") or {}).get(ident)
                        return v.get("value") if isinstance(v, dict) else v
                    return None
                return evaluate(args.get("formula", ""), resolve)
            if name == "reference":
                vals = (self.ctx.assets.json("reference.json") or {}).get("values") or {}
                if args.get("id"):
                    return {args["id"]: vals.get(args["id"])}
                return {k: v for k, v in list(vals.items())[:40]}
            if name in ("web", "t4_lookup"):
                q = args.get("query") or args.get("question") or ""
                why = query_problem(q)
                if why:
                    return {"error": f"query refused: {why}"}
                kind = args.get("kind") or "price_or_plan"
                kind_map = dict(price="price_or_plan", rate="rate", premium="price_or_plan", rule="rule",
                                scheme="eligibility", howto="rule")
                return self.ctx.call("t4_lookup", dict(question=q, kind=kind_map.get(kind, kind),
                                                       entity=args.get("provider") or args.get("entity") or "",
                                                       need=args.get("need") or q))
            if name in ("t1_search", "t1_get", "t1_timeline", "get_finding"):
                return self.ctx.call(name, args)
            return {"error": f"unknown tool {name}"}
        except CalcError as exc:
            return {"error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"[:300]}

    def _preload(self, ids):
        if not self.facts:
            return ""
        lines = [self.facts.line(self.facts.get(i)) for i in ids or [] if isinstance(i, str) and self.facts.get(i)]
        return ("\n\n## Cited accounts' rows (already loaded)\n" + "\n".join(lines)) if lines else ""

    def investigate_card(self, card):
        key = f"cards/loops/{card['id']}.json"
        prior = self.ctx.get(key) or {}
        if prior.get("done"):
            return card["id"], prior
        maxturns = int(self.lim.get("card_max_turns") or 8)
        extra = int(self.lim.get("card_uncertain_turns") or 2)
        derived_txt = "\n".join(f"- {self.derived.line(d)}" for d in (self.derived.rows if self.derived else [])) or "- none"
        static_note = (f"## Brief\n{self.brief.get('summary', '')}\n\n{self.state_block}\n"
                       f"## Numbers worked out by code\n{derived_txt}\n")
        transcript = list(prior.get("transcript") or [])
        dyn = (f"## Area playbook\n{_playbook(self.ctx, card.get('group') or '')}\n\n"
               f"## Hunch card\n{json.dumps(card, ensure_ascii=False, indent=1)}\n"
               f"{self._preload(card.get('evidence_ids'))}")
        limit, nudged, turn = maxturns, False, int(prior.get("turn") or 0)
        last = prior.get("result") or {}
        while turn <= limit:
            hist = "\n".join(transcript[-16:])
            user = dyn + (f"\n\n## Tool results so far\n{hist}" if hist else "")
            if turn == limit:
                user += "\n\nNo more tool calls: give your final answer now."
            res = _ask(self.ctx, f"investigate_card:{card['id']}", "investigate_card",
                       user, require=("action",), cache="cards", prefix=static_note)
            if not res:
                last = {"answer": "error", "done": True, "transcript": transcript, "turn": turn}
                self.ctx.put(key, last)
                return card["id"], last
            calls = res.get("calls") or ([{"tool": res.get("tool"), "args": res.get("args")}] if res.get("tool") else [])
            if res.get("action") in ("tools", "tool") and calls and turn < limit:
                for cl in calls[:6]:
                    got = self._tool(cl.get("tool"), cl.get("args") or {})
                    transcript.append(f"> {cl.get('tool')} {json.dumps(cl.get('args'), ensure_ascii=False)}\n"
                                      f"{json.dumps(got, ensure_ascii=False)[:2500]}")
                turn += 1
                self.ctx.put(key, dict(done=False, transcript=transcript, turn=turn))
                continue
            cand = res.get("candidate")
            ans = str(res.get("answer") or "").lower()
            if ans in ("yes", "uncertain") and isinstance(cand, dict) and (cand.get("claim") or cand.get("title")):
                finding = candidate_to_finding(self.ctx, cand, card)
                if self.lim.get("require_price_or_reason") and not (
                        finding.get("money_formula") or finding.get("unpriced_reason") or finding.get("kind") == "question"):
                    transcript.append("> checker found problems in your candidate; fix them and answer again:\n"
                                      "- give a money_formula over ids, or an unpriced_reason")
                    turn += 1
                    self.ctx.put(key, dict(done=False, transcript=transcript, turn=turn))
                    continue
                with _LOCK:
                    stored = t6_propose(self.ctx, finding)
                if stored.get("status") == "rejected":
                    transcript.append("> T6 rejected the card; fix these problems and answer again:\n- "
                                      + "\n- ".join(stored.get("problems") or [])[:1500])
                    turn += 1
                    self.ctx.put(key, dict(done=False, transcript=transcript, turn=turn, last_reject=stored))
                    continue
                extra_fields = dict(finding_id=stored.get("finding_id"), card_id=card["id"], aha=cand.get("aha"),
                                    money_formula=cand.get("money_formula"), unpriced_reason=cand.get("unpriced_reason"),
                                    ask_first=cand.get("ask_first"), steps=cand.get("steps"), claim=cand.get("claim"),
                                    answer=ans)
                extras = self.ctx.get("cards/finding_fields.json") or {}
                extras[stored["finding_id"]] = extra_fields
                self.ctx.put("cards/finding_fields.json", extras)
                last = dict(res, finding_id=stored.get("finding_id"), done=True, transcript=transcript, turn=turn)
                self.ctx.put(key, last)
                return card["id"], last
            if ans == "no":
                with _LOCK:
                    self.ctx.append("coverage.jsonl", dict(area=card.get("area") or "unmapped", status="nothing_found",
                                                           finding_ids=[], query_ids=[],
                                                           note=res.get("why_no") or "kill condition met",
                                                           card_id=card["id"], dismissed=True))
                last = dict(res, done=True, transcript=transcript, turn=turn)
                self.ctx.put(key, last)
                return card["id"], last
            if extra and not nudged and ans == "uncertain" and not res.get("question"):
                nudged, limit = True, turn + extra
                transcript.append(f"> (you answered uncertain without a question: use up to {extra} more rounds)")
                turn += 1
                continue
            last = dict(res, done=True, transcript=transcript, turn=turn)
            self.ctx.put(key, last)
            return card["id"], last
        last = {"answer": "uncertain", "done": True, "transcript": transcript, "turn": turn, "why": "turn limit"}
        self.ctx.put(key, last)
        self.ctx.run.didnt_finish.append(dict(item=card["id"], reason="card loop hit the turn limit"))
        return card["id"], last

    def investigate_cards(self, cards):
        n = int(self.lim.get("parallel") or 8)
        log = {}
        for cid, r in _pmap(self.investigate_card, cards, n):
            log[cid] = {k: r.get(k) for k in ("answer", "finding_id", "why_no", "done", "turn")}
        return log

    def gap(self):
        live_titles = [f"- {f.get('finding_id')}: {f.get('title')}" for f in self.ctx.rows("findings.jsonl")]
        live_titles += [f"- {c['id']}: {c.get('title')}" for c in self.cands.values() if c.get("status") != "dropped"]
        leads = self.ctx.get("checker_findings.json") or []
        v1 = "\n".join(f"- {c.get('id')} {c.get('text')}" for c in leads)
        user = (f"{_brief_text(self.brief)}\n\n## Insights already found\n" + ("\n".join(live_titles) or "- none")
                + (f"\n\n## Checks code ran\n{v1}" if v1 else "")
                + "\n\nFind what is still missing. An angle the data cannot support is answered \"data can't support\".")
        res = _ask(self.ctx, "gap", "gap", user, require=("candidates",), cache="profile", prefix=self.text) or {}
        ids = []
        for c in res.get("candidates") or []:
            cid = self.add_candidate(c, "gap")
            if cid:
                ids.append(cid)
        self.ctx.put("cards/gap.json", {"added": ids, "reasoning": res.get("reasoning")})
        return ids

    def run(self):
        if not self.text:
            return dict(status="skipped", note="no dossier: cards engine needs a profile page")
        common, _ = _prompt(self.ctx, "understand")
        ttl = int(self.lim.get("cache_ttl_seconds") or 3600)
        ok = self.ctx.llm.create_cache("profile", common, self.text, ttl=ttl)
        if not ok:
            self.ctx.trace.event(tool="cache", note="profile cache not created; running uncached")
        try:
            self.understand()
            if self.lim.get("breadth") == "merged":
                self.breadth_merged()
            else:
                with ThreadPoolExecutor(max_workers=2) as ex:
                    a, b = ex.submit(self.sweep), ex.submit(self.explore)
                    a.result(), b.result()
            self.specialists()
            self.cards += self.finding_cards()
            self.cards += self.account_coverage()
            self.cards += self.checker_cards()
            self.cards = self.merge_cards(self.cards)
            cap = int(self.lim.get("max_cards") or 40)
            held = self.cards[cap:]
            self.cards = self.cards[:cap]
            for card in held:
                self.ctx.run.didnt_finish.append(dict(item=card["id"], reason="not_investigated: over card cap"))
            card_prompt, _ = self.ctx.assets.prompt("cards/investigate_card")
            common, _ = self.ctx.assets.prompt("cards/common")
            static = (f"## Brief\n{self.brief.get('summary', '')}\n\n{self.state_block}\n")
            self.ctx.llm.create_cache("cards", common + "\n\n" + card_prompt, static, ttl=ttl)
            answers = self.investigate_cards(self.cards)
            self.ctx.put("cards/answers.json", answers)
            if int(self.lim.get("gap_rounds") or 1) >= 1:
                self.gap()
                gap_cards = self.finding_cards(sources=("gap",))
                if gap_cards:
                    gap_cards = self.merge_cards(self.cards + gap_cards)[len(self.cards):]
                    answers.update(self.investigate_cards(gap_cards))
                    self.ctx.put("cards/answers.json", answers)
            findings = self.ctx.rows("findings.jsonl")
            self.ctx.put("investigator_sessions.json", dict(mode="cards", cards=len(self.cards),
                                                            findings=len(findings), held=len(held)))
            self.ctx.trace.event(tool="step:investigator", mode="cards", cards=len(self.cards),
                                 findings=len(findings), seconds=round(time.time() - self.t0, 2),
                                 cost=round(getattr(self.ctx.llm, "cost", 0) or 0, 4),
                                 cache_store_cost=round(getattr(self.ctx.llm, "cache_store_cost", 0) or 0, 6))
            return dict(status="done", note=f"{len(findings)} findings · {len(self.cards)} cards",
                        findings=len(findings), cards=len(self.cards))
        finally:
            self.ctx.llm.delete_caches()


def run(ctx):
    if ctx.llm is None:
        return dict(status="skipped", note="no LLM provider configured")
    return Engine(ctx).run()
