"""The provider interface. Messages are provider-neutral:

  {"role": "user",  "text": "..."}
  {"role": "model", "text": "...", "calls": [{"id", "name", "args"}], "raw": <provider content, passed back verbatim>}
  {"role": "tool",  "results": [{"id", "name", "result": {...}}]}

generate(...) -> Response(text, calls, usage, cost, raw)
search(...)   -> SearchResult(text, chunks: [{uri, title}], supports: [{text, start, end, chunk_indices}], queries, usage, cost)
"""
from dataclasses import dataclass, field


@dataclass
class Response:
    text: str = ""
    calls: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)      # input, output, cached, thoughts tokens
    cost: float = 0.0
    raw: object = None
    model: str = ""


@dataclass
class SearchResult:
    text: str = ""
    chunks: list = field(default_factory=list)
    supports: list = field(default_factory=list)
    queries: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    cost: float = 0.0
    model: str = ""


class Provider:
    name = "provider"

    def generate(self, role, system, messages, tools=None, model=None, thinking=None, max_tokens=8192):
        raise NotImplementedError

    def search(self, system, question, model=None, thinking="low"):
        raise NotImplementedError

    def call_json(self, role, system, user, require=(), retries=1, cache=None, model=None, thinking=None, max_tokens=8192):
        """One JSON call with no tools. Returns the parsed object. Default: generate + parse."""
        raise NotImplementedError

    def create_cache(self, key, system, text, ttl=3600):
        return False

    def delete_caches(self):
        return None


def total_tokens(usage):
    """Billed tokens: input + output + thinking. Cached tokens are part of input, so they are not added again."""
    u = usage or {}
    return int(sum(u.get(k) or 0 for k in ("input", "output", "thoughts")))
