"""Gemini on Vertex AI (staging), built from the supplied standalone client (vertex_gemini.py and its brief, 20 Dec):
REST generateContent, standard library HTTP, retries on 429/5xx/network, cost from usageMetadata, at most 8 calls at once.

Added for the agent:
  - multi-turn conversations with function calling (tools: functionDeclarations; functionCall / functionResponse parts);
    the model's own content (with any thought signatures) is passed back verbatim on the next turn;
  - search(): the Google Search tool, returning the answer with its grounding (sources, segments, queries);
  - auth: VERTEX_ACCESS_TOKEN, else google-auth application default credentials (works on Cloud Run), else gcloud.
Rules from the brief: JSON mode cannot be combined with search (we never ask for JSON: structured answers go through
submit tools); thinking tokens are billed as output; never print or store the token.
"""
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request

from smart_human.agent.llm.base import Provider, Response, SearchResult

PRICE = {"gemini-3.1-flash-lite": (0.25, 1.5)}   # USD per million tokens (input, output); cached input ~10%
DEFAULT_PRICE = (0.25, 1.5)
CONCURRENCY = threading.BoundedSemaphore(8)


class GeminiError(Exception):
    pass


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, project="goodscore-stage", location="global", model="gemini-3.1-flash-lite", temperature=None):
        self.project = os.environ.get("SH_VERTEX_PROJECT", project)
        self.location = os.environ.get("SH_VERTEX_LOCATION", location)
        self.model = os.environ.get("SH_MODEL", model)
        self.temperature = temperature
        host = "aiplatform.googleapis.com" if self.location == "global" else f"{self.location}-aiplatform.googleapis.com"
        self.base = f"https://{host}/v1/projects/{self.project}/locations/{self.location}"
        self._tok, self._tok_at, self._lock = None, 0, threading.Lock()
        self.cost, self.calls = 0.0, 0

    # ---------------------------------------------------------------- auth
    def _auth(self):
        if os.environ.get("VERTEX_ACCESS_TOKEN"):
            return os.environ["VERTEX_ACCESS_TOKEN"]
        with self._lock:
            if self._tok and time.time() - self._tok_at < 1500:
                return self._tok
            tok = None
            try:
                import google.auth
                import google.auth.transport.requests
                creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
                creds.refresh(google.auth.transport.requests.Request())
                tok = creds.token
            except Exception:
                r = subprocess.run([os.environ.get("GCLOUD_BIN", "gcloud"), "auth", "application-default", "print-access-token"],
                                   capture_output=True, text=True)
                if r.returncode:
                    raise GeminiError("no access token: run `gcloud auth application-default login` once "
                                      "(gcloud needs Python 3.10+; set CLOUDSDK_PYTHON if needed). " + (r.stderr or "")[:200])
                tok = r.stdout.strip()
            self._tok, self._tok_at = tok, time.time()
            return tok

    def _post(self, path, body, timeout=240, retries=2):
        last = None
        for attempt in range(retries + 1):
            req = urllib.request.Request(f"{self.base}/{path}", data=json.dumps(body).encode(), headers={
                "content-type": "application/json", "Authorization": "Bearer " + self._auth()})
            try:
                with CONCURRENCY, urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                last = GeminiError(f"HTTP {e.code}: {e.read().decode(errors='ignore')[:400]}")
                if e.code not in (429, 500, 502, 503, 504):
                    raise last
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = GeminiError(f"network: {e}")
            if attempt < retries:
                time.sleep(2 ** attempt * 2)
        raise last

    # ---------------------------------------------------------------- helpers
    def _gen_config(self, thinking, max_tokens):
        gen = {"maxOutputTokens": max_tokens}
        if self.temperature is not None:
            gen["temperature"] = self.temperature
        if thinking:
            gen["thinkingConfig"] = {"thinkingLevel": thinking}
        return gen

    def _usage(self, js, model):
        u = js.get("usageMetadata") or {}
        pin, pout = PRICE.get(model, DEFAULT_PRICE)
        t_in, cached = u.get("promptTokenCount") or 0, u.get("cachedContentTokenCount") or 0
        t_out, t_th = u.get("candidatesTokenCount") or 0, u.get("thoughtsTokenCount") or 0
        cost = (t_in - cached) / 1e6 * pin + cached / 1e6 * pin * 0.1 + (t_out + t_th) / 1e6 * pout
        with self._lock:
            self.calls += 1
            self.cost += cost
        return dict(input=t_in, cached=cached, output=t_out, thoughts=t_th), cost

    @staticmethod
    def contents(messages):
        out = []
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "parts": [{"text": m["text"]}]})
            elif m["role"] == "model":
                raw = m.get("raw")
                raw_parts = (raw.get("parts") if isinstance(raw, dict) else None) or []
                if raw_parts:
                    out.append(raw)
                else:
                    parts = ([{"text": m["text"]}] if m.get("text") else []) + [
                        {"functionCall": {"name": c["name"], "args": c["args"]}} for c in m.get("calls", [])]
                    out.append({"role": "model", "parts": parts or [{"text": ""}]})
            elif m["role"] == "tool":
                parts = []
                for r in m["results"]:
                    fr = {"name": r["name"], "response": r["result"] if isinstance(r["result"], dict) else {"content": r["result"]}}
                    if r.get("id") and not str(r["id"]).startswith("c"):
                        fr["id"] = r["id"]
                    parts.append({"functionResponse": fr})
                out.append({"role": "user", "parts": parts or [{"text": ""}]})
        return out

    # ---------------------------------------------------------------- interface
    def generate(self, role, system, messages, tools=None, model=None, thinking=None, max_tokens=8192):
        model = model or self.model
        body = {"contents": self.contents(messages), "generationConfig": self._gen_config(thinking, max_tokens)}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            body["tools"] = [{"functionDeclarations": tools}]
        js = self._post(f"publishers/google/models/{model}:generateContent", body)
        cand = (js.get("candidates") or [{}])[0]
        content = cand.get("content") or {"role": "model", "parts": []}
        parts = content.get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        calls = [dict(id=p["functionCall"].get("id") or f"c{i}", name=p["functionCall"]["name"], args=p["functionCall"].get("args") or {})
                 for i, p in enumerate(parts) if p.get("functionCall")]
        usage, cost = self._usage(js, model)
        return Response(text=text, calls=calls, usage=usage, cost=cost, raw=dict(content, role="model"), model=model)

    def search(self, system, question, model=None, thinking="low"):
        model = model or self.model
        body = {"contents": [{"role": "user", "parts": [{"text": question}]}], "tools": [{"googleSearch": {}}],
                "generationConfig": self._gen_config(thinking, 4096)}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        js = self._post(f"publishers/google/models/{model}:generateContent", body)
        cand = (js.get("candidates") or [{}])[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        gm = cand.get("groundingMetadata") or {}
        chunks = [dict(uri=(c.get("web") or {}).get("uri"), title=(c.get("web") or {}).get("title"),
                       domain=(c.get("web") or {}).get("domain")) for c in gm.get("groundingChunks") or []]
        supports = [dict(text=(s.get("segment") or {}).get("text"), start=(s.get("segment") or {}).get("startIndex"),
                         end=(s.get("segment") or {}).get("endIndex"), chunk_indices=s.get("groundingChunkIndices") or [])
                    for s in gm.get("groundingSupports") or []]
        usage, cost = self._usage(js, model)
        return SearchResult(text=text, chunks=chunks, supports=supports, queries=gm.get("webSearchQueries") or [], usage=usage,
                            cost=cost + 0.0, model=model)

    def selftest(self):
        r = self.generate("selftest", "Reply with one word.", [{"role": "user", "text": "Say ok."}], thinking="low", max_tokens=64)
        return dict(project=self.project, location=self.location, model=self.model, reply=r.text, cost=round(r.cost, 6))
