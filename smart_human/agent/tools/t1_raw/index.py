"""T1's per-run index of raw items (T1 §8): SQLite, one file per run. Built by run prep from the data adapter, after
masking, holding only items dated on or before the cut-off (T1 rule 1). Pure code; read-only once built, except the
area and person write-backs from area discovery and "who is this about".

Matching is literal (T1 D1): the query and the text are lower-cased and every run of whitespace becomes one space before
matching (T1 rule 7, D4). The interface does not depend on SQLite.
"""
import json
import os
import re
import sqlite3
import threading

LABEL_FIELDS = ("sender_type", "msg_type", "entity", "counterparty", "person")
FACET_BY = ("source", "sender", "sender_type", "msg_type", "entity", "counterparty", "area", "person", "month")
DISTINCT_BY = ("month", "day", "sender", "counterparty", "amount")


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


class FilterError(Exception):
    def __init__(self, error, reason):
        super().__init__(reason)
        self.error, self.reason = error, reason


class RawIndex:
    def __init__(self, path):
        self.path = path
        self._local = threading.local()
        self.cutoff = self._meta("cutoff") if self._has_meta() else ""

    @property
    def db(self):
        """One connection per thread: the HTTP service answers tool calls on several threads at once, and one SQLite
        connection must not be used by two threads at a time. Writes (build, set_areas, set_person) commit, so every
        thread's connection sees them."""
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.create_function("REGEXP", 2, _regexp, deterministic=True)
            self._local.c = c
        return c

    # ---------------------------------------------------------------- build
    def _has_meta(self):
        return bool(self.db.execute("select name from sqlite_master where name='meta'").fetchone())

    def _meta(self, k):
        r = self.db.execute("select v from meta where k=?", (k,)).fetchone()
        return r[0] if r else ""

    def build(self, items, masker, cutoff):
        """items from DataSource.items(); masked here; items after the cut-off are never stored."""
        d = self.db
        d.executescript("""
        drop table if exists items; drop table if exists item_area; drop table if exists item_amount; drop table if exists meta;
        create table meta(k text primary key, v text);
        create table items(id text primary key, source text, event_date text, seen_date text, sender text, sender_type text,
            msg_type text, msg_class text, entity text, counterparty text, payee_type text, person text, direction text,
            subject text, text text, norm text, amounts text, first_amount real, doc text, locked int, text_quality text,
            money int, extra text);
        create table item_area(id text, area text);
        create table item_amount(id text, value real, role text);
        create index ix_date on items(event_date, id);
        create index ix_st on items(sender_type); create index ix_mt on items(msg_type); create index ix_cp on items(counterparty);
        create index ix_ent on items(entity); create index ix_area on item_area(area, id); create index ix_amt on item_amount(id);
        """)
        kept = dropped = 0
        for it in items:
            ed = it.get("event_date") or ""
            if cutoff and ed and ed > cutoff:
                dropped += 1
                continue
            text = masker.text(it.get("text") or "")
            subj = masker.text(it.get("subject")) if it.get("subject") else None
            amts = [a for a in it.get("amounts") or [] if a.get("value") is not None]
            extra = {k: it[k] for k in ("record", "email_item", "raw_key", "language", "labels_raw", "doc") if k in it}
            d.execute("insert into items values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                it["id"], it["source"], ed, it.get("seen_date") or ed, it.get("sender"), it.get("sender_type") or "unknown",
                it.get("msg_type"), it.get("msg_class"), it.get("entity"), masker.text(it.get("counterparty")) if it.get("counterparty") else None,
                it.get("payee_type"), it.get("person") or "unknown", it.get("direction"), subj, text, norm((subj or "") + " " + text),
                json.dumps(amts), amts[0]["value"] if amts else None, json.dumps(it.get("doc")) if it.get("doc") else None,
                1 if it.get("locked") else 0, it.get("text_quality"), 1 if it.get("money_like") else 0, json.dumps(masker.obj(extra), default=str)))
            for a in amts:
                d.execute("insert into item_amount values (?,?,?)", (it["id"], a["value"], a.get("role")))
            kept += 1
        d.execute("insert into meta values ('cutoff', ?)", (cutoff or "",))
        d.commit()
        self.cutoff = cutoff or ""
        return dict(kept=kept, after_cutoff=dropped)

    def set_areas(self, mapping):
        """{item_id: [area, ...]} from area discovery (W2-02 §11)."""
        self.db.execute("delete from item_area")
        self.db.executemany("insert into item_area values (?,?)", [(i, a) for i, areas in mapping.items() for a in areas])
        self.db.commit()

    def set_person(self, mapping):
        self.db.executemany("update items set person=? where id=?", [(p, i) for i, p in mapping.items()])
        self.db.commit()

    # ---------------------------------------------------------------- filters
    def where(self, f):
        """Shared filters (T1 §6.1) -> (sql, params)."""
        w, p = [], []
        if self.cutoff:
            w.append("(i.event_date <= ? or i.event_date = '')")
            p.append(self.cutoff)
        if f.get("sources"):
            src = f["sources"] if isinstance(f["sources"], list) else [f["sources"]]
            w.append(f"i.source in ({','.join('?' * len(src))})")
            p += src
        if f.get("sender"):
            w.append("(i.sender = ? or i.sender like ? escape '\\')")
            p += [f["sender"], _like_prefix(f["sender"])]
        for k in LABEL_FIELDS:
            v = f.get(k)
            if v in (None, "", []):
                continue
            vals = v if isinstance(v, list) else [v]
            w.append(f"i.{k} in ({','.join('?' * len(vals))})")
            p += vals
        if f.get("area"):
            vals = f["area"] if isinstance(f["area"], list) else [f["area"]]
            parts = []
            if "unknown" in vals:
                parts.append("i.id not in (select id from item_area)")
            known = [v for v in vals if v != "unknown"]
            if known:
                parts.append(f"i.id in (select id from item_area where area in ({','.join('?' * len(known))}))")
                p += known
            w.append("(" + " or ".join(parts) + ")")
        if f.get("date_from"):
            w.append("i.event_date >= ?")
            p.append(f["date_from"])
        if f.get("date_to"):
            w.append("i.event_date <= ? and i.event_date != ''")
            p.append(f["date_to"])
        if f.get("text_any"):
            words = [norm(x) for x in _list(f["text_any"]) if norm(x)]
            if words:
                w.append("(" + " or ".join("instr(i.norm, ?) > 0" for _ in words) + ")")
                p += words
        if f.get("text_all"):
            for x in _list(f["text_all"]):
                if norm(x):
                    w.append("instr(i.norm, ?) > 0")
                    p.append(norm(x))
        if f.get("regex"):
            try:
                re.compile(f["regex"])
            except re.error as e:
                raise FilterError("bad_regex", f"{e}")
            w.append("REGEXP(?, coalesce(i.subject, '') || ' ' || i.text)")
            p.append(f["regex"])
        if f.get("amount_min") is not None or f.get("amount_max") is not None:
            lo = f.get("amount_min") if f.get("amount_min") is not None else -1e18
            hi = f.get("amount_max") if f.get("amount_max") is not None else 1e18
            w.append("exists (select 1 from item_amount a where a.id = i.id and a.value between ? and ?)")
            p += [float(lo), float(hi)]
        return (" where " + " and ".join(w)) if w else "", p

    def unknown_label_hint(self, f):
        for k in LABEL_FIELDS + ("sources",):
            v = f.get(k)
            if v in (None, "", []):
                continue
            col = "source" if k == "sources" else k
            for val in _list(v):
                if not self.db.execute(f"select 1 from items where {col} = ? limit 1", (val,)).fetchone():
                    return f"{k}={val!r} is not a value in this user's data; see facets"
        if f.get("area"):
            for val in _list(f["area"]):
                if val != "unknown" and not self.db.execute("select 1 from item_area where area = ? limit 1", (val,)).fetchone():
                    return f"area={val!r} has no items for this user; see facets(by: area)"
        return None

    # ---------------------------------------------------------------- operations
    def total(self, f):
        w, p = self.where(f)
        return self.db.execute(f"select count(*) from items i{w}", p).fetchone()[0]

    def facets(self, f, by, top=30):
        w, p = self.where(f)
        total = self.total(f)
        if by == "area":
            sql = (f"select a.area as v, count(distinct i.id) as n from items i left join item_area a on a.id = i.id{w} "
                   f"group by a.area")
        else:
            col = "substr(i.event_date, 1, 7)" if by == "month" else f"i.{by}"
            sql = f"select {col} as v, count(*) as n from items i{w} group by v"
        rows = [(r["v"] if r["v"] not in ("",) else None, r["n"]) for r in self.db.execute(sql, p)]
        rows.sort(key=lambda r: (-r[1], r[0] is None, str(r[0])))
        shown = rows[:top]
        return dict(total_items=total, by=by, values=[dict(value=v, count=n) for v, n in shown],
                    other_count=sum(n for _, n in rows[top:]), multi_valued=by == "area")

    def search(self, f, sort="date_asc", limit=50, offset=0):
        w, p = self.where(f)
        order = "i.event_date desc, i.id desc" if sort == "date_desc" else "i.event_date asc, i.id asc"
        rows = self.db.execute(f"select * from items i{w} order by {order} limit ? offset ?", p + [limit, offset]).fetchall()
        return self.total(f), [self.row(r, preview=600) for r in rows]

    def ids(self, f, order="i.event_date asc, i.id asc"):
        w, p = self.where(f)
        return [r[0] for r in self.db.execute(f"select i.id from items i{w} order by {order}", p)]

    def get(self, ids_):
        out, missing = [], []
        for i in ids_:
            w, p = self.where({})
            r = self.db.execute(f"select * from items i{w}{' and' if w else ' where'} i.id = ?", p + [i]).fetchone()
            (out.append(self.row(r, preview=None)) if r else missing.append(i))
        return out, missing

    def rows(self, f):
        w, p = self.where(f)
        return self.db.execute(f"select * from items i{w} order by i.event_date asc, i.id asc", p).fetchall()

    def areas_of(self, item_id):
        return [r[0] for r in self.db.execute("select area from item_area where id = ? order by area", (item_id,))]

    def row(self, r, preview=600):
        text = r["text"] or ""
        truncated = preview is not None and len(text) > preview
        out = dict(id=r["id"], source=r["source"], event_date=r["event_date"], seen_date=r["seen_date"], sender=r["sender"],
                   sender_type=r["sender_type"], msg_type=r["msg_type"], entity=r["entity"], counterparty=r["counterparty"],
                   area=(self.areas_of(r["id"]) or ["unknown"]), person=r["person"],
                   text=text[:preview] if truncated else text, amounts=json.loads(r["amounts"] or "[]"), truncated=truncated)
        if r["subject"]:
            out["subject"] = r["subject"]
        if r["text_quality"]:
            out["text_quality"] = r["text_quality"]
        if r["locked"]:
            out["locked"] = True
        if r["doc"]:
            out["doc"] = json.loads(r["doc"])
        if r["direction"]:
            out["direction"] = r["direction"]
        return out

    def record(self, item_id):
        """The structured record behind a bureau or app item (for the number check)."""
        r = self.db.execute("select extra from items where id = ?", (item_id,)).fetchone()
        return (json.loads(r[0]) or {}).get("record") if r and r[0] else None

    def distinct(self, col):
        return [r[0] for r in self.db.execute(f"select distinct {col} from items where {col} is not null")]


def _list(v):
    return v if isinstance(v, list) else [v]


def _like_prefix(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _regexp(pattern, text):
    try:
        return 1 if re.search(pattern, text or "", re.I) else 0
    except re.error:
        return 0


def open_index(folder):
    os.makedirs(folder, exist_ok=True)
    return RawIndex(os.path.join(folder, "t1_index.sqlite"))
