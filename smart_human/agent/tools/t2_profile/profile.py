"""The profile reader behind T2: fact IDs, outline, sections with paging, facts with as-of and evidence, changes.

Fact IDs (T2 §6): fact:<section>.<path>; keys walked with ".", list positions with [n]; a key holding ".", "[" or "]"
is written in quotes: fact:cashflow.months."2026.09". Deterministic for the same file (P12).
Sections are returned as they are, not reshaped (T2 D3).
"""
import hashlib
import json
import re

SIZE_LIMIT = 12000


def quote(k):
    k = str(k)
    return f'"{k}"' if re.search(r'[.\[\]"]', k) or not k else k


def join(path, key):
    return f"{path}[{key}]" if isinstance(key, int) else (f"{path}.{quote(key)}" if path else quote(key))


TOKEN = re.compile(r'\.?"((?:[^"\\]|\\.)*)"|\.?([^.\[\]"]+)|\[(\d+)\]')


def parse(path):
    """'loans.loans[0].emi' -> ['loans', 'loans', 0, 'emi']; raises ValueError on a bad path."""
    out, pos = [], 0
    path = path.strip()
    while pos < len(path):
        m = TOKEN.match(path, pos)
        if not m or m.end() == pos:
            raise ValueError(f"bad path at {path[pos:]!r}")
        out.append(m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else int(m.group(3))))
        pos = m.end()
    return out


def size(x):
    return len(json.dumps(x, ensure_ascii=False, default=str))


class ProfileReader:
    def __init__(self, profile, meta, keys_cfg, warnings_cfg, masker):
        self.p = profile or {}
        self.meta = meta or {}
        self.keys = (keys_cfg or {}).get("keys", {})
        self.sections_expected = (keys_cfg or {}).get("sections", [])
        self.meta_keys = set((keys_cfg or {}).get("meta_keys", ["contract", "user", "built_at", "window"]))
        self.warn = {}
        for w in (warnings_cfg or {}).get("warnings", []):
            self.warn.setdefault(w["section"], []).append(w["text"])
        self.mask = masker

    # ---------------------------------------------------------------- basics
    def section_names(self):
        present = [k for k in self.p if k not in self.meta_keys]
        return present + [s for s in self.sections_expected if s not in self.p]

    def status(self, section):
        if section not in self.p:
            return "not_built", ["section not in the profile file"]
        v = self.p[section]
        if isinstance(v, dict) and v.get("status") in ("complete", "partial", "no_data", "not_built"):
            return v["status"], list(v.get("why") or [])
        if v in (None, {}, [], ""):
            return "no_data", ["section is empty"]
        return "not_reported", ["profile v1.1 does not record a status per section"]

    def warnings(self, section):
        return list(self.warn.get(section, []))

    def resolve(self, path_tokens):
        node = self.p
        for t in path_tokens:
            if isinstance(t, int):
                if not isinstance(node, list) or t >= len(node):
                    raise KeyError(t)
                node = node[t]
            else:
                if not isinstance(node, dict) or t not in node:
                    raise KeyError(t)
                node = node[t]
        return node

    def _ancestors(self, tokens):
        node, out = self.p, [self.p]
        for t in tokens:
            node = node[t]
            out.append(node)
        return out

    def as_of(self, tokens):
        for n in reversed(self._ancestors(tokens)):
            if isinstance(n, dict) and n.get("as_of"):
                return str(n["as_of"])[:10]
        return self.meta.get("built_at") or self.p.get("built_at")

    def evidence(self, tokens):
        ev = []
        for n in reversed(self._ancestors(tokens)):
            if isinstance(n, dict):
                for k in ("evidence", "evidence_ids", "source_ids"):
                    if isinstance(n.get(k), list):
                        ev += [e for e in n[k] if isinstance(e, str)]
                if ev:
                    break
        return ev

    # ---------------------------------------------------------------- operations
    def outline(self):
        secs = []
        for s in self.section_names():
            st, why = self.status(s)
            v = self.p.get(s)
            lists = {}
            if isinstance(v, dict):
                lists = {k: len(x) for k, x in v.items() if isinstance(x, list)}
            elif isinstance(v, list):
                lists = {"(items)": len(v)}
            secs.append(dict(section=s, status=st, why=why, size=dict(chars=size(v) if s in self.p else 0, lists=lists),
                             warnings=self.warnings(s)))
        m = self.meta
        return dict(profile=dict(file=m.get("file"), contract=m.get("contract"), built_at=m.get("built_at"), window=m.get("window")),
                    sections=secs)

    def section(self, section, path="", offset=0, limit=20):
        st, why = self.status(section)
        base = dict(section=section, path=path or "", section_status=st, why=why, warnings=self.warnings(section))
        if section not in self.p:
            return dict(base, content=None)
        tokens = [section] + (parse(path) if path else [])
        node = self.resolve(tokens)
        fid = "fact:" + self._path_str(tokens)
        base["as_of"] = self.as_of(tokens)
        if isinstance(node, list):
            limit = max(1, min(int(limit or 20), 100))
            page = node[offset:offset + limit]
            items = [dict(id=f"{fid}[{offset + i}]", value=self.mask.obj(v)) for i, v in enumerate(page)]
            if size(items) > SIZE_LIMIT and len(page) > 1:
                return dict(base, too_large=True, total=len(node),
                            note=f"this page is over {SIZE_LIMIT} characters: ask for a smaller limit or a path inside one item",
                            item_sizes=[dict(id=f"{fid}[{offset + i}]", chars=size(v)) for i, v in enumerate(page)])
            nxt = offset + len(page)
            return dict(base, id=fid, total=len(node), offset=offset, next_offset=nxt if nxt < len(node) else None, items=items)
        if size(node) > SIZE_LIMIT:
            subs = []
            if isinstance(node, dict):
                for k, v in node.items():
                    subs.append(dict(path=self._path_str(tokens[1:] + [k]), chars=size(v),
                                     list_length=len(v) if isinstance(v, list) else None))
            return dict(base, id=fid, too_large=True, chars=size(node),
                        note=f"over {SIZE_LIMIT} characters: ask again with a path or a page", sub_paths=subs)
        return dict(base, id=fid, content=self.mask.obj(node))

    def _path_str(self, tokens):
        p = ""
        for t in tokens:
            p = join(p, t)
        return p

    def fact(self, fact_id):
        if not str(fact_id).startswith("fact:"):
            raise KeyError(fact_id)
        tokens = parse(fact_id[len("fact:"):])
        node = self.resolve(tokens)
        sec = tokens[0]
        st, _ = self.status(sec)
        return dict(id=fact_id, value=self.mask.obj(node), section=sec, as_of=self.as_of(tokens), evidence=self.evidence(tokens),
                    section_status=st, warnings=self.warnings(sec))

    # ---------------------------------------------------------------- changes (T2 §7.4)
    def _flatten(self, node, path, out, keyed_path):
        if isinstance(node, dict):
            if not node:
                out[path] = node
            for k, v in node.items():
                self._flatten(v, join(path, k), out, join(keyed_path, k))
        elif isinstance(node, list):
            key_fields = self.keys.get(re.sub(r"\[\d+\]", "", keyed_path))
            for i, v in enumerate(node):
                if key_fields and isinstance(v, dict):
                    k = "|".join(str(v.get(f)) for f in key_fields)
                else:
                    k = hashlib.sha1(json.dumps(v, sort_keys=True, default=str).encode()).hexdigest()[:10]
                out[f"{path}{{{k}}}"] = (i, v, path)
            if not node:
                out[path] = node
        else:
            out[path] = node

    def changes(self, old_profile, old_label, new_label, old_masked=False):
        """old_masked: the stored snapshot was masked (P13), so the current profile is masked the same way before the diff."""
        old_r = ProfileReader(old_profile, {}, dict(keys=self.keys), {}, self.mask)
        cur = self.mask.obj(self.p) if old_masked else self.p
        a, b = {}, {}
        for s in set(old_r.p) - self.meta_keys:
            old_r._flatten(old_r.p[s], s, a, s)
        for s in set(cur) - self.meta_keys:
            self._flatten(cur[s], s, b, s)
        changed, added, removed = [], [], []

        def walk(ka, kb):
            for k in sorted(set(ka) | set(kb)):
                if k in ka and k in kb:
                    va, vb = ka[k], kb[k]
                    if isinstance(va, tuple) and isinstance(vb, tuple):  # matched list item: compare inside
                        sa, sb = {}, {}
                        old_r._flatten(va[1], f"{va[2]}[{va[0]}]", sa, va[2])
                        self._flatten(vb[1], f"{vb[2]}[{vb[0]}]", sb, vb[2])
                        # compare the two items field by field, under the new item's position
                        strip = lambda kk: re.sub(r"^[^\]]*\]", "", kk)
                        plain = lambda vv: vv[1] if isinstance(vv, tuple) else vv
                        da = {strip(kk): plain(vv) for kk, vv in sa.items()}
                        db = {strip(kk): (kk, plain(vv)) for kk, vv in sb.items()}
                        for sub in sorted(set(da) | set(db)):
                            if sub in da and sub in db and da[sub] != db[sub][1]:
                                changed.append(dict(id="fact:" + db[sub][0], old=da[sub], new=db[sub][1]))
                            elif sub in db and sub not in da:
                                changed.append(dict(id="fact:" + db[sub][0], old=None, new=db[sub][1]))
                            elif sub in da and sub not in db:
                                changed.append(dict(id="fact:" + f"{vb[2]}[{vb[0]}]" + sub, old=da[sub], new=None))
                    elif va != vb:
                        changed.append(dict(id="fact:" + k, old=va, new=vb))
                elif k in kb:
                    v = kb[k]
                    added.append(dict(id="fact:" + (f"{v[2]}[{v[0]}]" if isinstance(v, tuple) else k),
                                      value=v[1] if isinstance(v, tuple) else v))
                else:
                    v = ka[k]
                    removed.append(dict(id="fact:" + (f"{v[2]}[{v[0]}]" if isinstance(v, tuple) else k), side="previous profile",
                                        value=v[1] if isinstance(v, tuple) else v))
        walk(a, b)
        return dict(first_run=False, **{"from": old_label, "to": new_label}, changed=self.mask.obj(changed),
                    added=self.mask.obj(added), removed=self.mask.obj(removed))
