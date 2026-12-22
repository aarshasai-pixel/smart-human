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

    def generate(self, role, system, messages, tools=None, model=None, thinking=None, max_tokens=8192):
        self.calls.append(dict(role=role, system=system, messages=list(messages), tools=[t["name"] for t in tools or []]))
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
