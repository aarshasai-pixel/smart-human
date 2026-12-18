"""LLM client: Gemini on Vertex AI (standard library + google-auth for the access token).

- Every call is logged in full to <run>/logs/llm/<NODE>_<tag>_<n>.json: model, system, messages, response, tokens,
  cost, latency, and what the caller did with it.
- Budget guard: stops the node when its cost passes max_usd.
- Mock mode (configure(mock=<file.json>)) returns canned answers, for testing without the API.
Settings come from configure(), which the runner calls in each node's process (see pipeline/runner.py).
"""
import http.client, json, os, re, ssl, time, urllib.request, urllib.error

# USD per million tokens (input, output). Unknown models are costed as Sonnet and flagged as an estimate.
PRICES = {"claude-opus-4-1": (15, 75), "claude-opus-4": (15, 75), "claude-opus-4-5": (5, 25), "claude-opus-5": (5, 25),
          "claude-sonnet-4": (3, 15), "claude-sonnet-5": (3, 15), "claude-haiku-4-5": (1, 5), "claude-haiku-5": (1, 5),
          "claude-3-5-haiku": (0.8, 4), "gemini-3.1-flash-lite": (0.25, 1.50)}
WEB_SEARCH_USD = 0.01
STATE = {"cost": 0.0, "calls": 0, "n": {}}
CONFIG = {"model": "gemini-3.1-flash-lite", "max_usd": 6.0, "vertex_project": "goodscore-stage", "vertex_location": "global",
          "mock": ""}


def configure(model=None, max_usd=None, vertex_project=None, vertex_location=None, mock=None):
    for k, v in (("model", model), ("max_usd", max_usd), ("vertex_project", vertex_project),
                 ("vertex_location", vertex_location), ("mock", mock)):
        if v is not None:
            CONFIG[k] = v


class BudgetExceeded(Exception):
    pass


class AccountStop(BudgetExceeded):
    """The API account itself refuses (credit balance too low, key revoked, spend limit): stop the whole run cleanly, like the budget cap."""


def price(model):
    for p, v in sorted(PRICES.items(), key=lambda x: -len(x[0])):
        if model.startswith(p):
            return v, False
    return PRICES["claude-sonnet-4"], True


def call(tag, system, user, model=None, max_tokens=4000, tools=None, temperature=None, expect_json=True):
    """One LLM call. Returns (parsed_json_or_text, meta). Logs everything under the current node."""
    from smart_human.llm import runlog
    log = runlog.current()
    node = log.cur if log else None
    nname = node.rec["node"] if node else "NA"
    model = CONFIG["model"]
    if not str(model).startswith("gemini"):
        model = "gemini-3.1-flash-lite"
    cap = float(CONFIG["max_usd"])
    if STATE["cost"] >= cap:
        raise BudgetExceeded(f"run cost ${STATE['cost']:.2f} reached the cap ${cap}")
    # long system prompts are sent with prompt caching: the same instructions repeated over many calls are billed at ~10%
    sys_block = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}] if isinstance(system, str) and len(system) > 4500 else system
    body = dict(model=model, max_tokens=max_tokens, system=sys_block, messages=[{"role": "user", "content": user}])
    if temperature is not None:  # newer models (5.x) reject `temperature`; send it only when a caller asks for it
        body["temperature"] = temperature
    if tools:
        body["tools"] = tools
    STATE["n"][(nname, tag)] = STATE["n"].get((nname, tag), 0) + 1
    fname = f"{nname}_{re.sub(r'[^A-Za-z0-9_-]', '_', tag)}_{STATE['n'][(nname, tag)]:02d}.json"
    t0 = time.time()
    mock = CONFIG["mock"]
    if mock:
        canned = json.load(open(mock))
        text = canned.get(tag.split(":")[0], canned.get("default", "{}"))
        if not isinstance(text, str):
            text = json.dumps(text)
        status, resp = 200, {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 0, "output_tokens": 0}, "model": model}
    else:
        sys_text = system if isinstance(system, str) else json.dumps(system)
        for attempt in range(6):
            status, resp = _vertex(model, sys_text, user, max_tokens)
            if status == 200:
                break
            if status in (429, 500, 502, 503, 529):
                time.sleep(min(60, 5 * 2 ** attempt))
                continue
            break
    secs = time.time() - t0
    rec = dict(node=nname, tag=tag, model=model, request=dict(system=system, user=user, tools=tools, max_tokens=max_tokens),
               http=status, seconds=round(secs, 1))
    if status != 200:
        rec["error"] = resp
        if log:
            json.dump(rec, open(os.path.join(log.dir, "llm", fname), "w"), ensure_ascii=False, indent=1, default=str)
        if node:
            node.problem(f"LLM call {tag} failed: HTTP {status} {str(resp)[:200]}")
        msg = str(resp)
        if status in (401, 403) or re.search(r"(?i)credit balance is too low|billing|spend limit|authentication_error|invalid x-api-key|permission_error", msg):
            clean = re.sub(r"[{}'\[\]]", "", msg)[:200]
            raise AccountStop(f"the LLM account refused the call (HTTP {status}): {clean}. "
                              "Paid work so far is kept (reference cache, audit checkpoints); rerun the same command after fixing the account.")
        raise RuntimeError(f"LLM HTTP {status}: {msg[:300]}")
    u = resp.get("usage", {})
    # cache writes cost 1.25x the input price, cache reads 0.1x
    tin = u.get("input_tokens", 0) + 1.25 * u.get("cache_creation_input_tokens", 0) + 0.1 * u.get("cache_read_input_tokens", 0)
    tout = u.get("output_tokens", 0)
    searches = (u.get("server_tool_use") or {}).get("web_search_requests", 0)
    (pin, pout), est = price(resp.get("model", model))
    cost = tin / 1e6 * pin + tout / 1e6 * pout + searches * WEB_SEARCH_USD
    STATE["cost"] += cost
    STATE["calls"] += 1
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    sources = []
    for b in resp.get("content", []):
        if b.get("type") == "web_search_tool_result" and isinstance(b.get("content"), list):
            sources += [dict(url=c.get("url"), title=c.get("title"), page_age=c.get("page_age")) for c in b["content"] if isinstance(c, dict)]
    out = text
    if expect_json:
        out = parse_json(text)
        if out is None and not mock and status == 200 and STATE["cost"] < cap:
            # one corrective retry. Cut off at max_tokens: ask again with twice the room; otherwise ask for the JSON only.
            retry_user = user if resp.get("stop_reason") == "max_tokens" else (
                user + "\n\nThat was not valid JSON. Reply again with the complete JSON object only, no prose, no code fence.")
            st2, r2 = _vertex(model, sys_text if not mock else "", retry_user, min(32000, max_tokens * 2))
            if st2 == 200:
                u2 = r2.get("usage", {})
                (pin2, pout2), _ = price(r2.get("model", model))
                extra = (u2.get("input_tokens", 0) / 1e6 * pin2) + (u2.get("output_tokens", 0) / 1e6 * pout2)
                STATE["cost"] += extra
                cost += extra
                tin += u2.get("input_tokens", 0)
                tout += u2.get("output_tokens", 0)
                text2 = "".join(b.get("text", "") for b in r2.get("content", []) if b.get("type") == "text")
                out = parse_json(text2)
                text = text + "\n--- retry ---\n" + text2
    rec.update(response_text=text, web_sources=sources, tokens_in=tin, tokens_out=tout, web_searches=searches,
               cost_usd=round(cost, 5), cost_is_estimate=est, parsed_ok=(out is not None) if expect_json else True,
               run_cost_so_far=round(STATE["cost"], 4))
    if log:
        json.dump(rec, open(os.path.join(log.dir, "llm", fname), "w"), ensure_ascii=False, indent=1, default=str)
    if node:
        node.llm_used(tin, tout, cost)
        if expect_json and out is None:
            node.problem(f"LLM call {tag}: answer was not valid JSON (see llm/{fname})")
    return out, dict(file=fname, cost=cost, sources=sources, text=text)


def _vertex(model, system, user, max_tokens):
    """One generateContent call on Vertex AI (project and location from configure())."""
    project, location = CONFIG["vertex_project"], CONFIG["vertex_location"]
    host = "aiplatform.googleapis.com" if location == "global" else f"{location}-aiplatform.googleapis.com"
    url = f"https://{host}/v1/projects/{project}/locations/{location}/publishers/google/models/{model}:generateContent"
    try:
        token = _token()
    except Exception as e:  # noqa: BLE001
        return 401, {"error": f"no Google access token: {type(e).__name__}: {e}"[:300]}
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.3, "responseMimeType": "application/json"}}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "content-type": "application/json", "Authorization": "Bearer " + token})
    last_err = None
    js = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                js = json.load(r)
            break
        except urllib.error.HTTPError as e:
            return e.code, {"error": e.read().decode(errors="ignore")[:500]}
        except (TimeoutError, ConnectionError, ssl.SSLError, urllib.error.URLError, http.client.IncompleteRead) as e:
            # Vertex sometimes closes a long call with no HTTP status. Retry here so one drop does not kill the run.
            last_err = e
            time.sleep(min(30, 2 * 2 ** attempt))
    if js is None:
        return 503, {"error": f"{type(last_err).__name__}: {last_err}"[:300]}
    parts = (((js.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    u = js.get("usageMetadata") or {}
    finish = (js.get("candidates") or [{}])[0].get("finishReason")
    return 200, {"content": [{"type": "text", "text": text}], "stop_reason": finish, "model": model,
                 "usage": {"input_tokens": u.get("promptTokenCount", 0), "output_tokens": u.get("candidatesTokenCount", 0)}}


_CREDS = []


def _token():
    """An access token from the service's Google credentials (the Cloud Run service account; locally, gcloud ADC)."""
    import google.auth
    import google.auth.transport.requests
    if not _CREDS:
        _CREDS.append(google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])[0])
    c = _CREDS[0]
    if not c.valid:
        c.refresh(google.auth.transport.requests.Request())
    return c.token


def parse_json(text):
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.+?)```", t, re.S)
    if m:
        t = m.group(1)
    for opener, closer in (("{", "}"), ("[", "]")):
        i, j = t.find(opener), t.rfind(closer)
        if i >= 0 and j > i:
            try:
                return json.loads(t[i:j + 1])
            except Exception:
                continue
    return None
