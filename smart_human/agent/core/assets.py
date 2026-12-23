"""The asset loader: rules, word lists, libraries, prompts and limits are files, not code (BUILD_PLAN §1).

    a = Assets()                              # smart_human/agent/assets + smart_human/agent/prompts
    rules = a.json("area_rules_v1.json")      # checked against its validator; placeholder recorded
    prompt = a.prompt("investigator")         # text; front matter "status: placeholder" recorded
    a.placeholders                            # every placeholder file used so far, for run.placeholders

A file is a placeholder when its JSON has "_placeholder": true (JSONL: a first line {"_placeholder": true}), its TOML has
_placeholder = true, or its Markdown front matter says status: placeholder. A placeholder loads and its part does the
safe thing (BUILD_PLAN §1, rule 3); the outbox refuses to send while any is in use.
Tests and local runs can point at another folder (Assets(overrides=...)) to try real files before they are checked in.
"""
import json
import os
import re
import tomllib

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(HERE, "assets")
PROMPTS = os.path.join(HERE, "prompts")
AREAS = "areas_v1.json"
GROUPS = ("bills", "credit", "cross", "income", "legal", "protection", "save", "spend", "work")


class AssetError(Exception):
    pass


def _front_matter(text):
    m = re.match(r"^---\n(.*?)\n---\n?", text, re.S)
    meta = {}
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
        text = text[m.end():]
    return meta, text


def _rewrite_prompt_tools(text, meta):
    raw = meta.get("prompt_tool_names") or ""
    if not raw:
        return text
    try:
        mapping = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return text
    for src, dst in mapping.items():
        text = re.sub(r"`" + re.escape(src) + r"`", f"`{dst}`", text)
    return text


class Assets:
    def __init__(self, overrides=None):
        self.dirs = [d for d in (overrides, ASSETS) if d]
        self.prompt_dirs = [d for d in ((os.path.join(overrides, "prompts") if overrides else None), PROMPTS) if d]
        self.placeholders = []
        self._cache = {}

    def _find(self, name, dirs):
        for d in dirs:
            p = os.path.join(d, name)
            if os.path.exists(p):
                return p
        return None

    def _mark(self, name, why):
        if name not in [p["file"] for p in self.placeholders]:
            self.placeholders.append(dict(file=name, why=why))

    def path(self, name):
        return self._find(name, self.dirs)

    def json(self, name):
        if name in self._cache:
            return self._cache[name]
        p = self._find(name, self.dirs)
        if not p:
            raise AssetError(f"asset {name} not found in {self.dirs}")
        if name.endswith(".jsonl"):
            rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
            if rows and rows[0].get("_placeholder"):
                self._mark(name, rows[0].get("_why", "placeholder"))
                rows = rows[1:]
            data = rows
        elif name.endswith(".toml"):
            with open(p, "rb") as fh:
                data = tomllib.load(fh)
            if data.get("_placeholder"):
                self._mark(name, data.get("_why", "placeholder"))
            if str(data.get("status") or "").startswith("proposed"):
                self._mark(name, data.get("status"))
        else:
            data = json.load(open(p, encoding="utf-8"))
            if isinstance(data, dict) and data.get("_placeholder"):
                self._mark(name, data.get("_why", "placeholder"))
            if isinstance(data, dict) and str(data.get("status") or "").startswith("proposed"):
                self._mark(name, data.get("status"))
        v = VALIDATORS.get(name)
        if v:
            problems = v(data, assets=self) if name in (AREAS, "area_rules_v1.json") else v(data)
            if problems:
                raise AssetError(f"{name}: " + "; ".join(problems[:10]))
        if name == "howto_v1.json" and isinstance(data, dict):
            if not any(e.get("status") == "approved" for e in data.get("entries") or []):
                self._mark(name, "how-to entries not yet approved")
        self._cache[name] = data
        return data

    def is_placeholder(self, name):
        self.json(name) if not name.endswith(".md") else None
        return name in [p["file"] for p in self.placeholders]

    def prompt(self, role):
        """(text, meta) of prompts/<role>.md; records a placeholder. Backticked prompt tool names are rewritten."""
        name = f"{role}.md"
        p = self._find(name, self.prompt_dirs)
        if not p:
            self._mark(f"prompts/{name}", "missing")
            return "", dict(status="placeholder")
        meta, text = _front_matter(open(p, encoding="utf-8").read())
        if meta.get("status", "").lower() in ("placeholder", "proposed"):
            # proposed = written but not yet checked by its owner: it runs, and it stays on run.placeholders (send blocked)
            self._mark(f"prompts/{name}", meta.get("why", meta.get("status")))
        text = _rewrite_prompt_tools(text.strip(), meta)
        return text, meta

    def prompt_is_placeholder(self, role):
        return self.prompt(role)[1].get("status", "").lower() == "placeholder"


# ---------------------------------------------------------------- validators (schema checks per file)
def _area_label(a):
    return a.get("label") or a.get("name")


def _v_areas(d, assets=None):
    out = []
    areas = d.get("areas") or []
    ids = [a.get("id") for a in areas]
    if not ids:
        out.append("no areas")
    if len(ids) != len(set(ids)):
        out.append("duplicate area ids")
    for a in areas:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", str(a.get("id"))):
            out.append(f"bad area id {a.get('id')!r}")
        if not _area_label(a):
            out.append(f"{a.get('id')}: missing label")
        if a.get("group") not in GROUPS:
            out.append(f"{a.get('id')}: unknown group {a.get('group')!r}")
        sw = a.get("search_words")
        if sw is not None and (not isinstance(sw, list) or any(not isinstance(w, str) for w in sw)):
            out.append(f"{a.get('id')}: search_words must be a list of strings")
    known = set(ids) | {"noise", "unmapped"}
    if assets is not None:
        try:
            rules = assets.json("area_rules_v1.json")
        except AssetError:
            rules = None
        if isinstance(rules, dict):
            named = set(rules.get("areas") or [])
            for key in ("lookup_1_type", "lookup_2b_sender"):
                block = rules.get(key) or {}
                if isinstance(block, dict):
                    for v in block.values():
                        named.update(v if isinstance(v, list) else [v])
            for key in ("lookup_4_words_classify", "word_guide"):
                block = rules.get(key) or {}
                if isinstance(block, dict):
                    named.update(block.keys())
            for row in (rules.get("lookup_2a_pair") or []) + (rules.get("lookup_3_payee") or []):
                named.update(row.get("areas") or [])
            named.update(rules.get("generic_bill_area") or [])
            named.update(rules.get("word_only_areas") or [])
            for row in rules.get("fact_rules") or []:
                named.update(row.get("areas") or [])
            try:
                srcs = assets.json("area_rules_sources_v1.json")
            except AssetError:
                srcs = None
            for row in (srcs or {}).get("rows") or []:
                named.update(row.get("areas") or [])
            special = rules.get("special")
            if isinstance(special, list):
                named.update(special)
            elif isinstance(special, dict):
                named.update(special.keys())
            for a in sorted(x for x in named if x and x not in known):
                out.append(f"rules name area {a!r} that is not in {AREAS}")
    return out


def _v_rules(d, assets=None):
    out = []
    for k in ("noise_types", "offer_types", "lookup_1_type", "lookup_2a_pair", "generic_bill_types", "generic_bill_area",
              "lookup_3_payee", "lookup_2b_sender", "lookup_4_words_classify", "word_only_areas", "fact_words",
              "money_words", "word_guide", "unmapped_reasons"):
        if k not in d:
            out.append(f"missing section {k}")
    seen = []
    for row in d.get("fact_rules") or []:
        no = row.get("no")
        seen.append(no)
        if row.get("outcome") not in ("areas", "none", "unknown_payee", "same_as_main", "words"):
            out.append(f"fact rule {no}: unknown outcome {row.get('outcome')!r}")
        if row.get("outcome") == "areas" and not row.get("areas"):
            out.append(f"fact rule {no}: outcome areas with no area")
        if not isinstance(row.get("match"), dict):
            out.append(f"fact rule {no}: match must be an object")
    if seen and seen != list(range(1, len(seen) + 1)):
        out.append("fact_rules must be numbered 1..n in order")
    for key in ("fact_words", "money_words"):
        raw = d.get(key)
        if isinstance(raw, str) and raw:
            try:
                re.compile(raw)
            except re.error as e:
                out.append(f"{key} is not a valid regex: {e}")
        elif raw not in (None, ""):
            out.append(f"{key} must be a regex string")
    return out


def _v_howto(d):
    out = []
    for e in d.get("entries", []):
        for k in ("id", "action", "areas", "steps", "source", "status"):
            if k not in e:
                out.append(f"{e.get('id')}: missing {k}")
        if e.get("status") not in ("draft", "approved", "retired"):
            out.append(f"{e.get('id')}: bad status {e.get('status')}")
        if not str(e.get("id", "")).startswith("howto:"):
            out.append(f"{e.get('id')}: id must start with howto:")
    return out


def _v_warnings(d):
    return [f"warning without section/text: {w}" for w in d.get("warnings", []) if not w.get("section") or not w.get("text")]


def _v_domains(d):
    out = []
    gov = d.get("government")
    if not isinstance(gov, dict) or not isinstance(gov.get("suffixes"), list) or not isinstance(gov.get("domains"), list):
        out.append("government must be {suffixes, domains}")
    if not isinstance(d.get("news"), list):
        out.append("news must be a list")
    return out


def _v_institutions(rows):
    out = []
    for r in rows:
        if r.get("key_kind") and r.get("key"):
            continue
        if r.get("key") and isinstance(r.get("domains"), list):
            continue
        out.append(f"institution row without key: {r}")
    return out


def _v_crosswalk(d):
    out = []
    for k in ("sender_type", "msg_type", "payee_type"):
        if not isinstance(d.get(k), list) or not d.get(k):
            out.append(f"missing list {k}")
    return out


VALIDATORS = {AREAS: _v_areas, "area_rules_v1.json": _v_rules, "howto_v1.json": _v_howto,
              "profile_warnings_v1.json": _v_warnings, "domains_v1.json": _v_domains,
              "institution_keys_v1.jsonl": _v_institutions, "label_crosswalk_v1.json": _v_crosswalk}
