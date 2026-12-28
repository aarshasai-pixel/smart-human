"""Step 5 · Cards engine (`investigator_mode = cards`).

Breadth is single JSON calls over a cached dossier. Depth is one short tool loop per card, with T6
checks on every commit. Sessions mode is unchanged and stays the default.
"""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from smart_human.agent.dossier.prepare import load_run
from smart_human.agent.tools.t6_propose import propose as t6_propose

LEDGER = ("ledger_and_unexplained", "cash_flow_by_month", "spending", "obligations", "income",
          "accounts_and_balances", "ledger", "cash_flow")
GROUPS = ("debt", "bureau", "income", "fees", "insurance", "bills", "legal", "savings", "lifestyle", "synthesis")


def specialist_groups(ctx):
    groups = cfg_of(ctx).get("specialist_groups")
    return tuple(groups) if groups else GROUPS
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


def _closed_clean(rows):
    """An account the facts show closed, with no outstanding, balance, overdue or late months left."""
    closed = any(r["field"].lower().startswith("closed")
                 or (r["field"].lower() in ("status", "account status") and "closed" in str(r["value"]).lower())
                 for r in rows)
    if not closed:
        return False
    money = [r for r in rows if any(k in r["field"].lower() for k in ("outstanding", "balance", "overdue", "dpd", "due"))]
    return all((r.get("number") or 0) == 0 for r in money)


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
        self.brief = ctx.get("cards/brief.json") or {}
        self.cands = ((ctx.get("cards/candidates.json") or {}).get("cands") or {})
        self.cards = list((ctx.get("cards/specialists.json") or {}).get("cards") or [])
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
            self.ctx.put("cards/candidates.json", {"cands": self.cands})
            return cid

    def understand(self):
        from smart_human.agent.tools.cards_stage import apply_understand, stage_input
        got, _ = stage_input(self.ctx, "understand")
        user = (got or {}).get("input") or "Write the situation brief now."
        self.brief = _ask(self.ctx, "understand", "understand", user,
                          require=("summary",), cache="profile", prefix=self.text) or {
            "summary": "", "tensions": []}
        apply_understand(self.ctx, self.brief)

    def sweep(self):
        from smart_human.agent.tools.cards_stage import answered_ids, apply_sweep, expected_ids, stage_input, sweep_parts
        parts = sweep_parts(self.ctx)

        def one(part):
            got, _ = stage_input(self.ctx, "sweep", part)
            user = (got or {}).get("input") or ""
            res = _ask(self.ctx, "sweep", "sweep", user, require=("items",), cache="profile", prefix=self.text) or {"items": []}
            missing = [i for i in expected_ids(self.ctx, "sweep", part) if i not in answered_ids("sweep", res)]
            if missing:
                again = _ask(self.ctx, "sweep", "sweep", user + "\n\nAnswer only these catalogue ids: " + ", ".join(missing),
                             require=("items",), cache="profile", prefix=self.text) or {"items": []}
                have = {i.get("catalogue_id"): i for i in res.get("items") or []}
                for item in again.get("items") or []:
                    have[item.get("catalogue_id")] = item
                res = dict(res, items=list(have.values()))
            still = [i for i in expected_ids(self.ctx, "sweep", part) if i not in answered_ids("sweep", res)]
            for i in still:
                self.ctx.run.didnt_finish.append(dict(item=i, reason=f"sweep did not answer {i}"))
            return part, res

        for part, res in _pmap(one, parts, int(self.lim.get("parallel") or 8)):
            apply_sweep(self.ctx, res, part)
        self.cands = ((self.ctx.get("cards/candidates.json") or {}).get("cands") or {})

    def explore(self):
        from smart_human.agent.tools.cards_stage import apply_explore, lens_ids, stage_input
        lenses = lens_ids(self.ctx)

        def one(lens_id):
            got, _ = stage_input(self.ctx, "explore", lens_id)
            user = (got or {}).get("input") or ""
            return lens_id, _ask(self.ctx, f"explore:{lens_id}", "explore", user, require=("candidates",),
                                 cache="profile", prefix=self.text)

        for lens_id, res in _pmap(one, lenses, int(self.lim.get("parallel") or 8)):
            apply_explore(self.ctx, res or {"candidates": []}, lens_id)
        self.cands = ((self.ctx.get("cards/candidates.json") or {}).get("cands") or {})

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
                                      candidates=ids, evidence_ids=[e for e in item.get("evidence_ids") or [] if isinstance(e, str)][:8],
                                      why=str(item.get("why") or "")[:240]))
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
            from smart_human.agent.tools.cards_stage import answered_ids, expected_ids, stage_input
            got, _ = stage_input(self.ctx, "specialist", gid)
            user = (got or {}).get("input") or ""
            res = _ask(self.ctx, f"hunch:{gid}", "hunch_deep", user, require=("cards",), cache="profile",
                       prefix=self.text) or {"cards": [], "screen": []}
            missing = [i for i in expected_ids(self.ctx, "specialist", gid) if i not in answered_ids("specialist", res)]
            if missing:
                again = _ask(self.ctx, f"hunch:{gid}", "hunch_deep",
                             user + "\n\nScreen only these hunches: " + ", ".join(missing),
                             require=("cards",), cache="profile", prefix=self.text) or {}
                res = dict(res, cards=list(res.get("cards") or []) + list(again.get("cards") or []),
                           screen=list(res.get("screen") or []) + list(again.get("screen") or []))
            still = [i for i in expected_ids(self.ctx, "specialist", gid) if i not in answered_ids("specialist", res)]
            for i in still:
                self.ctx.run.didnt_finish.append(dict(item=i, reason=f"specialist did not screen {i}"))
            return gid, res

        from smart_human.agent.tools.cards_stage import apply_specialist
        for gid, res in _pmap(one, list(specialist_groups(self.ctx)), int(self.lim.get("parallel") or 8)):
            apply_specialist(self.ctx, res, gid)
        self.cards = list((self.ctx.get("cards/specialists.json") or {}).get("cards") or [])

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
            if _closed_clean(rows):
                self.ctx.append("coverage.jsonl", dict(area="accounts", status="nothing_found", finding_ids=[],
                                                       query_ids=ids[:12], dismissed=True,
                                                       note="closed with nothing outstanding or overdue (code)"))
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
        """One card per area for the rule-check leads no card already cites, at most lead_card_group leads each.
        The gap step still has to account for every lead, so a lead a card does not take up is not lost."""
        leads = self.ctx.get("checker_findings.json") or []
        cited = {e for c in self.cards for e in c.get("evidence_ids") or []}
        cited |= {e for f in self.ctx.rows("findings.jsonl") for cl in f.get("claims") or [] for e in cl.get("support") or []}
        size = max(1, int(self.lim.get("lead_card_group") or 1))
        by_area = {}
        for lead in leads:
            ids = [i for i in lead.get("support") or [] if isinstance(i, str)]
            if ids and set(ids) & cited:
                continue
            by_area.setdefault(lead.get("area") or "unmapped", []).append(lead)
        cards = []
        for area, rows in by_area.items():
            for i in range(0, len(rows), size):
                part = rows[i:i + size]
                ids = list(dict.fromkeys(x for lead in part for x in lead.get("support") or [] if isinstance(x, str)))
                if len(part) == 1:
                    lead = part[0]
                    title = lead.get("text") or lead.get("id")
                    question = f"Does this rule-check lead hold, and what should the person do? {lead.get('text')}"
                else:
                    title = f"Rule-check leads in {area} ({len(part)})"
                    question = ("Which of these rule-check leads hold, and what should the person do? Take the one that "
                                "matters most as the candidate; say for each other lead whether it holds in own_questions.\n"
                                + "\n".join(f"- {lead.get('id')}: {lead.get('text')}" for lead in part))
                cards.append(dict(id=f"k{len(cards) + 1:03d}", group="checkers", hunch_id=part[0].get("checker"),
                                  area=area, title=title, question=question, evidence_ids=ids[:24],
                                  lead_ids=[lead.get("id") for lead in part], confirms="the cited facts still hold",
                                  kills="a newer fact shows it does not apply"))
        return cards

    def _tool(self, name, args):
        args = args or {}
        mapped = dict(facts="dossier_facts", dossier_facts="dossier_facts", timeline="dossier_timeline",
                      ledger="dossier_ledger", calc="dossier_calc", reference="dossier_reference",
                      web="t4_lookup", t4_lookup="t4_lookup")
        tool = mapped.get(name, name)
        try:
            if tool == "t4_lookup":
                q = args.get("query") or args.get("question") or ""
                kind = args.get("kind") or "price_or_plan"
                kind_map = dict(price="price_or_plan", rate="rate", premium="price_or_plan", rule="rule",
                                scheme="eligibility", howto="rule")
                return self.ctx.call("t4_lookup", dict(question=q, kind=kind_map.get(kind, kind),
                                                       entity=args.get("provider") or args.get("entity") or "",
                                                       need=args.get("need") or q))
            if tool in ("dossier_facts", "dossier_timeline", "dossier_ledger", "dossier_calc", "dossier_reference",
                        "t1_search", "t1_get", "t1_timeline", "get_finding", "list_findings"):
                return self.ctx.call(tool, args)
            return {"error": f"unknown tool {name}"}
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
        from smart_human.agent.tools.cards_stage import stage_input
        built = dict(self.ctx.get("cards/built.json") or {})
        cards_now = list(built.get("cards") or [])
        if card["id"] not in {c.get("id") for c in cards_now}:
            cards_now.append(card)
            built["cards"] = cards_now
            self.ctx.put("cards/built.json", built)
        got, _ = stage_input(self.ctx, "card", card["id"])
        static_note = (got or {}).get("prefix") or ""
        transcript = list(prior.get("transcript") or [])
        dyn = (got or {}).get("input") or ""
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
        from smart_human.agent.tools.cards_stage import answered_ids, apply_gap, expected_ids, stage_input
        got, _ = stage_input(self.ctx, "gap")
        user = (got or {}).get("input") or ""
        res = _ask(self.ctx, "gap", "gap", user, require=("candidates",), cache="profile", prefix=self.text) or {}
        missing = [i for i in expected_ids(self.ctx, "gap", "") if i not in answered_ids("gap", res)]
        if missing:
            again = _ask(self.ctx, "gap", "gap", user + "\n\nAccount only for these v1 leads: " + ", ".join(missing),
                         require=("candidates",), cache="profile", prefix=self.text) or {}
            res = dict(res, candidates=list(res.get("candidates") or []) + list(again.get("candidates") or []),
                       v1_covered=list(res.get("v1_covered") or []) + list(again.get("v1_covered") or []),
                       v1_not_used=list(res.get("v1_not_used") or []) + list(again.get("v1_not_used") or []))
        still = [i for i in expected_ids(self.ctx, "gap", "") if i not in answered_ids("gap", res)]
        for i in still:
            self.ctx.run.didnt_finish.append(dict(item=i, reason=f"gap did not answer {i}"))
        apply_gap(self.ctx, res)
        self.cands = ((self.ctx.get("cards/candidates.json") or {}).get("cands") or {})
        return list((self.ctx.get("cards/gap.json") or {}).get("added") or [])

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
            self.ctx.put("cards/built.json", {"cards": self.cards, "round": "first"})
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
