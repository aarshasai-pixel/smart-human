"""Stage users: give a user ID, get the user's profile and raw data from the staging tables ([stage] in the config).

    src = open_source("stage_v1:<user_id>", "<user_id>")

Where the data is (config [stage], staging values in config/staging.toml):
  profiles      gs://.../md/profiles/   one uploaded profile page per user, named <n>_<user_id>_profile.md
  sms_table     BigQuery table of raw SMS (user_id, sender_id, sms_txn_timestamp_ist, body, ...)
  emails_table  BigQuery table of Gmail messages (user_id, gmail_message_id, internal_date, from_email, subject, body_text, ...)
  api_table     BigQuery table of app API responses, one row per user (credit_report, prefetched_bill, ...)
  attachments   gs://.../<user>/ email attachments (counted only: reading them needs the pipeline's N6)
  facts         gs://.../agent/users/{user}: a prepared facts_v1 folder. Used instead of the tables when it exists
                (the made-up TEST users live there; so does any stage user whose facts the pipeline built).

Without a prepared folder, the first read builds a small folder in the facts_v1 layout from the tables, once per machine:
  n3/messages.jsonl   every SMS (exact copies removed) and every email, unlabelled
  n8/bureau.json      the credit report from the API row, through the pipeline's own N8 adapter
  n9/profile_v1.1.md  the uploaded profile page
  _private/identity.json  person names found in the API row and the mailbox header (masking only; never returned)
  _stage_report.json  where each piece came from and counts (no content)
and reads it with FactsV1, so T1 (search, get, count, timeline, facets), T2's profile page and masking work unchanged.
Messages carry no N4 labels or N5/N7 ledger in this mode: area discovery sees them as unmapped (run the pipeline and
publish to `facts` for the full picture).

Nothing is pulled when the source is opened: the privacy guard (is_fixture / allow_real_users) runs first.
"""
import contextlib
import io
import json
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from datetime import date
from types import SimpleNamespace

from smart_human.agent.sources.facts_v1 import FactsV1

PROFILE_NAME = re.compile(r"(?:^|/)(?:\d+_)?([A-Za-z0-9]+)_profile\.md$")
ALL_TIME = ("2000-01-01 00:00:00", "2100-01-01 00:00:00")
MAX_EMAIL_CHARS = 20000
# key names in the API row whose values are a person's name (masking list; values never leave this module)
NAME_KEYS = re.compile(r"^(accountHolderName|firstName|lastName|fullName|panName|penaltyAccHolderName|OWNER-NAME|"
                       r"recipient_name|sender_name|new_names)$")


@dataclass(frozen=True)
class StageConfig:
    project: str = ""
    profiles: str = ""
    sms_table: str = ""
    emails_table: str = ""
    api_table: str = ""
    attachments: str = ""
    facts: str = ""

    @classmethod
    def from_settings(cls, s=None):
        if s is None:
            from smart_human.config import settings
            s = settings()
        return cls(project=s.project, profiles=s.stage_profiles, sms_table=s.stage_sms_table, emails_table=s.stage_emails_table,
                   api_table=s.stage_api_table, attachments=s.stage_attachments, facts=s.stage_facts)

    def fill(self, template, user):
        return template.replace("{user}", user).replace("{user_id}", user) if template else ""


# ------------------------------------------------------------------------------------------------ where things are
_INDEX = {}


def profile_index(cfg, refresh=False):
    """{user_id: profile key under cfg.profiles}, listed once per process."""
    if not cfg.profiles:
        return {}
    if refresh or cfg.profiles not in _INDEX:
        from smart_human.agent.core.store import open_store
        out = {}
        for k in open_store(cfg.profiles).list(""):
            m = PROFILE_NAME.search(k)
            if m:
                out[m.group(1)] = k
        _INDEX[cfg.profiles] = out
    return _INDEX[cfg.profiles]


def profile_text(cfg, user):
    key = profile_index(cfg).get(user)
    if not key:
        return None, None
    from smart_human.agent.core.store import open_store
    return open_store(cfg.profiles).get_bytes(key).decode("utf-8", errors="replace"), key


def prepared_folder(cfg, user):
    """The prepared facts_v1 folder of this user if it has files, else None (nothing is copied here)."""
    where = cfg.fill(cfg.facts, user)
    if not where:
        return None
    if not where.startswith("gs://"):
        return where if os.path.isdir(where) and os.listdir(where) else None
    from smart_human.agent.core.store import open_store
    try:
        return where if any(True for _ in open_store(where).list("")) else None
    except Exception:  # noqa: BLE001 - unreadable means not prepared
        return None


def _bq(cfg, sql, params):
    from smart_human.sources.raw_pull import bq_query
    return bq_query(cfg.project, sql, params)


def locate(user, cfg=None, counts=True):
    """Where this user's data is, and how much of it there is. Counts and dates only, never content."""
    cfg = cfg or StageConfig.from_settings()
    prof = profile_index(cfg).get(user)
    out = dict(user_id=user, mode="prepared" if prepared_folder(cfg, user) else "tables",
               profile=dict(found=bool(prof), file=os.path.basename(prof) if prof else None, where=cfg.profiles or None),
               prepared_facts=cfg.fill(cfg.facts, user) or None,
               sms=dict(table=cfg.sms_table or None), emails=dict(table=cfg.emails_table or None),
               api=dict(table=cfg.api_table or None), attachments=dict(where=cfg.fill(cfg.attachments, user) or None))
    if not counts:
        return out
    p = {"uid": ("STRING", user)}
    if cfg.sms_table:
        _, r = _bq(cfg, f"SELECT COUNT(*), MIN(sms_txn_timestamp_ist), MAX(sms_txn_timestamp_ist) FROM `{cfg.sms_table}` WHERE user_id = @uid", p)
        out["sms"].update(rows=int(r[0][0]), first=str(r[0][1] or "")[:10] or None, last=str(r[0][2] or "")[:10] or None)
    if cfg.emails_table:
        _, r = _bq(cfg, f"SELECT COUNT(*), COUNTIF(has_attachments), MIN(DATE(internal_date)), MAX(DATE(internal_date)) "
                        f"FROM `{cfg.emails_table}` WHERE user_id = @uid", p)
        out["emails"].update(rows=int(r[0][0]), with_attachments=int(r[0][1] or 0), first=r[0][2], last=r[0][3])
    if cfg.api_table:
        _, r = _bq(cfg, f"SELECT COUNT(*), MAX(fetched_at) FROM `{cfg.api_table}` WHERE user_id = @uid", p)
        from smart_human.sources.raw_pull import to_ist
        last = to_ist(r[0][1]) if r[0][1] else None
        out["api"].update(rows=int(r[0][0]), fetched_at=last.date().isoformat() if last else None)
    att = out["attachments"]["where"]
    if att and att.startswith("gs://"):
        from smart_human.agent.core.store import open_store
        try:
            att_keys = [k for k in open_store(att).list("") if not k.endswith("/")]
            out["attachments"].update(files=len(att_keys))
        except Exception as e:  # noqa: BLE001
            out["attachments"].update(files=None, error=type(e).__name__)
    return out


class AllowedUsers:
    """[agent] allowed_users, plus, when [stage] allow_users is on, every user with an uploaded profile page."""

    def __init__(self, listed=(), cfg=None, stage_users=False):
        self.listed, self.cfg, self.stage_users = set(listed or ()), cfg, bool(stage_users)

    def __contains__(self, user):
        if user in self.listed:
            return True
        return self.stage_users and self.cfg is not None and user in profile_index(self.cfg)

    def __iter__(self):
        return iter(sorted(self.listed))


def allowed_users(s):
    return AllowedUsers(s.agent_allowed_users, StageConfig.from_settings(s) if s.stage_allow_users else None, s.stage_allow_users)


# ------------------------------------------------------------------------------------------------ build from the tables
def _dlt_core(sender):
    """AD-HDFCBK-S -> HDFCBK; a plain sender stays as it is."""
    s = str(sender or "").strip()
    m = re.fullmatch(r"[A-Z]{2}-([A-Z0-9]{3,})(?:-[A-Z])?", s.upper())
    return m.group(1) if m else s


def _domain(addr):
    host = str(addr or "").rpartition("@")[2].lower().strip(">").strip()
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "ac") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _names_in(v, out):
    if isinstance(v, dict):
        for k, x in v.items():
            if NAME_KEYS.match(str(k)):
                for s in (x if isinstance(x, list) else [x]):
                    if isinstance(s, str) and 3 <= len(s.strip()) <= 60 and re.fullmatch(r"[A-Za-z .'-]+", s.strip()):
                        out.add(s.strip())
            else:
                _names_in(x, out)
    elif isinstance(v, list):
        for x in v:
            _names_in(x, out)


def build_folder(user, cfg, dest):
    """Pull the user's rows from the stage tables and write a facts_v1 folder at dest. Returns the stage report."""
    from smart_human.sources import raw_pull
    raw = os.path.join(dest, "_raw")
    os.makedirs(raw, exist_ok=True)
    a = SimpleNamespace(bq_project=cfg.project, user=user, sms_table=cfg.sms_table, sms_start=ALL_TIME[0], sms_end=ALL_TIME[1],
                        emails_table=cfg.emails_table, attachments=None, unlocked=None, api_table=cfg.api_table,
                        received=date.today().isoformat())
    rep = dict(user_id=user, mode="tables", built_at=time.strftime("%Y-%m-%dT%H:%M:%S"), sources={})
    msgs = []
    if cfg.sms_table:
        s = raw_pull.pull_sms(a, raw)
        rep["sources"]["sms"] = dict(table=cfg.sms_table, raw_rows=s["raw_rows"], rows=s["rows"], dropped=s["dropped"],
                                     adds_up=s["adds_up"], first=s["first"], last=s["last"])
        for l in open(os.path.join(raw, "sms.jsonl"), encoding="utf-8"):
            r = json.loads(l)
            msgs.append(dict(msg_id=r["msg_id"], kind="sms", channel="sms", ts_iso=r["ts_iso"], read_ts_iso=r.get("read_ts_iso"),
                             sender_id=r.get("sender_id"), sender_entity=_dlt_core(r.get("sender_id")), subject=None,
                             text=r.get("body") or ""))
    names = set()
    if cfg.emails_table:
        e, _ = raw_pull.read_emails_table(a, raw)
        rep["sources"]["emails"] = dict(table=cfg.emails_table, rows=e["rows"], table_rows=e["table_rows"], dropped=e["dropped"],
                                        adds_up=e["adds_up"], first=e["first"], last=e["last"],
                                        with_attachments=e["with_attachments"], mailbox_known=e["mailbox_known"])
        for l in open(os.path.join(raw, "emails.jsonl"), encoding="utf-8"):
            r = json.loads(l)
            for x in r.get("delivered_to") or []:
                if x.get("name"):
                    names.add(x["name"])
            frm = raw_pull.addresses(r.get("sender_id"))
            addr = frm[0]["address"] if frm else str(r.get("sender_id") or "")
            msgs.append(dict(msg_id="email:" + r["message_id"], kind="email", channel="email", ts_iso=r["ts_iso"],
                             read_ts_iso=r["ts_iso"], sender_id=_domain(addr), sender_entity=_domain(addr),
                             subject=r.get("subject"), text=(r.get("body") or "")[:MAX_EMAIL_CHARS],
                             attachments=len(r.get("attachments") or [])))
    os.makedirs(os.path.join(dest, "n3"), exist_ok=True)
    with open(os.path.join(dest, "n3", "messages.jsonl"), "w", encoding="utf-8") as fh:
        for m in sorted(msgs, key=lambda m: (m["ts_iso"] or "", m["msg_id"])):
            fh.write(json.dumps(m, ensure_ascii=False) + "\n")
    if cfg.api_table:
        b = raw_pull.pull_api_bundle(a, raw)
        fetched = raw_pull.to_ist(b.get("fetched_at")) if b.get("fetched_at") else None
        rep["sources"]["api"] = dict(table=cfg.api_table, row=b["row"], fetched_at=fetched.date().isoformat() if fetched else None,
                                     ok=b.get("ok"), failed=b.get("failed"))
        if b["row"]:
            dump = os.path.join(raw, b["dir"])
            for fn in os.listdir(dump):
                if fn.endswith(".json") and not fn.startswith("_"):
                    try:
                        _names_in(json.load(open(os.path.join(dump, fn), encoding="utf-8")), names)
                    except ValueError:
                        pass
            if "credit_report" in (b.get("ok") or []):
                from smart_human.pipeline.nodes import n8_bureau
                with contextlib.redirect_stdout(io.StringIO()):   # N8 prints its totals: real figures stay out of logs
                    n8_bureau.run(SimpleNamespace(user_dir=raw, run_dir=dest))
                bj = json.load(open(os.path.join(dest, "n8", "bureau.json"), encoding="utf-8"))
                rep["sources"]["api"].update(bureau_accounts=len(bj.get("accounts") or []), enquiries=len(bj.get("enquiries") or []))
    text, key = profile_text(cfg, user)
    rep["sources"]["profile"] = dict(where=cfg.profiles or None, file=os.path.basename(key) if key else None, found=bool(text))
    if text:
        os.makedirs(os.path.join(dest, "n9"), exist_ok=True)
        open(os.path.join(dest, "n9", "profile_v1.1.md"), "w", encoding="utf-8").write(text)
    att = cfg.fill(cfg.attachments, user)
    rep["sources"]["attachments"] = dict(where=att or None, read=False,
                                         note="attachments are not read in this mode (the pipeline's N6 extracts them)")
    os.makedirs(os.path.join(dest, "_private"), exist_ok=True)
    json.dump(dict(people=[dict(names=sorted(names))]), open(os.path.join(dest, "_private", "identity.json"), "w"), ensure_ascii=False)
    rep["names_for_masking"] = len(names)
    rep["messages"] = dict(sms=sum(1 for m in msgs if m["kind"] == "sms"), email=sum(1 for m in msgs if m["kind"] == "email"))
    json.dump(rep, open(os.path.join(dest, "_stage_report.json"), "w"), indent=1, default=str)
    shutil.rmtree(raw, ignore_errors=True)
    return rep


def cache_root():
    return os.path.join(os.environ.get("AGENT_SOURCE_CACHE") or os.path.join(tempfile.gettempdir(), "agent_sources"), "stage")


def built_folder(user, cfg):
    """The cached folder built from the tables, building it on first use (in a temporary folder moved into place)."""
    root = cache_root()
    dest = os.path.join(root, user)
    if os.path.exists(os.path.join(dest, "_stage_report.json")):
        return dest
    os.makedirs(root, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=root, prefix=f".{user}-")
    os.chmod(tmp, 0o700)
    try:
        build_folder(user, cfg, tmp)
        try:
            os.rename(tmp, dest)
        except OSError:   # another process finished first
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return dest


def publish(user, cfg, folder):
    """Copy a built folder to the prepared place ([stage] facts), so deployed services read it instead of pulling the tables.
    Writes real data to the staging bucket: run it only with the owner's yes. Refuses to overwrite a prepared folder."""
    where = cfg.fill(cfg.facts, user)
    if not where:
        raise ValueError("[stage] facts is not set: nowhere to publish")
    if prepared_folder(cfg, user):
        raise ValueError(f"{where} already has files: not overwritten")
    from smart_human.agent.core.store import open_store
    dest = open_store(where)
    n = 0
    for root, _, files in os.walk(folder):
        for fn in files:
            path = os.path.join(root, fn)
            dest.put_bytes(os.path.relpath(path, folder).replace(os.sep, "/"), open(path, "rb").read())
            n += 1
    return dict(published=where, files=n)


# ------------------------------------------------------------------------------------------------ the source
class StageV1(FactsV1):
    """FactsV1 over a stage user's folder: the prepared one if it exists, else one built from the tables on first read.
    The uploaded profile page, when there is one, is the page the run reads."""
    name = "stage_v1"

    def __init__(self, user_id, cfg=None, mapping=None):
        self.cfg = cfg or StageConfig.from_settings()
        self.prepared = prepared_folder(self.cfg, user_id)
        if self.prepared:
            from smart_human.agent.sources import local_folder
            super().__init__(local_folder(self.prepared), user_id, mapping=mapping)
        else:
            # FactsV1's set-up without touching the folder: nothing is pulled until the first read
            import tomllib
            from smart_human.agent.sources.facts_v1 import MAPPING
            self._folder, self.user_id = None, user_id
            with open(mapping or MAPPING, "rb") as fh:
                self.map = tomllib.load(fh)
            self.files = self.map["files"]

    # FactsV1.__init__ stores folder; for the tables mode it is built on first use
    @property
    def folder(self):
        if self._folder is None:
            self._folder = built_folder(self.user_id, self.cfg)
        return self._folder

    @folder.setter
    def folder(self, v):
        self._folder = v

    @property
    def is_fixture(self):
        if self._folder is None:   # tables mode: real stage data, known without pulling it
            return False
        return os.path.exists(os.path.join(self._folder, self.files["fixture_marker"]))

    @is_fixture.setter
    def is_fixture(self, v):
        pass   # FactsV1.__init__ sets it from the folder; here it is always read from the folder

    def profile_md(self):
        text, _ = profile_text(self.cfg, self.user_id) if self.cfg.profiles else (None, None)
        return text if text else super().profile_md()

    def stage_report(self):
        """Where this user's data came from (counts only). Never the content."""
        if self.prepared:
            key = profile_index(self.cfg).get(self.user_id)
            return dict(user_id=self.user_id, mode="prepared", facts=self.prepared,
                        profile=dict(found=bool(key), file=os.path.basename(key) if key else None, where=self.cfg.profiles or None))
        p = os.path.join(self.folder, "_stage_report.json")
        return json.load(open(p)) if os.path.exists(p) else None


# ------------------------------------------------------------------------------------------------ command line
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Stage users: find, or build, one user's data from the staging tables. Prints counts only.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="users with an uploaded profile page")
    for c in ("locate", "build"):
        p = sub.add_parser(c, help="where the user's data is, with counts" if c == "locate" else "build the cached folder now")
        p.add_argument("--user", required=True)
        if c == "build":
            p.add_argument("--publish", action="store_true",
                           help="also copy it to [stage] facts for the deployed services (writes real data to staging: owner's yes)")
    a = ap.parse_args(argv)
    cfg = StageConfig.from_settings()
    if a.cmd == "list":
        idx = profile_index(cfg)
        print(json.dumps(dict(where=cfg.profiles, users=len(idx), user_ids=sorted(idx)), indent=1))
    elif a.cmd == "locate":
        print(json.dumps(locate(a.user, cfg), indent=1, default=str))
    else:
        src = StageV1(a.user, cfg)
        _ = src.folder
        out = dict(report=src.stage_report())
        if a.publish:
            if src.prepared:
                out["publish"] = "already prepared: nothing to publish"
            else:
                out["publish"] = publish(a.user, cfg, src.folder)
        print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
