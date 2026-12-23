"""The tool registry: one place that knows every tool operation, for the LLM and for code (00_SYSTEM §6).

A tool operation is a ToolSpec: a name, a description the model reads, a JSON schema for its input, a handler
handler(ctx, args) -> dict, and the roles allowed to call it. The registry
  - turns specs into Gemini function declarations for a role (declarations(role_tools)),
  - dispatches a call by name: checks the role, the required fields, runs the handler, turns any exception into
    {error, reason} (tools never end the run), and logs one trace event with the IDs the result holds.
Code steps call the same handlers through call(...), so the LLM and code share one path.
"""
import re
import time
from dataclasses import dataclass

from smart_human.agent.core.errors import ToolError, tool_error

ID_KEYS = ("id", "ids", "calc_id", "count_id", "ref_id", "finding_id", "candidate_id", "query_id", "sid", "fact_id")
SCHEMA_KEEP = ("type", "description", "properties", "required", "items", "enum", "format", "nullable", "oneOf")
_ENUM_JUNK = re.compile(r"[\u200b\u200c\u200d\ufeff]+")
_ENUM_BREAK = set(",}]\"';: \n\t")


def clean_enum(value, allowed):
    """Keep a known enum token when the model appends JSON or zero-width junk to it."""
    allowed = tuple(allowed)
    s = _ENUM_JUNK.sub("", str(value or "")).strip()
    if s in allowed:
        return s
    hits = [a for a in allowed if s.startswith(a) and (len(s) == len(a) or s[len(a)] in _ENUM_BREAK)]
    if hits:
        return max(hits, key=len)
    tok = s.split(",")[0].strip()
    return tok if tok in allowed else s


@dataclass
class ToolSpec:
    name: str
    description: str
    params: dict
    handler: object
    roles: tuple = ()          # roles that may call it; () = code only
    llm: bool = True           # exposed to the model at all


def collect_ids(x, out=None, depth=0):
    out = [] if out is None else out
    if depth > 6 or len(out) > 500:
        return out
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ID_KEYS:
                if isinstance(v, str):
                    out.append(v)
                elif isinstance(v, list):
                    out += [i for i in v if isinstance(i, str)][:200]
            elif isinstance(v, (dict, list)):
                collect_ids(v, out, depth + 1)
    elif isinstance(x, list):
        for v in x[:200]:
            collect_ids(v, out, depth + 1)
    return out


def gemini_schema(s):
    """JSON schema -> the OpenAPI subset Vertex function declarations accept (upper-case types, no additionalProperties)."""
    if not isinstance(s, dict):
        return s
    out = {}
    for k, v in s.items():
        if k not in SCHEMA_KEEP:
            continue
        if k == "type":
            if isinstance(v, list):  # ["string", "null"] -> STRING, nullable
                non_null = [t for t in v if t != "null"]
                out["type"] = (non_null[0] if non_null else "string").upper()
                if "null" in v:
                    out["nullable"] = True
            else:
                out["type"] = str(v).upper()
        elif k == "properties":
            out[k] = {pk: gemini_schema(pv) for pk, pv in v.items()}
        elif k == "items":
            out[k] = gemini_schema(v)
        else:
            out[k] = v
    if out.get("type") == "OBJECT" and not out.get("properties"):
        out["properties"] = {"_": {"type": "STRING", "description": "unused"}}  # Vertex rejects an object with no properties
    return out


class ToolRegistry:
    def __init__(self):
        self.specs = {}

    def add(self, spec):
        if spec.name in self.specs:
            raise ValueError(f"tool {spec.name} registered twice")
        self.specs[spec.name] = spec

    def tool(self, name, description, params, roles=(), llm=True):
        """Decorator form: @reg.tool("t1_get", "...", {...}, roles=("investigator",))."""
        def wrap(fn):
            self.add(ToolSpec(name, description, params, fn, tuple(roles), llm))
            return fn
        return wrap

    def names(self):
        return sorted(self.specs)

    def declarations(self, tool_names):
        decl = []
        for n in tool_names:
            s = self.specs.get(n)
            if not s:
                raise KeyError(f"role names unknown tool {n}")
            if s.llm:
                decl.append(dict(name=s.name, description=s.description, parameters=gemini_schema(s.params)))
        return decl

    def call(self, ctx, name, args=None, role=None, allowed=None):
        """Run one tool call. role=None is code; allowed = the tool names the role may use (from roles.toml)."""
        args = dict(args or {})
        spec = self.specs.get(name)
        t0 = time.time()
        if not spec:
            res = tool_error("unknown_tool", f"no tool named {name}; tools: {', '.join(self.names())}")
        elif role and allowed is not None and name not in allowed:
            res = tool_error("not_allowed", f"role {role} may not call {name}")
        else:
            missing = [k for k in spec.params.get("required", []) if args.get(k) in (None, "", [])]
            if missing:
                res = tool_error("missing_input", f"{name} needs: {', '.join(missing)}")
            else:
                try:
                    res = spec.handler(ctx, args)
                except ToolError as e:
                    res = e.payload
                except Exception as e:  # a bug in a tool must not end the run (00_SYSTEM §6)
                    res = tool_error("tool_failed", f"{type(e).__name__}: {e}")
        if ctx is not None and getattr(ctx, "trace", None) is not None:
            ctx.trace.event(tool=name, inp=dict(args, _role=role), output_ids=collect_ids(res),
                            duration=time.time() - t0, error=res.get("error", "") if isinstance(res, dict) else "",
                            args=dict(args), role=role)
        return res


def schema(properties, required=()):
    return dict(type="object", properties=properties, required=list(required))


# shared parameter schemas
S = lambda d="": dict(type="string", description=d)
N = lambda d="": dict(type="number", description=d)
I = lambda d="": dict(type="integer", description=d)
B = lambda d="": dict(type="boolean", description=d)
L = lambda item, d="": dict(type="array", items=item, description=d)
O = lambda props, d="", req=(): dict(type="object", properties=props, description=d, required=list(req))
