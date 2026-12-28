"""A scripted provider for tests and local runs without Gemini.

Script (JSON file or dict):
  {"investigator": [ [turn, turn, ...],  [turn, ...] ],    one list of turns per session (conversation), in order
   "verify_support": [...],
   "search": [{"match": "PMJJBY", "text": "...", "chunks": [{"uri", "title"}], "supports": [{"text", "chunk_indices"}], "queries": []}]}
A turn is {"calls": [{"name": "...", "args": {...}}]} or {"text": "..."}. A role's value may also be a function
f(messages) -> turn, for tests.
Arguments may refer to earlier tool results in the same session: "{{t3_calc.calc_id}}" is the calc_id of the latest
t3_calc result; paths walk keys and [n] ("{{t1_search.items[0].id}}"). A whole-string reference keeps the value's type.
"""
import json
import re
import time

from smart_human.agent.llm.base import Provider, Response, SearchResult

REF = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)((?:\.[a-zA-Z0-9_]+|\[\d+\])*)\s*\}\}")


def _walk(x, path):
    for key, idx in re.findall(r"\.([a-zA-Z0-9_]+)|\[(\d+)\]", path):
        x = x[int(idx)] if idx else x[key]
    return x


class MockProvider(Provider):
    name = "mock"

    def __init__(self, script):
        self.script = script or {}
        self.pos = {}       # role -> (session index, turn index)
        self.calls = []     # every generate call, for tests
        self.caches = {}
        self.cache_log = []
        self.cost = 0.0
        self.cache_store_cost = 0.0
        self.cache_fail = bool((script or {}).get("cache_fail"))

    @classmethod
    def from_file(cls, path):
        return cls(json.load(open(path)))

    def _latest(self, messages):
        res = {}
        for m in messages:
            if m.get("role") == "tool":
                for r in m["results"]:
                    res[r["name"]] = r["result"]
        return res

    def _fill(self, x, latest):
        if isinstance(x, str):
            m = REF.fullmatch(x.strip())
            if m and m.group(1) in latest:
                return _walk(latest[m.group(1)], m.group(2))
            return REF.sub(lambda mm: str(_walk(latest[mm.group(1)], mm.group(2))) if mm.group(1) in latest else mm.group(0), x)
        if isinstance(x, list):
            return [self._fill(v, latest) for v in x]
        if isinstance(x, dict):
            return {k: self._fill(v, latest) for k, v in x.items()}
        return x

    def generate(self, role, system, messages, tools=None, model=None, thinking=None, max_tokens=8192, cache=None):
        if role in ("card", "cards_stage", "finding_support"):
            return self._cards_generate(role, system, messages, tools, cache)
        self.calls.append(dict(role=role, system=system, messages=list(messages), tools=[t["name"] for t in tools or []],
                               cache=cache if cache and cache in self.caches else None))
        spec = self.script.get(role)
        if callable(spec):
            turn = spec(messages)
        else:
            sessions = spec or []
            s, t = self.pos.get(role, (-1, 0))
            if len(messages) == 1:  # a new conversation starts the next session
                s, t = s + 1, 0
            turn = sessions[s][t] if 0 <= s < len(sessions) and t < len(sessions[s]) else {"text": "(mock: script ended)"}
            self.pos[role] = (s, t + 1)
        latest = self._latest(messages)
        calls = [dict(id=f"c{i}", name=c["name"], args=self._fill(c.get("args") or {}, latest)) for i, c in enumerate(turn.get("calls") or [])]
        return Response(text=turn.get("text", ""), calls=calls, usage=dict(input=100, output=20), cost=0.0, model="mock")

    def search(self, system, question, model=None, thinking="low"):
        for s in self.script.get("search", []):
            if s.get("match", "").lower() in question.lower():
                return SearchResult(text=s.get("text", ""), chunks=s.get("chunks", []), supports=s.get("supports", []),
                                    queries=s.get("queries", []), usage=dict(input=50, output=50), model="mock")
        return SearchResult(text="Not found. (mock: no scripted answer)", model="mock")

    def create_cache(self, key, system, text, ttl=3600):
        if self.cache_fail:
            self.cache_log.append(dict(step="cache_create", key=key, error="forced failure"))
            return False
        self.caches[key] = dict(name=f"mock-cache-{key}", system=system, text=text, ttl=ttl, tokens=max(1, len(text) // 4),
                                started=__import__("time").time())
        self.cache_log.append(dict(step="cache_create", key=key, tokens=self.caches[key]["tokens"]))
        return True

    def delete_caches(self):
        for key, c in list(self.caches.items()):
            hours = (time.time() - c["started"]) / 3600
            store = c["tokens"] / 1e6 * 1.0 * hours
            self.cache_store_cost += store
            self.cost += store
            self.cache_log.append(dict(step="cache_delete", key=key, storage_usd_assumed=round(store, 6)))
        self.caches = {}

    def call_json(self, role, system, user, require=(), retries=1, cache=None, model=None, thinking=None, max_tokens=8192):
        extra = ""
        last_err = None
        for attempt in range(retries + 1):
            spec = (self.script.get(role) or self.script.get(str(role).split(":")[0])
                    or self.script.get("json") or {})
            if callable(spec):
                parsed = spec(user + extra)
            elif isinstance(spec, dict):
                parsed = spec
            else:
                r = self.generate(role, system, [{"role": "user", "text": user + extra}], cache=cache)
                try:
                    parsed = json.loads(r.text) if r.text.strip().startswith("{") else None
                except json.JSONDecodeError:
                    parsed = None
            missing = [k for k in require if not isinstance(parsed, dict) or k not in parsed]
            if isinstance(parsed, dict) and not missing:
                self.calls.append(dict(role=role, system=system, user=user, cache=cache if cache in self.caches else None,
                                       json=True))
                return parsed
            last_err = "model did not return JSON" if not isinstance(parsed, dict) else f"answer missing keys {missing}"
            extra = f"\n\nYour last answer was not usable ({last_err}). Return the full JSON object."
        raise RuntimeError(f"{role}: {last_err}")

    def _cards_generate(self, role, system, messages, tools, cache):
        self.calls.append(dict(role=role, system=system, messages=list(messages), tools=[t["name"] for t in tools or []],
                               cache=cache if cache and cache in self.caches else None))
        last = messages[-1] if messages else {}
        if last.get("role") == "tool":
            for r in last.get("results") or []:
                got = r.get("result") or {}
                if r.get("name") == "cards_submit" and isinstance(got, dict) and got.get("ok") and not got.get("missing"):
                    return Response(text="Submitted.", calls=[], usage=dict(input=100, output=20), cost=0.0, model="mock")
                if r.get("name") == "cards_submit" and isinstance(got, dict) and got.get("missing"):
                    stage, part, user = self._cards_loaded(messages)
                    parsed = self._cards_answer(role, stage, user + "\n\nAnswer only these: " + ", ".join(got["missing"]))
                    return Response(text="", calls=[dict(id="c0", name="cards_submit",
                                                         args=dict(body=dict(stage=stage, part=part, result=parsed)))],
                                    usage=dict(input=100, output=20), cost=0.0, model="mock")
        stage, part, user = self._cards_loaded(messages)
        parsed = self._cards_answer(role, stage, user)
        if role == "card" and isinstance(parsed, dict) and parsed.get("action") in ("tools", "tool"):
            calls = []
            mapped = dict(facts="dossier_facts", timeline="dossier_timeline", ledger="dossier_ledger",
                          calc="dossier_calc", reference="dossier_reference", web="t4_lookup")
            for i, cl in enumerate((parsed.get("calls") or [])[:6]):
                name = mapped.get(cl.get("tool"), cl.get("tool"))
                calls.append(dict(id=f"c{i}", name=name, args=dict(body=cl.get("args") or {})))
            if calls:
                return Response(text="", calls=calls, usage=dict(input=100, output=20), cost=0.0, model="mock")
        return Response(text="", calls=[dict(id="c0", name="cards_submit",
                                             args=dict(body=dict(stage=stage or "understand", part=part or "",
                                                                 result=parsed if isinstance(parsed, dict) else {})))],
                        usage=dict(input=100, output=20), cost=0.0, model="mock")

    def _cards_loaded(self, messages):
        blob = "\n".join(str(m.get("text") or "") for m in messages if m.get("role") == "user")
        stage = part = ""
        user = blob
        for m in messages:
            if m.get("role") != "user":
                continue
            text = m.get("text") or ""
            if "step_params" in text:
                try:
                    raw = text.split('step_params">', 1)[1].split("</data>", 1)[0]
                    params = json.loads(raw)
                    stage = str(params.get("body.stage") or params.get("stage") or stage)
                    part = str(params.get("body.part") or params.get("part") or part)
                except Exception:
                    pass
            for m in re.finditer(r'<data source="tool_result"[^>]*>(.*?)</data>', text, re.S):
                try:
                    loaded = json.loads(m.group(1))
                except Exception:
                    continue
                if isinstance(loaded, dict) and loaded.get("stage") and loaded.get("text"):
                    stage = loaded.get("stage") or stage
                    part = loaded.get("part") if loaded.get("part") is not None else part
                    user = loaded.get("text") or user
        return stage, part, user

    def _cards_answer(self, role, stage, user):
        key = dict(understand="understand", sweep="sweep", explore="explore", specialist="hunch",
                   card="investigate_card", gap="gap", support="finding_support", group="group",
                   repeats="repeats", consolidate="consolidate", prioritize="prioritize").get(stage) or stage
        spec = (self.script.get(key) or self.script.get(role) or self.script.get("json") or {})
        if callable(spec):
            return spec(user)
        if isinstance(spec, dict) and spec:
            return spec
        if stage == "support":
            ids = re.findall(r'"id":\s*"([^"]+)"', user or "")
            return {"verdicts": [dict(id=i, verdict="partly", why="mock") for i in ids]}
        if stage in ("group", "repeats"):
            ids = re.findall(r'"id":\s*"([^"]+)"', user or "")
            return {"stories": [dict(label=i, ids=[i]) for i in ids]}
        if stage == "consolidate":
            return {"insights": []}
        if stage == "prioritize":
            ids = re.findall(r'"id":\s*"([^"]+)"', user or "")
            return {"order": [dict(id=i, route="send", value="medium", depth=1, why_here="mock") for i in ids]}
        if stage == "gap":
            leads = re.findall(r"^- (\S+) ", user or "", re.M)
            return {"candidates": [], "v1_covered": [], "v1_not_used": [dict(v1=i, why="mock") for i in leads]}
        if stage == "specialist":
            ids = re.findall(r"^- ([A-Za-z0-9_.:-]+):", user or "", re.M)
            return {"cards": [], "screen": [dict(hunch_id=i, verdict="not_applicable", evidence_ids=[]) for i in ids]}
        if stage == "sweep":
            ids = re.findall(r'"id":\s*"([^"]+)"', user or "")
            return {"items": [dict(catalogue_id=i, verdict="does_not_apply", evidence_ids=[], why="mock") for i in ids]}
        return spec if isinstance(spec, dict) else {}
