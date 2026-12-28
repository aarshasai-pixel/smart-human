"""cards_input and cards_submit: the platform stage input and the stored stage answer.

The worker cards engine builds the same input text and stores answers through the same apply functions,
so a mock answer produces the same candidates on both paths.
"""
import json
import re
import threading

from smart_human.agent.core.errors import tool_error
from smart_human.agent.dossier.prepare import load_run
from smart_human.agent.tools.base import S, schema

STAGES = ("understand", "sweep", "explore", "specialist", "card", "gap", "support", "group", "repeats",
          "consolidate", "prioritize")
OPEN = ("draft", "proposed", "passed", "fixed")
_LOAD_LOCK = threading.RLock()
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)


def cfg_of(ctx):
    return ctx.assets.json("investigator_cards_v1.json")


def specialist_groups(ctx):
    groups = cfg_of(ctx).get("specialist_groups")
    if groups:
        return tuple(groups)
    from smart_human.agent.steps.s05_cards import GROUPS
    return GROUPS


def _dossier_text(ctx):
    d = load_run(ctx) or {}
    return d.get("text") or ""


def _brief(ctx):
    from smart_human.agent.steps.s05_cards import _brief_text
    return _brief_text(ctx.get("cards/brief.json") or {})


def _cands(ctx):
    rec = ctx.get("cards/candidates.json") or {}
    return rec.get("cands") or {}


def _save_cands(ctx, cands):
    ctx.put("cards/candidates.json", {"cands": cands})


def _cards(ctx):
    rec = ctx.get("cards/specialists.json") or {}
    built = ctx.get("cards/built.json") or {}
    return list(built.get("cards") or rec.get("cards") or [])


def sweep_batches(ctx):
    catalogue = (ctx.assets.json("catalogue.json") or {}).get("entries") or []
    size = int(cfg_of(ctx).get("sweep_batch_size") or 10)
    return [catalogue[i:i + size] for i in range(0, len(catalogue), size)]


def sweep_parts(ctx):
    return [f"b{i + 1}" for i in range(len(sweep_batches(ctx)))]


def lens_ids(ctx):
    return [l["id"] for l in (ctx.assets.json("lenses.json") or {}).get("lenses") or []]


def hunches(ctx):
    rows = (ctx.assets.json("hunches_v1.json") or {}).get("hunches") or []
    return [h for h in rows if not h.get("merged_into") and h.get("source") != "v2_catalogue"]


def _playbook(ctx, group):
    try:
        text, _ = ctx.assets.prompt(f"cards/playbooks/{group}")
        return text
    except Exception:
        return ""


def _hunch_lines(rows):
    from smart_human.agent.steps.s05_cards import _hunch_lines as lines
    return lines(rows)


def stage_input(ctx, stage, part=""):
    """The user-part text for one stage and part, dossier first where the engine passes a prefix."""
    text = _dossier_text(ctx)
    if not text and stage not in ("support", "group", "repeats", "consolidate", "prioritize"):
        return None, tool_error("no_dossier", "this run has no dossier: the profile page is missing")
    part = "" if part is None else str(part)
    brief = _brief(ctx)
    prefix = text

    if stage == "understand":
        body = "Write the situation brief now."
        return dict(stage=stage, part="", text=f"{prefix}\n\n# INPUT\n{body}", input=body, prefix=prefix), None

    if stage == "sweep":
        parts = sweep_parts(ctx)
        if part not in parts:
            return None, tool_error("unknown_part", "valid parts: " + ", ".join(parts))
        if ctx.get("cards/brief.json") is None:
            return None, tool_error("not_ready", "understand has not been stored")
        batch = sweep_batches(ctx)[parts.index(part)]
        body = (f"{brief}\n\n## Catalogue patterns to check (answer every one)\n"
                f"{json.dumps(batch, ensure_ascii=False, indent=1)}")
        return dict(stage=stage, part=part, text=f"{prefix}\n\n# INPUT\n{body}", input=body, prefix=prefix), None

    if stage == "explore":
        ids = lens_ids(ctx)
        if part not in ids:
            return None, tool_error("unknown_part", "valid parts: " + ", ".join(ids))
        lens = next(l for l in (ctx.assets.json("lenses.json") or {}).get("lenses") or [] if l["id"] == part)
        body = f"{brief}\n\n## Your lens: {lens['id']}\n{lens['question']}"
        return dict(stage=stage, part=part, text=f"{prefix}\n\n# INPUT\n{body}", input=body, prefix=prefix), None

    if stage == "specialist":
        groups = list(specialist_groups(ctx))
        if part not in groups:
            return None, tool_error("unknown_part", "valid parts: " + ", ".join(groups))
        by = {}
        for h in hunches(ctx):
            by.setdefault(h.get("library_group") or "synthesis", []).append(h)
        live = [c for c in _cands(ctx).values() if c.get("status") != "dropped"]
        findings = "\n".join(f"- {c['id']}: {c.get('title') or str(c.get('claim', ''))[:140]}" for c in live)
        leads = ctx.get("checker_findings.json") or []
        lead_txt = "\n".join(f"- {r.get('id')} {r.get('text')}" for r in leads) or "- none"
        lib = by.get(part, [])
        body = (f"{brief}\n\n## Your area group: {part}\n\n## Specialist notes\n{_playbook(ctx, part)}\n\n"
                f"## Known hunches for this area ({len(lib)})\n{_hunch_lines(lib) or '- none'}\n\n"
                f"## Checks code ran\n{lead_txt}\n\n"
                f"## Findings so far from the broad sweep and lenses ({len(live)})\n{findings or '- none'}")
        return dict(stage=stage, part=part, text=f"{prefix}\n\n# INPUT\n{body}", input=body, prefix=prefix), None

    if stage == "card":
        cards = {c["id"]: c for c in _cards(ctx)}
        # also look in built rounds
        for key in ("cards/built.json", "cards/gap_built.json", "cards/fill_built.json"):
            for c in (ctx.get(key) or {}).get("cards") or []:
                cards[c["id"]] = c
        if part not in cards:
            return None, tool_error("unknown_part", "valid parts: " + ", ".join(sorted(cards)[:40]))
        card = cards[part]
        d = load_run(ctx) or {}
        derived = d.get("derived")
        derived_txt = "\n".join(f"- {derived.line(x)}" for x in (derived.rows if derived else [])) or "- none"
        state_block = ((ctx.get("dossier/state.json") or {}).get("block") or "")
        brief_sum = (ctx.get("cards/brief.json") or {}).get("summary") or ""
        static_note = f"## Brief\n{brief_sum}\n\n{state_block}\n## Numbers worked out by code\n{derived_txt}\n"
        facts = d.get("facts")
        preload = ""
        if facts:
            lines = [facts.line(facts.get(i)) for i in card.get("evidence_ids") or [] if isinstance(i, str) and facts.get(i)]
            if lines:
                preload = "\n\n## Cited accounts' rows (already loaded)\n" + "\n".join(lines)
        body = (f"## Area playbook\n{_playbook(ctx, card.get('group') or '')}\n\n"
                f"## Hunch card\n{json.dumps(card, ensure_ascii=False, indent=1)}\n{preload}")
        return dict(stage=stage, part=part, text=f"{static_note}\n\n# INPUT\n{body}", input=body, prefix=static_note), None

    if stage == "gap":
        live_titles = [f"- {f.get('finding_id')}: {f.get('title')}" for f in ctx.rows("findings.jsonl")]
        live_titles += [f"- {c['id']}: {c.get('title')}" for c in _cands(ctx).values() if c.get("status") != "dropped"]
        leads = ctx.get("checker_findings.json") or []
        v1 = "\n".join(f"- {c.get('id')} {c.get('text')}" for c in leads)
        body = (f"{brief}\n\n## Insights already found\n" + ("\n".join(live_titles) or "- none")
                + (f"\n\n## Checks code ran\n{v1}" if v1 else "")
                + "\n\nFind what is still missing. An angle the data cannot support is answered \"data can't support\".")
        return dict(stage=stage, part="", text=f"{prefix}\n\n# INPUT\n{body}", input=body, prefix=prefix), None

    if stage == "support":
        batches = support_batches(ctx)
        ids = [f"s{i + 1}" for i in range(len(batches))]
        if part not in ids:
            return None, tool_error("unknown_part", "valid parts: " + (", ".join(ids) or "none"))
        from smart_human.agent.steps.s_cards_package import _cited
        items = [_cited(ctx, f) for f in batches[ids.index(part)]]
        body = json.dumps(items, ensure_ascii=False, indent=1)
        return dict(stage=stage, part=part, text=f"# INPUT\n{body}", input=body, prefix=""), None

    if stage in ("group", "repeats"):
        rows = [f for f in ctx.rows("findings.jsonl") if f.get("status") in OPEN]
        listing = json.dumps([dict(id=f["finding_id"], title=f.get("title"),
                                   claim=" ".join(c.get("text") or "" for c in f.get("claims") or []),
                                   evidence_ids=[s for c in f.get("claims") or [] for s in c.get("support") or []])
                              for f in rows], ensure_ascii=False, indent=1)
        body = f"## Insights ({len(rows)})\n{listing}"
        return dict(stage=stage, part="", text=f"# INPUT\n{body}", input=body, prefix=""), None

    if stage == "consolidate":
        stories = ((ctx.get("cards/stories_built.json") or {}).get("stories") or {})
        if part not in stories:
            return None, tool_error("unknown_part", "valid parts: " + (", ".join(stories) or "none"))
        members = [f for f in ctx.rows("findings.jsonl") if f.get("finding_id") in set(stories[part])]
        cards = [dict(id=f["finding_id"], title=f.get("title"),
                      claim=" ".join(c.get("text") or "" for c in f.get("claims") or []),
                      action=(f.get("action") or {}).get("text") if isinstance(f.get("action"), dict) else f.get("action"),
                      evidence_ids=[s for c in f.get("claims") or [] for s in c.get("support") or []])
                 for f in members]
        body = (f"## Story: {part}\n## The {len(members)} insights in this story\n"
                f"{json.dumps(cards, ensure_ascii=False, indent=1)}")
        return dict(stage=stage, part=part, text=f"# INPUT\n{body}", input=body, prefix=""), None

    if stage == "prioritize":
        rows = [f for f in ctx.rows("findings.jsonl") if f.get("status") in ("proposed", "passed")]
        listing = [dict(id=f["finding_id"], title=f.get("title"), status=f.get("status"),
                        claim=" ".join(c.get("text") or "" for c in f.get("claims") or []))
                   for f in rows]
        brief_sum = (ctx.get("cards/brief.json") or {}).get("summary") or ""
        body = f"## Brief\n{brief_sum}\n\n## Checked insights\n{json.dumps(listing, ensure_ascii=False, indent=1)}"
        return dict(stage=stage, part="", text=f"# INPUT\n{body}", input=body, prefix=""), None

    return None, tool_error("bad_stage", "stage must be one of " + ", ".join(STAGES))


def support_batches(ctx):
    stored = (ctx.get("cards/support_batches.json") or {}).get("ids")
    if stored:
        by_id = {f["finding_id"]: f for f in ctx.rows("findings.jsonl")}
        return [[by_id[i] for i in batch if i in by_id] for batch in stored]
    rows = [f for f in ctx.rows("findings.jsonl") if f.get("status") in OPEN]
    size = int(cfg_of(ctx).get("support_batch_size") or 6)
    return [rows[i:i + size] for i in range(0, len(rows), size)]


def cards_input(ctx, args):
    stage = args.get("stage") or ""
    part = args.get("part") or ""
    if stage not in STAGES:
        return tool_error("bad_stage", "stage must be one of " + ", ".join(STAGES))
    got, err = stage_input(ctx, stage, part)
    if err:
        return err
    _remember_load(ctx, stage, got["part"])
    return dict(stage=got["stage"], part=got["part"], text=got["text"])


def _open_loads(ctx):
    """{stage: [parts]} loaded and not yet submitted. Card requests run at the same time on one context, so one
    'last loaded part' would file one card's answer under another card."""
    rec = ctx.get("cards/loaded.json") or {}
    if not isinstance(rec, dict):
        return {}, ""
    opened = rec.get("open")
    if not isinstance(opened, dict):
        opened = {rec["stage"]: [rec.get("part") or ""]} if rec.get("stage") in STAGES else {}
    return {k: list(v) for k, v in opened.items() if k in STAGES and v}, rec.get("stage") or ""


def _remember_load(ctx, stage, part):
    with _LOAD_LOCK:
        opened, _ = _open_loads(ctx)
        parts = [p for p in opened.get(stage, []) if p != part] + [part]
        opened[stage] = parts[-200:]
        ctx.put("cards/loaded.json", dict(stage=stage, part=part, open=opened))


def _forget_load(ctx, stage, part):
    with _LOAD_LOCK:
        opened, last = _open_loads(ctx)
        parts = [p for p in opened.get(stage, []) if p != part]
        if parts:
            opened[stage] = parts
        else:
            opened.pop(stage, None)
        ctx.put("cards/loaded.json", dict(stage=last, part="", open=opened))


def _ids_in(stage, result):
    """Item ids an answer names, used to tell which open part it answers."""
    if not isinstance(result, dict):
        return set()
    got = set(answered_ids(stage, result))
    if stage == "specialist":
        got |= {c.get("hunch_id") for c in result.get("cards") or [] if isinstance(c, dict) and c.get("hunch_id")}
    if stage == "consolidate":
        got |= {m for ins in result.get("insights") or [] if isinstance(ins, dict)
                for m in ins.get("member_ids") or [] if isinstance(m, str)}
    if stage == "card":
        cand = result.get("candidate") if isinstance(result.get("candidate"), dict) else {}
        got |= {e for e in _cited_ids(cand) if isinstance(e, str)}
    got.discard(None)
    return got


def _part_items(ctx, stage, part):
    if stage == "consolidate":
        return set(((ctx.get("cards/stories_built.json") or {}).get("stories") or {}).get(part) or [])
    if stage == "card":
        for key in ("cards/built.json", "cards/gap_built.json", "cards/fill_built.json"):
            for c in (ctx.get(key) or {}).get("cards") or []:
                if c.get("id") == part:
                    return {e for e in c.get("evidence_ids") or [] if isinstance(e, str)}
        return set()
    return set(expected_ids(ctx, stage, part))


def _infer_part(ctx, stage, parts, result):
    """The open part whose items the answer names most, when exactly one wins. Explore answers carry no item ids,
    and their lens is only a label, so the oldest open lens takes them."""
    if stage == "explore":
        return parts[0]
    got = _ids_in(stage, result)
    if not got:
        return None
    scored = sorted(((len(got & _part_items(ctx, stage, p)), p) for p in parts), reverse=True)
    if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


def _resolve_target(ctx, stage, part, result=None):
    """The (stage, part) this submit belongs to. A stage or part the model got wrong is taken from the loads when
    that is unambiguous, then from the items the answer names; otherwise the error lists the open parts."""
    opened, last = _open_loads(ctx)
    if not opened:
        return stage, part, None
    if stage not in opened:
        by_part = [s for s, parts in opened.items() if part and part in parts]
        res = _coerce_result(result) if result is not None else None
        shapes = cfg_of(ctx).get("shapes") or {}
        by_shape = [s for s in opened if isinstance(res, dict) and (shapes.get(s) or {}).get("required")
                    and all(k in res for k in shapes[s]["required"])]
        if len(by_part) == 1:
            stage = by_part[0]
        elif len(by_shape) == 1:
            stage = by_shape[0]
        elif len(opened) == 1:
            stage = next(iter(opened))
        elif last in opened:
            stage = last
        else:
            return stage, part, tool_error("bad_stage", "stage must be one of the loaded stages: " + ", ".join(opened))
    parts = opened[stage]
    if part in parts:
        return stage, part, None
    if len(parts) == 1:
        return stage, parts[0], None
    guess = _infer_part(ctx, stage, parts, _coerce_result(result)) if result is not None else None
    if guess is not None:
        return stage, guess, None
    return stage, part, tool_error("part_mismatch", "give the part shown in your loaded input; open parts: "
                                   + ", ".join(p or "(none)" for p in parts[:12]))


def _parse_result(value):
    """A dict, or the first JSON object in a string (code fences and trailing text are ignored)."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        text = _FENCE.sub("", value.strip()).strip()
        start = text.find("{")
        if start >= 0:
            try:
                parsed, _ = json.JSONDecoder(strict=False).raw_decode(text[start:])
            except json.JSONDecodeError:
                return value
            return parsed if isinstance(parsed, dict) else value
    return value


def _coerce_result(result):
    """Accept a JSON string, or a Gemini wrapper object whose '_' field holds the real answer."""
    result = _parse_result(result)
    if not isinstance(result, dict):
        return result
    inner = _parse_result(result.get("_"))
    if isinstance(inner, dict):
        merged = dict(inner)
        for k, v in result.items():
            if k != "_" and k not in merged:
                merged[k] = v
        return merged
    return result


def _store_key(stage, part):
    return f"cards/{stage}/{part or 'one'}.json"


_ID_RANGE = re.compile(r"^([A-Za-z]+)(\d+)\s*-\s*(?:[A-Za-z]+)?(\d+)$")


def _expand_one_id(raw):
    text = str(raw or "").strip()
    if not text:
        return []
    m = _ID_RANGE.match(text)
    if not m:
        return [text]
    prefix, a, b = m.group(1), int(m.group(2)), int(m.group(3))
    if b < a or (b - a) > 40:
        return [text]
    width = max(len(m.group(2)), len(m.group(3)))
    return [f"{prefix}{n:0{width}d}" for n in range(a, b + 1)]


def _expand_ids(values):
    out = []
    for v in values or []:
        if not isinstance(v, str):
            continue
        for piece in v.split(","):
            out.extend(_expand_one_id(piece))
    return out


def _normalize_ids(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in ("evidence_ids", "ids") and isinstance(v, list):
                out[k] = _expand_ids(v)
            else:
                out[k] = _normalize_ids(v)
        return out
    if isinstance(obj, list):
        return [_normalize_ids(v) for v in obj]
    return obj


def _cited_ids(obj, out=None):
    out = [] if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("evidence_ids", "ids") and isinstance(v, list):
                out += _expand_ids(v)
            else:
                _cited_ids(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _cited_ids(v, out)
    return out


def _unknown_ids(ctx, result):
    from smart_human.agent.tools.resolve import resolve
    bad = []
    for i in dict.fromkeys(_cited_ids(result)):
        if i.startswith(("f", "d", "r_", "w", "sms:", "email:", "doc:", "bureau:", "app:", "fact:", "chk:", "find:")):
            got = resolve(ctx, i)
            if not got.get("exists"):
                # finding ids in support/group are find:...; also accept raw finding_id
                if not any(f.get("finding_id") == i for f in ctx.rows("findings.jsonl")):
                    bad.append(i)
    return bad


def _add_candidate(ctx, c, source, **trail):
    if not isinstance(c, dict) or not (c.get("claim") or c.get("title")):
        return None
    cands = _cands(ctx)
    cid = f"c{len(cands) + 1:03d}"
    rec = dict(c, id=cid, source=source, trail=trail, status="live")
    rec.setdefault("evidence_ids", [])
    cands[cid] = rec
    _save_cands(ctx, cands)
    return cid


def expected_ids(ctx, stage, part):
    if stage == "sweep":
        parts = sweep_parts(ctx)
        if part not in parts:
            return []
        return [e["id"] for e in sweep_batches(ctx)[parts.index(part)]]
    if stage == "specialist":
        return [h["id"] for h in hunches(ctx) if (h.get("library_group") or "synthesis") == part]
    if stage == "gap":
        return [c.get("id") for c in (ctx.get("checker_findings.json") or []) if c.get("id")]
    if stage == "support":
        batches = support_batches(ctx)
        ids = [f"s{i + 1}" for i in range(len(batches))]
        if part not in ids:
            return []
        return [f["finding_id"] for f in batches[ids.index(part)]]
    if stage in ("group", "repeats"):
        return [f["finding_id"] for f in ctx.rows("findings.jsonl") if f.get("status") in OPEN]
    return []


def answered_ids(stage, result):
    if stage == "sweep":
        return {i.get("catalogue_id") for i in (result.get("items") or []) if i.get("catalogue_id")}
    if stage == "specialist":
        return {s.get("hunch_id") for s in (result.get("screen") or []) if isinstance(s, dict) and s.get("hunch_id")}
    if stage == "gap":
        ids = {x.get("v1") for x in (result.get("v1_covered") or []) if isinstance(x, dict)}
        ids |= {x.get("v1") for x in (result.get("v1_not_used") or []) if isinstance(x, dict)}
        return ids
    if stage == "support":
        return {v.get("id") for v in (result.get("verdicts") or []) if isinstance(v, dict)}
    if stage in ("group", "repeats"):
        ids = set()
        for st in result.get("stories") or []:
            ids |= {i for i in (st.get("ids") or []) if isinstance(i, str)}
        return ids
    return set()


def _merge_result(stage, first, second):
    out = dict(first)
    if stage == "sweep":
        have = {i.get("catalogue_id"): i for i in (first.get("items") or [])}
        for i in second.get("items") or []:
            have[i.get("catalogue_id")] = i
        out["items"] = list(have.values())
    elif stage == "specialist":
        have = {s.get("hunch_id"): s for s in (first.get("screen") or []) if isinstance(s, dict)}
        for s in second.get("screen") or []:
            if isinstance(s, dict):
                have[s.get("hunch_id")] = s
        out["screen"] = list(have.values())
        out["cards"] = list(first.get("cards") or []) + list(second.get("cards") or [])
    elif stage == "gap":
        out["candidates"] = list(first.get("candidates") or []) + list(second.get("candidates") or [])
        out["v1_covered"] = list(first.get("v1_covered") or []) + list(second.get("v1_covered") or [])
        out["v1_not_used"] = list(first.get("v1_not_used") or []) + list(second.get("v1_not_used") or [])
    elif stage == "support":
        have = {v.get("id"): v for v in (first.get("verdicts") or [])}
        for v in second.get("verdicts") or []:
            have[v.get("id")] = v
        out["verdicts"] = list(have.values())
    elif stage in ("group", "repeats"):
        out["stories"] = list(second.get("stories") or first.get("stories") or [])
    else:
        out = dict(second)
    return out


def apply_understand(ctx, result):
    brief = result if isinstance(result, dict) else {"summary": "", "tensions": []}
    ctx.put("cards/brief.json", brief)
    return dict(candidates=0, drafts=[])


def apply_sweep(ctx, result, part=""):
    ids = []
    log = list((ctx.get("cards/sweep.json") or {}).get("items") or [])
    have = {x.get("catalogue_id") for x in log}
    for item in (result or {}).get("items") or []:
        made = []
        if item.get("verdict") == "applies":
            for c in item.get("candidates") or ([item["candidate"]] if item.get("candidate") else []):
                c = dict(c)
                c.setdefault("catalogue_id", item.get("catalogue_id"))
                cid = _add_candidate(ctx, c, "sweep", catalogue_id=item.get("catalogue_id"))
                if cid:
                    made.append(cid)
                    ids.append(cid)
        row = dict(catalogue_id=item.get("catalogue_id"), verdict=item.get("verdict"),
                   why=item.get("why"), evidence_ids=item.get("evidence_ids"), candidates=made)
        if item.get("catalogue_id") in have:
            log = [row if x.get("catalogue_id") == item.get("catalogue_id") else x for x in log]
        else:
            log.append(row)
            have.add(item.get("catalogue_id"))
    ctx.put("cards/sweep.json", {"items": log})
    return dict(candidates=len(ids), drafts=[])


def apply_explore(ctx, result, part=""):
    log = dict((ctx.get("cards/explore.json") or {}).get("by_lens") or {})
    ids = []
    for c in (result or {}).get("candidates") or []:
        cid = _add_candidate(ctx, dict(c, lens=part), "explore", lens=part)
        if cid:
            ids.append(cid)
    log[part] = ids
    ctx.put("cards/explore.json", {"by_lens": log})
    return dict(candidates=len(ids), drafts=[])


def apply_specialist(ctx, result, part=""):
    cards = list((ctx.get("cards/specialists.json") or {}).get("cards") or [])
    log = dict((ctx.get("cards/specialists.json") or {}).get("by_group") or {})
    got = []
    by = {}
    for h in hunches(ctx):
        by.setdefault(h.get("library_group") or "synthesis", []).append(h)
    for card in (result or {}).get("cards") or []:
        if not isinstance(card, dict) or not card.get("question"):
            continue
        card = dict(card, id=f"h{len(cards) + 1:03d}", group=part)
        cards.append(card)
        got.append(card["id"])
    screen = [s for s in (result or {}).get("screen") or [] if isinstance(s, dict)]
    have = {c.get("hunch_id") for c in cards if c.get("group") == part}
    lib = {h["id"]: h for h in by.get(part, [])}
    for s in screen:
        h = lib.get(s.get("hunch_id"))
        if s.get("verdict") == "applies" and h and h["id"] not in have:
            card = dict(id=f"h{len(cards) + 1:03d}", group=part, hunch_id=h["id"], area=h.get("area"),
                        title=(h.get("question") or "")[:90], question=h["question"], why=h.get("why"),
                        confirms=h.get("confirms"), kills=h.get("kills"),
                        evidence_ids=[e for e in s.get("evidence_ids") or [] if isinstance(e, str)],
                        ask_first=h.get("ask") or "")
            cards.append(card)
            got.append(card["id"])
            have.add(h["id"])
    log[part] = dict(cards=got, screen=len(screen), library=len(by.get(part, [])))
    ctx.put("cards/specialists.json", {"by_group": log, "cards": cards})
    return dict(candidates=0, drafts=[])


def apply_gap(ctx, result):
    ids = []
    for c in (result or {}).get("candidates") or []:
        cid = _add_candidate(ctx, c, "gap")
        if cid:
            ids.append(cid)
    ctx.put("cards/gap.json", {"added": ids, "reasoning": (result or {}).get("reasoning"),
                               "v1_covered": (result or {}).get("v1_covered") or [],
                               "v1_not_used": (result or {}).get("v1_not_used") or []})
    return dict(candidates=len(ids), drafts=[])


def _existing_card_finding(ctx, result, part):
    """Reuse a finding this card already stored through t6_propose_finding."""
    rows = ctx.rows("findings.jsonl")
    fid = str((result or {}).get("finding_id") or "").strip()
    if fid:
        have = next((r for r in rows if r.get("finding_id") == fid), None)
        if have:
            return dict(status=have.get("status") or "proposed", finding_id=fid)
    extras = ctx.get("cards/finding_fields.json") or {}
    for stored_id, rec in extras.items():
        if rec.get("card_id") == part and any(r.get("finding_id") == stored_id for r in rows):
            return dict(status="proposed", finding_id=stored_id)
    return None


def apply_card(ctx, result, part=""):
    from smart_human.agent.steps.s05_cards import candidate_to_finding
    from smart_human.agent.tools.t6_propose import propose as t6_propose
    cards = {c["id"]: c for c in _cards(ctx)}
    for key in ("cards/built.json", "cards/gap_built.json", "cards/fill_built.json"):
        for c in (ctx.get(key) or {}).get("cards") or []:
            cards[c["id"]] = c
    card = cards.get(part) or dict(id=part)
    ans = str((result or {}).get("answer") or "").lower()
    drafts = []
    cand = (result or {}).get("candidate")
    if ans in ("yes", "uncertain") and isinstance(cand, dict) and (cand.get("claim") or cand.get("title")):
        finding = candidate_to_finding(ctx, cand, card)
        stored = _existing_card_finding(ctx, result, part)
        if stored is None:
            stored = t6_propose(ctx, dict(finding, _phase="card"))
        if stored.get("status") == "rejected":
            return dict(error="t6_rejected", reason="the checks rejected the candidate; fix these and submit again: "
                        + "; ".join(str(p) for p in stored.get("problems") or [])[:800],
                        problems=stored.get("problems") or [])
        extras = ctx.get("cards/finding_fields.json") or {}
        extras[stored["finding_id"]] = dict(finding_id=stored.get("finding_id"), card_id=part, aha=cand.get("aha"),
                                            money_formula=cand.get("money_formula"),
                                            unpriced_reason=cand.get("unpriced_reason"),
                                            ask_first=cand.get("ask_first"), steps=cand.get("steps"),
                                            claim=cand.get("claim"), answer=ans)
        ctx.put("cards/finding_fields.json", extras)
        drafts.append(stored["finding_id"])
        result = dict(result, finding_id=stored.get("finding_id"))
    elif ans == "no":
        ctx.append("coverage.jsonl", dict(area=card.get("area") or "unmapped", status="nothing_found",
                                          finding_ids=[], query_ids=[],
                                          note=(result or {}).get("why_no") or "kill condition met",
                                          card_id=part, dismissed=True))
    ctx.put(f"cards/loops/{part}.json", dict(result or {}, done=True))
    answers = ctx.get("cards/answers.json") or {}
    answers[part] = {k: (result or {}).get(k) for k in ("answer", "finding_id", "why_no", "done")}
    ctx.put("cards/answers.json", answers)
    return dict(candidates=0, drafts=drafts)


def apply_support(ctx, result, part=""):
    from smart_human.agent.steps.s_cards_package import _fields, _save_fields
    batches = support_batches(ctx)
    ids = [f"s{i + 1}" for i in range(len(batches))]
    batch = batches[ids.index(part)] if part in ids else []
    fields = _fields(ctx)
    log = list(ctx.get("cards/support.json") or [])
    by_id = {v.get("id"): v for v in (result or {}).get("verdicts") or []}
    for f in batch:
        v = by_id.get(f["finding_id"]) or {}
        verdict = v.get("verdict") or "partly"
        fields.setdefault(f["finding_id"], {})["support"] = verdict
        fields[f["finding_id"]]["support_why"] = v.get("why")
        log.append(dict(id=f["finding_id"], verdict=verdict, why=v.get("why")))
        if verdict == "no":
            ctx.replace_row("findings.jsonl", dict(f, status="held",
                                                   status_reason="support: cited facts do not support the claim"))
    _save_fields(ctx, fields)
    ctx.put("cards/support.json", log)
    return dict(candidates=0, drafts=[])


def apply_group(ctx, result, prompt="group"):
    from smart_human.agent.steps.s_cards_package import OPEN as PKG_OPEN, _fields, _save_fields
    rows = [f for f in ctx.rows("findings.jsonl") if f.get("status") in PKG_OPEN]
    fields = _fields(ctx)
    ids, seen = {f["finding_id"] for f in rows}, set()
    for st in (result or {}).get("stories") or []:
        label = str(st.get("label") or "").strip()
        for fid in st.get("ids") or []:
            if fid in ids and fid not in seen and label:
                fields.setdefault(fid, {})["story"] = label
                seen.add(fid)
    for f in rows:
        if f["finding_id"] not in seen:
            fields.setdefault(f["finding_id"], {})["story"] = f"{f.get('title') or f['finding_id']} [{f['finding_id']}]"
    from smart_human.agent.steps.s_cards_package import join_same_evidence
    fields = join_same_evidence(rows, fields)
    _save_fields(ctx, fields)
    ctx.put("cards/stories.json", {"model": result, "unassigned": sorted(ids - seen), "pass": prompt})
    stories = {}
    for f in rows:
        label = (fields.get(f["finding_id"]) or {}).get("story") or f["finding_id"]
        stories.setdefault(label, []).append(f["finding_id"])
    ctx.put("cards/stories_built.json", {"stories": stories, "pass": prompt})
    return dict(candidates=0, drafts=[])


def apply_consolidate(ctx, result, part=""):
    ctx.put(f"cards/consolidate/{part or 'one'}.json", result or {})
    return dict(candidates=0, drafts=[])


def apply_prioritize(ctx, result):
    ctx.put("cards/prioritize.json", result or {"order": []})
    return dict(candidates=0, drafts=[])


APPLY = dict(understand=apply_understand, sweep=apply_sweep, explore=apply_explore, specialist=apply_specialist,
             gap=apply_gap, card=apply_card, support=apply_support, consolidate=apply_consolidate,
             prioritize=apply_prioritize)


def apply_stage(ctx, stage, result, part=""):
    if stage in ("group", "repeats"):
        return apply_group(ctx, result, prompt=stage)
    fn = APPLY.get(stage)
    if not fn:
        return dict(candidates=0, drafts=[])
    if stage in ("sweep", "explore", "specialist", "card", "support", "consolidate"):
        return fn(ctx, result, part)
    return fn(ctx, result)


def _note_error(ctx, stage, part, out):
    """Keep the last error per part, so a part that never stores gets a reason more exact than 'did not finish'."""
    if isinstance(out, dict) and out.get("error") and stage in STAGES:
        key = f"cards/errors/{stage}/{part or 'one'}.json"
        rec = ctx.get(key) or {}
        ctx.put(key, dict(last=out["error"], count=int(rec.get("count") or 0) + 1))
    return out


def last_error(ctx, stage, part):
    return (ctx.get(f"cards/errors/{stage}/{part or 'one'}.json") or {}).get("last") or ""


def _already_stored(ctx, stage, part):
    if (ctx.get(_store_key(stage, part)) or {}).get("answer"):
        return True
    return stage == "card" and bool((ctx.get(f"cards/loops/{part}.json") or {}).get("done"))


def cards_submit(ctx, args):
    stage = args.get("stage") or ""
    part = "" if args.get("part") is None else str(args.get("part") or "")
    if str(args.get("from_reply") or "").lower() in ("true", "1", "yes"):
        # Plan step after a stage agent: the agent's final reply, handed in only when the agent did not submit.
        if stage not in STAGES:
            return tool_error("bad_stage", "stage must be one of " + ", ".join(STAGES))
        if _already_stored(ctx, stage, part):
            return dict(ok=True, skipped="already submitted")
        if not isinstance(_coerce_result(args.get("result")), dict):
            return dict(ok=False, skipped="the reply holds no result object")
        out = _submit(ctx, stage, part, dict(args, result=args.get("result")))
        if isinstance(out, dict) and not out.get("error"):
            out = dict(out, from_reply=True)
        return _note_error(ctx, stage, part, out)
    stage, part, err = _resolve_target(ctx, stage, part, args.get("result"))
    if err:
        return err
    out = _submit(ctx, stage, part, args)
    return _note_error(ctx, stage, part, out)


def _submit(ctx, stage, part, args):
    result = _coerce_result(args.get("result"))
    if stage not in STAGES:
        return tool_error("bad_stage", "stage must be one of " + ", ".join(STAGES))
    shapes = (cfg_of(ctx).get("shapes") or {}).get(stage) or {}
    need = ", ".join(shapes.get("required") or []) or "the fields your instructions name"
    if not isinstance(result, dict):
        return tool_error("bad_shape", f"result must be the JSON object your instructions ask for, as one JSON string "
                          f"starting with {{ and holding {need}")
    result = _normalize_ids(result)
    for key in shapes.get("required") or []:
        if key not in result:
            return tool_error("bad_shape", f"result needs {key} ({shapes.get('types', {}).get(key) or 'field'}); "
                              f"send the whole object as one JSON string holding {need}")
    unknown = _unknown_ids(ctx, result)
    if unknown:
        return tool_error("unknown_ids", "these ids do not exist: " + ", ".join(unknown[:12]))
    key = _store_key(stage, part)
    prior = ctx.get(key) or {}
    same = prior.get("result") == result
    if same and prior.get("answer"):
        return prior["answer"]
    submits = int(prior.get("submits") or 0)
    expect = expected_ids(ctx, stage, part)
    if submits >= 2:
        return tool_error("already_submitted", "this part was already submitted twice; do not call again")
    if submits == 1:
        missing_prev = list(prior.get("missing") or [])
        got = answered_ids(stage, result)
        if missing_prev and not got <= set(missing_prev) and stage in ("sweep", "specialist", "gap", "support"):
            # second submit should be limited to the missing ids; extra ids are ignored by merge
            pass
        merged = _merge_result(stage, prior.get("result") or {}, result)
        result = merged
    applied = apply_stage(ctx, stage, result, part)
    if applied.get("error"):
        return applied
    missing = [i for i in expect if i not in answered_ids(stage, result)]
    stored = key
    out = dict(ok=True, stored=stored, candidates=applied.get("candidates") or 0,
               drafts=applied.get("drafts") or [], missing=missing)
    if missing and submits == 0:
        out["reason"] = "answer only these, in one more cards_submit"
    if missing and submits >= 1:
        for i in missing:
            ctx.run.didnt_finish.append(dict(item=i, reason=f"{stage} did not answer {i}"))
        ctx.save_run()
        out["missing"] = missing
    ctx.put(key, dict(result=result, submits=submits + 1, missing=missing, answer=out))
    if not missing or submits >= 1:
        _forget_load(ctx, stage, part)
    return out


def register(reg):
    reg.tool("cards_input", "Plan-only: the input text for one cards stage and part.",
             schema(dict(stage=S("stage"), part=S("batch, lens, group, card or story id")), ["stage"]),
             llm=False)(cards_input)
    reg.tool("cards_submit", "Hand in this step's answer as result.",
             schema(dict(stage=S("stage; defaults to the stage from the loaded input"),
                         part=S("part from the loaded input (batch, lens, group, card or story id)"),
                         result=S("the whole JSON object your instructions ask for, written as one JSON string "
                                  "that starts with { (an object is also accepted)"),
                         from_reply=S("plan steps only; leave it out")),
                    ["result"]),
             roles=("card", "cards_stage", "finding_support"))(cards_submit)
