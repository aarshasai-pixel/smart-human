"""T4 · Reference lookup (docs/agent-v1/T4_reference_lookup.md), on Gemini with page fetching (decided 20 Dec).

lookup(question, kind, entity, need):
  1 privacy gate (code)       no 6+ digit runs, phones, emails or the user's private names leave the run
  2 cache (code)              normalised question + kind + entity, until valid_until; shared across users
  3 search (LLM)              Gemini with Google Search, plain sentences (prompts/t4_lookup.md)
  4 fetch (code)              follow every grounding link; keep the page text; the real domain
  5 sentences (code)          each answer sentence with the sources of the grounding segments it overlaps
  6 checks (code)             in_results (source came from this search), page fetched, numbers_ok (every 2+ digit
                              number in the sentence is on the page); cited_text = the page passage that holds them
  7 source type (code)        government / news from domains_v1.json; institution from institution_keys_v1.jsonl
                              for the entity asked about; else aggregator
  8 status (code)             found / unsure / not_found by kind and source type (§5.6); "Sources disagree:" -> conflict
verify_support(sids, claim): per sentence yes / partly / no from a small LLM call through submit_support; cached; only
yes counts (R7). Citations and quotes never come from the model's own words (rule 1); status never from the model (rule 2).
"""
import fnmatch
import hashlib
import json
import os
import re
from datetime import date, timedelta

from smart_human.agent.core import numbers
from smart_human.agent.core.errors import ToolError
from smart_human.agent.core.mask import EMAIL, PHONE
from smart_human.agent.llm.base import total_tokens
from smart_human.agent.tools.base import S, schema
from smart_human.agent.tools.t4_reference.fetch import HttpFetcher, domain_of, fetch_page

KINDS = ("rule", "eligibility", "price_or_plan", "product_type", "regulator_list", "institution", "rate")
VALID_DAYS = dict(price_or_plan=30, regulator_list=30, rate=30, rule=180, eligibility=180, institution=180, product_type=180)
FOUND_FROM = dict(rule=("government", "institution"), eligibility=("government", "institution"), rate=("government", "institution"),
                  product_type=("government", "institution"), regulator_list=("government",), price_or_plan=("institution",),
                  institution=("government", "institution"))
SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(₹])")


# ---------------------------------------------------------------- 1 privacy
def privacy_problem(question, names):
    q = str(question)
    if re.search(r"\d{6,}", q) or re.search(r"(?<![\d,])\d{2,5}(?:[ -]\d{2,5}){2,}(?![\d,])", q):  # 6+ digits, also when spaced
        return "a run of 6 or more digits"
    if PHONE.search(q):
        return "a phone number"
    if EMAIL.search(q):
        return "an email address"
    low = q.lower()
    for n in names:
        if n and len(n) >= 3 and re.search(r"(?<!\w)" + re.escape(n.lower()) + r"(?!\w)", low):
            return "a personal name"
    return None


# ---------------------------------------------------------------- source types
def _dom_match(domain, pattern):
    pattern = pattern.lower()
    if pattern.startswith("*."):
        return domain.endswith(pattern[1:]) or domain == pattern[2:]
    return domain == pattern or domain.endswith("." + pattern) or fnmatch.fnmatch(domain, pattern)


def _gov_hit(domain, gov):
    if isinstance(gov, list):
        return any(_dom_match(domain, p) for p in gov)
    domain = (domain or "").lower()
    for suf in gov.get("suffixes") or []:
        if domain.endswith(suf.lower()):
            return True
    for d in gov.get("domains") or []:
        d = d.lower()
        if domain == d or domain.endswith("." + d):
            return True
    return False


def _institution_rows(ctx):
    path = getattr(ctx.cfg, "institution_keys", "") or ""
    if path:
        rows = []
        opener = open
        if path.startswith("gs://"):
            data = ctx.runs.get_bytes(path) if hasattr(ctx.runs, "get_bytes") else None
            text = data.decode() if data else ""
            lines = text.splitlines()
        else:
            lines = open(path, encoding="utf-8") if os.path.exists(path) else []
        for line in lines:
            if str(line).strip():
                rows.append(json.loads(line))
        if rows and rows[0].get("_placeholder"):
            rows = rows[1:]
        return rows
    rows = ctx.assets.json("institution_keys_v1.jsonl")
    if not rows:
        ctx.assets._mark("institution_keys_v1.jsonl", "institution directory not configured; nothing counts as institution")
        ctx.assets._mark("institution_website_domains", "institution website domains not in the directory")
    return rows


def _institution_index(ctx):
    idx = ctx.state.get("_inst_index")
    if idx is not None:
        return idx
    from smart_human.agent.tools.t4_reference.normalise import normalise_name
    idx = {}
    for row in _institution_rows(ctx):
        if row.get("status") and row.get("status") != "certain":
            continue
        inst = row.get("inst_id") or row.get("key")
        if not inst:
            continue
        slot = idx.setdefault(inst, dict(names=set(), domains=set()))
        kind, key = row.get("key_kind"), row.get("key")
        if kind in ("name", "brand", "bureau_name") or (not kind and key):
            slot["names"].add(normalise_name(key))
            for n in row.get("names") or []:
                slot["names"].add(normalise_name(n))
        if kind == "email_domain" or row.get("domains"):
            if kind == "email_domain" and key:
                slot["domains"].add(str(key).lower())
            for d in row.get("domains") or []:
                slot["domains"].add(str(d).lower())
    ctx.state["_inst_index"] = idx
    if not any(v["domains"] for v in idx.values()):
        ctx.assets._mark("institution_website_domains", "institution website domains not in the directory")
    return idx


def source_type(ctx, domain, entity):
    if not domain:
        return "aggregator"
    domain = domain.lower()
    doms = ctx.assets.json("domains_v1.json")
    if _gov_hit(domain, doms.get("government") or {}):
        return "government"
    if entity:
        from smart_human.agent.tools.t4_reference.normalise import normalise_name
        want = normalise_name(entity)
        for inst, slot in _institution_index(ctx).items():
            if want and want in slot["names"]:
                if any(domain == d or domain.endswith("." + d) for d in slot["domains"]):
                    return "institution"
    news = doms.get("news") or []
    if any(_dom_match(domain, p) for p in news):
        return "news"
    return "aggregator"


# ---------------------------------------------------------------- sentences and checks
def sentences(text):
    out, pos = [], 0
    for part in SENT.split(text.strip()):
        part = part.strip()
        if not part:
            continue
        start = text.find(part, pos)
        out.append((part, start, start + len(part)))
        pos = max(pos, start + len(part))
    return out


def _support_spans(text, supports):
    spans = []
    for s in supports:
        seg = s.get("text") or ""
        st = text.find(seg) if seg else -1
        if st < 0 and s.get("start") is not None:  # Gemini offsets are UTF-8 bytes
            b = text.encode()
            st = len(b[:s["start"]].decode(errors="ignore"))
            en = len(b[:s.get("end", s["start"])].decode(errors="ignore"))
        else:
            en = st + len(seg)
        if st >= 0:
            spans.append((st, en, s.get("chunk_indices") or []))
    return spans


def passage(page_text, nums, sentence):
    """The page passage that best supports the sentence: around the first matched number, else the best word overlap."""
    t = page_text or ""
    for n in nums:
        for raw in {n["raw"], str(int(n["value"])) if float(n["value"]).is_integer() else str(n["value"])}:
            digits = re.sub(r"[^\d.]", "", raw)
            if not digits:
                continue
            m = re.search(r"(?<!\d)" + r",?".join(map(re.escape, digits)) + r"(?!\d)", t)
            if m:
                return re.sub(r"\s+", " ", t[max(0, m.start() - 220):m.end() + 220]).strip()
    words = set(re.findall(r"\w{4,}", sentence.lower()))
    best, score = "", 0
    for para in re.split(r"\n+", t):
        sc = len(words & set(re.findall(r"\w{4,}", para.lower())))
        if sc > score:
            best, score = para, sc
    return re.sub(r"\s+", " ", best)[:500]


def build(ctx, q, kind, entity, res, fetcher):
    pages = {}
    for i, ch in enumerate(res.chunks):
        url = ch.get("uri") or ""
        page = fetch_page(ctx, url, fetcher) if url else dict(ok=False, error="no url")
        if not page.get("domain") or "vertexaisearch" in (page.get("domain") or ""):
            title = (ch.get("title") or "").lower().strip()
            page["domain"] = domain_of("https://" + title) if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", title) else page.get("domain")
        pages[i] = page
    spans = _support_spans(res.text, res.supports)
    sents, unusable = [], []
    for k, (text, st, en) in enumerate(sentences(res.text)):
        idx = sorted({c for (a, b, cs) in spans if a < en and st < b for c in cs})
        nums = [n for n in numbers.extract(text) if len(re.sub(r"\D", "", n["raw"])) >= 2]
        cits = []
        for c in idx:
            ch, page = res.chunks[c] if c < len(res.chunks) else {}, pages.get(c, {})
            fetched = bool(page.get("ok"))
            vals = numbers.values(page.get("text") or "") if fetched else []
            num_ok = fetched and all(numbers.found(n, vals) for n in nums)
            dom = page.get("domain")
            cits.append(dict(url=page.get("final_url") or ch.get("uri"), title=ch.get("title"), domain=dom,
                             cited_text=passage(page.get("text"), nums, text) if fetched else None,
                             source_type=source_type(ctx, dom, entity), in_results=True, page_fetched=fetched,
                             numbers_ok=num_ok, fetch_error=None if fetched else page.get("error")))
        usable = any(c["in_results"] and c["page_fetched"] and c["numbers_ok"] for c in cits)
        entry = dict(text=text, citations=cits, numbers_ok=all(c["numbers_ok"] for c in cits) if cits else False, usable=usable)
        if usable:
            sents.append(entry)
        else:
            unusable.append(dict(text=text, reason="no citation" if not cits else
                                 ("page not fetched" if not any(c["page_fetched"] for c in cits) else "numbers not on the cited page")))
    conflict = any(s["text"].lower().startswith("sources disagree") for s in sents + unusable)
    not_found = res.text.strip().lower().startswith("not found")
    ok_types = FOUND_FROM[kind]
    if not sents:
        status = "not_found" if not_found or not res.text.strip() else "unsure"
    elif any(c["source_type"] in ok_types and c["numbers_ok"] and c["page_fetched"] for s in sents for c in s["citations"]):
        status = "found"
    else:
        status = "unsure"
    return sents, unusable, status, conflict


# ---------------------------------------------------------------- operations
def _cache_key(question, kind, entity):
    n = re.sub(r"\s+", " ", question.lower()).strip(" ?.!")
    return hashlib.sha1(f"{n}|{kind}|{(entity or '').lower()}".encode()).hexdigest()


def _ref_key(ref_id):
    return "refs/" + ref_id[len("ref:"):] + ".json"


def lookup(ctx, args):
    q, kind, entity = (args.get("question") or "").strip(), args.get("kind"), args.get("entity")
    if kind not in KINDS:
        raise ToolError("bad_input", f"kind is one of {', '.join(KINDS)}")
    why = privacy_problem(q, ctx.source.party_names() if ctx.source else [])
    if why:
        raise ToolError("personal_data_in_question", f"the question contains {why}; ask about the rule or product, never the user")
    from smart_human.agent.dossier.query_guard import query_problem
    guarded = query_problem(q, ctx.source.party_names() if ctx.source else [])
    if guarded:
        raise ToolError("personal_data_in_question", f"the question contains {guarded}; name only a provider, product, plan or rule")
    today = (ctx.run.send_date or ctx.run.data_cutoff or date.today().isoformat())[:10]
    ck = f"ref_cache/{_cache_key(q, kind, entity)}.json"
    hit = ctx.shared.get_json(ck)
    if hit and hit.get("valid_until", "") >= today:
        rec = ctx.shared.get_json(_ref_key(hit["ref_id"]))
        if rec:
            return _with_web_id(ctx, dict(rec, cached=True))
    if ctx.llm is None:
        raise ToolError("not_configured", "no LLM provider for reference lookups")
    system, meta = ctx.assets.prompt("t4_lookup")
    role = ctx.state.get("_roles", {}).get("t4_lookup", {})
    max_searches = int((ctx.assets.json("limits.toml").get("reference_lookup") or {}).get("max_web_searches_per_lookup") or 4)
    try:
        res = ctx.llm.search(system, f"{q}\n(Today is {today}.)", model=role.get("model") or None, thinking=role.get("thinking") or "low")
        if getattr(res, "queries", None) and len(res.queries) > max_searches:
            res.queries = list(res.queries)[:max_searches]
    except Exception as e:
        raise ToolError("search_failed", f"{type(e).__name__}: {e}"[:300])
    fetcher = ctx.state.get("_fetcher") or HttpFetcher()
    sents, unusable, status, conflict = build(ctx, q, kind, entity, res, fetcher)
    ref_id = ctx.counter.next("ref")
    for i, s in enumerate(sents):
        s["sid"] = f"{ref_id}#s{i + 1}"
    rec = dict(ref_id=ref_id, status=status, conflict=conflict, kind=kind, question=q, entity=entity, need=args.get("need"),
               summary=" ".join(s["text"] for s in sents[:3]), sentences=sents, unusable=unusable, queries=res.queries,
               fetched_at=today, valid_until=(date.fromisoformat(today) + timedelta(days=VALID_DAYS[kind])).isoformat(),
               model=res.model, prompt_version=meta.get("version"), cached=False)
    ctx.shared.put_json(_ref_key(ref_id), rec)
    ctx.shared.put_json(ck, dict(ref_id=ref_id, valid_until=rec["valid_until"]))
    ctx.shared.append_jsonl("lookup_log.jsonl", dict(ref_id=ref_id, question=q, kind=kind, entity=entity, status=status,
                                                     queries=res.queries, cost=res.cost, run_id=ctx.run.run_id, at=today))
    if ctx.trace:
        ctx.trace.event(tool="t4_search", inp=dict(q=q, kind=kind), output_ids=[ref_id], tokens=total_tokens(res.usage),
                        usage=dict(res.usage or {}), cost=res.cost)
    return _with_web_id(ctx, rec)


def _with_web_id(ctx, rec):
    """A found lookup also gets a w### id so dossier_facts and dossier_calc can use it."""
    if not isinstance(rec, dict) or rec.get("status") != "found":
        return rec
    store = ctx.get("dossier/web.json") or {"values": []}
    values = list(store.get("values") or [])
    have = next((v for v in values if v.get("ref_id") == rec.get("ref_id")), None)
    if have:
        rec = dict(rec, web_id=have["id"])
        return rec
    wid = f"w{len(values) + 1:03d}"
    num = None
    from smart_human.agent.core.numbers import values as numbers_in
    nums = numbers_in(rec.get("summary") or "")
    if nums:
        num = nums[0]
    values.append(dict(id=wid, ref_id=rec.get("ref_id"), value=num if num is not None else rec.get("summary"),
                       number=num, text=rec.get("summary") or "", entity=rec.get("entity") or "",
                       label=rec.get("kind") or "web", as_of=rec.get("fetched_at") or ""))
    ctx.put("dossier/web.json", {"values": values})
    return dict(rec, web_id=wid)


def get_ref_record(ctx, any_id):
    base, _, sid = any_id.partition("#")
    rec = ctx.shared.get_json(_ref_key(base))
    if not rec:
        return None
    if not sid:
        return rec
    s = next((x for x in rec.get("sentences", []) if x.get("sid") == any_id), None)
    if not s:
        return None
    return dict(s, ref_id=base, status=rec["status"], conflict=rec.get("conflict", False), kind=rec["kind"],
                valid_until=rec.get("valid_until"))


def get_ref(ctx, args):
    rid = args.get("ref_id") or ""
    rec = get_ref_record(ctx, rid)
    if not rec:
        raise ToolError("not_found", f"no reference {rid}")
    return rec


def verify_support(ctx, sids, claim_text):
    """Per sentence: yes / partly / no, with a reason. Cached per (sentence, claim). Returns {sid: {verdict, reason}}."""
    out = {}
    for sid in sids:
        ck = f"verify_cache/{hashlib.sha1((sid + '|' + claim_text).encode()).hexdigest()}.json"
        hit = ctx.shared.get_json(ck)
        if hit:
            out[sid] = hit
            continue
        s = get_ref_record(ctx, sid)
        if not s:
            out[sid] = dict(verdict="no", reason="no such sentence")
            continue
        if ctx.llm is None:
            out[sid] = dict(verdict="unchecked", reason="no LLM provider for the support check")
            continue
        if ctx.assets.prompt_is_placeholder("verify_support") and getattr(ctx.llm, "name", "") != "mock":
            # never ask a real model with a placeholder prompt; unchecked fails T6 check 5, so the claim is not stated as fact
            out[sid] = dict(verdict="unchecked", reason="prompts/verify_support.md is a placeholder: support check not run")
            continue
        quote = " | ".join(c.get("cited_text") or "" for c in s.get("citations", []))
        prompt, _ = ctx.assets.prompt("verify_support")
        user_text = prompt.replace("{claim}", claim_text).replace("{quote}", quote)
        from smart_human.agent.llm.agent_loop import run_agent
        res = run_agent(ctx, "verify_support", user_text=user_text, system=prompt)
        v = (res.submitted or {}) if res else {}
        if v.get("verdict") not in ("yes", "partly", "no") and res and res.text:
            parsed = _parse_json_answer(res.text)
            if parsed:
                v = parsed
        verdict = v.get("verdict") if v.get("verdict") in ("yes", "partly", "no") else None
        if not verdict:
            out[sid] = dict(verdict="unchecked", reason=(res.text[:200] if res and res.text else (res.stopped if res else "no answer")))
            continue
        out[sid] = dict(verdict=verdict, reason=str(v.get("reason") or "")[:300])
        ctx.shared.put_json(ck, out[sid])
    return out


def _parse_json_answer(text):
    """The same lenient JSON extract T4 uses for a model answer in the text."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        obj = json.loads(t)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        m = re.search(r"\{.*\}", t, re.S)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except ValueError:
            return None


def submit_support(ctx, args):
    return dict(recorded=True, verdict=args.get("verdict"), reason=args.get("reason", ""))


def register(reg):
    reg.tool("t4_lookup", "Look up outside knowledge with citations: a rule, eligibility, a price or plan, a product type, a regulator list, "
             "what an institution is, or a rate. One precise question; never put the user's data in it. Every knowledge claim must cite a "
             "usable sentence (ref:...#sN) from a lookup whose status is found.",
             schema(dict(question=S(), kind=S(" | ".join(KINDS)), entity=S("the institution or scheme asked about, if any"),
                         need=S("one line: why you need it")), ["question", "kind"]), roles=("investigator", "card"))(lookup)
    reg.tool("t4_get_ref", "Read a stored lookup (ref:...) or one sentence (ref:...#sN).", schema(dict(ref_id=S()), ["ref_id"]),
             roles=("investigator", "auditor", "writer"))(get_ref)
    reg.tool("submit_support", "Your answer: does the quote support the claim? verdict yes | partly | no, and a one-line reason.",
             schema(dict(verdict=S("yes | partly | no"), reason=S()), ["verdict", "reason"]), roles=("verify_support",))(submit_support)
