"""T5 · How-to library (docs/agent-v1/T5_howto_library.md): find, get, propose. Pure code over assets/howto_v1.json.

Only approved entries are usable: drafts and retired entries are invisible to find (rule 1), except when the local-only
setting howto_include_drafts is on. Past recheck_by an entry comes back with stale: true (rule 3). propose stores a draft
in the shared review queue and never makes it findable. specifics(entry) gives Tier 0 every URL, phone and app path an
entry allows (H5).
"""
import re
from datetime import date

from smart_human.agent.core.errors import ToolError
from smart_human.agent.tools.base import L, S, schema

URL = re.compile(r"\b(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:in|com|org|gov\.in|nic\.in|co\.in|org\.in)(?:/[^\s,)]*)?", re.I)
PHONE = re.compile(r"(?<!\d)(?:\d[\d -]{5,}\d)(?!\d)|(?<=call )\d{3,5}\b|(?<=dial )\d{3,5}\b|(?<=helpline )\d{3,5}\b", re.I)
PATH = re.compile(r"[A-Z][\w' ]+(?:\s*(?:→|>)\s*[A-Z][\w' ]+)+")


class Library:
    def __init__(self, data, include_drafts=False, today=None, area_ids=None):
        self.entries = {e["id"]: e for e in data.get("entries", [])}
        self.include_drafts = include_drafts
        self.today = today or date.today().isoformat()
        self.area_ids = set(area_ids or [])

    def unknown_areas(self):
        return sorted({a for e in self.entries.values() for a in e.get("areas", []) if self.area_ids and a not in self.area_ids})

    def usable(self, e):
        return e.get("status") == "approved" or (self.include_drafts and e.get("status") == "draft")

    def get(self, hid):
        e = self.entries.get(hid)
        return self.view(e) if e else None

    def view(self, e):
        out = dict(e)
        out["stale"] = bool(e.get("recheck_by")) and str(e["recheck_by"]) < self.today
        return out

    def find(self, area=None, words=None, kind=None, limit=5):
        ws = [w for w in re.findall(r"\w+", str(words or "").lower()) if len(w) > 2]
        scored = []
        for e in self.entries.values():
            if not self.usable(e) or (kind and e.get("kind") != kind):
                continue
            area_hit = bool(area) and area in e.get("areas", [])
            if area and not area_hit and not ws:
                continue
            hay = " ".join([e.get("action", "")] + list(e.get("steps", []))).lower()
            overlap = sum(1 for w in ws if w in hay)
            if ws and not overlap and not area_hit:
                continue
            scored.append((-int(area_hit), -overlap, e["id"], e))
        scored.sort(key=lambda x: x[:3])
        return [self.view(e) for *_, e in scored[:limit]]


def specifics(entry):
    """URLs, phone numbers and app paths an entry allows a message to contain (T5 H5, for Tier 0)."""
    texts = list(entry.get("steps", [])) + [entry.get("fallback") or "", entry.get("expect") or ""]
    for k in ("source", "source_2"):
        if entry.get(k):
            texts += [entry[k].get("url") or "", entry[k].get("quote") or ""]
    blob = " ".join(texts)
    return dict(urls=sorted({u.lower().rstrip("./") for u in URL.findall(blob)}),
                phones=sorted({re.sub(r"\D", "", p) for p in PHONE.findall(blob) if len(re.sub(r"\D", "", p)) >= 4}),
                paths=sorted({p.strip() for p in PATH.findall(blob)}))


def library(ctx):
    lib = ctx.state.get("_howto")
    if lib is None:
        from smart_human.agent.core.assets import AREAS
        areas = [a["id"] for a in ctx.assets.json(AREAS).get("areas", [])]
        today = ctx.run.send_date or ctx.run.data_cutoff or None
        lib = Library(ctx.assets.json("howto_v1.json"), include_drafts=ctx.cfg.howto_include_drafts, today=today, area_ids=areas)
        ctx.state["_howto"] = lib
    return lib


def find(ctx, args):
    res = library(ctx).find(args.get("area"), args.get("words"), args.get("kind"))
    out = dict(entries=res, query_id=ctx.counter.next("q"))
    if not res:
        out["note"] = "no approved entry: keep the action general (e.g. 'open the app's AutoPay settings or ask its support'); you may propose a draft"
    return out


def get(ctx, args):
    lib = library(ctx)
    found, missing = [], []
    for i in args.get("ids") or []:
        e = lib.get(i)
        (found.append(e) if e else missing.append(i))
    return dict(entries=found, not_found=missing)


def propose(ctx, args):
    e = args.get("entry") or {}
    if isinstance(e, str):
        import json
        try:
            e = json.loads(e)
        except ValueError as err:
            raise ToolError("bad_input", f"entry is not valid JSON: {err}")
    need = [k for k in ("action", "areas", "steps", "source") if not e.get(k)]
    if need:
        raise ToolError("missing_input", f"a draft needs {', '.join(need)} (source: an official page with url, publisher, quote)")
    hid = e.get("id") or "howto:" + re.sub(r"[^a-z0-9]+", "_", e["action"].lower()).strip("_")[:50]
    row = dict(e, id=hid, status="draft", proposed_by=dict(run_id=ctx.run.run_id, step=ctx.trace.step), verified_on=None, verified_by=None)
    ctx.shared.append_jsonl("howto_proposals.jsonl", row)
    return dict(stored=True, id=hid, status="draft", note="stored in the review queue; drafts are never returned by find")


def register(reg):
    reg.tool("t5_find", "Find approved how-to steps for a user action, by area and/or words (e.g. area mandates_subscriptions, words "
             "'cancel autopay google pay'). Any finding whose action has steps, an app path or a URL must cite a howto: id from here.",
             schema(dict(area=S(), words=S(), kind=S("portal | app | process")), []), roles=("investigator",))(find)
    reg.tool("t5_get", "Read how-to entries by id (any status).", schema(dict(ids=L(S())), ["ids"]),
             roles=("investigator", "auditor", "writer"))(get)
    reg.tool("t5_propose", "Propose a draft how-to entry from an official source (action, areas, steps, fallback, expect, source {url, publisher, quote}, kind). "
             "It goes to people for review; it cannot be cited until approved.",
             schema(dict(entry=S("the draft entry as a JSON object")), ["entry"]), roles=("investigator",))(propose)
