"""Facts job (service 1 of 2): raw SMS, emails, PDFs and app data -> facts, for a batch of users, with every stage's
input read from and output written to BigQuery. Service 2, the profile service (api/profile.py), builds each profile
from these facts when Cloud Tasks calls it.

    FactsJob(settings, FactsRequest(batch_id=..., users=[...], as_of=..., collect=True, llm=True)).run()

Stages: every node in pipeline/registry.py except the profile's (n9_build_profile, n9_render), in order, after
n0_inputs (collecting each user's raw data). For each stage, for each group of users (settings.group fetched in one
query; settings.parallel nodes at once):
  1. make a scratch folder; write into it the user's files as the earlier stages left them (read from BigQuery;
     PDFs and zips from GCS) and the shared libraries (BigQuery library_entries, the only copy);
  2. run the node in that folder, in its own process (killed after config.STAGE_TIMEOUT_S seconds);
  3. every file it added, changed or removed becomes rows in node_<stage> (.jsonl: one row per line);
  4. delete the folder.
Every settings.flush_users users, their rows go to BigQuery in one load job, their library changes as one MERGE
(storage/library.py), and then their status rows to batch_runs. A crash therefore loses at most the users not yet flushed.

Hand-off: when a user's facts are complete (stage n8_loans saved), a task for the profile service is queued with the
facts' manifest (each contract file's sha256, see registry.FACTS_FILES) and a row goes to facts_ready. At the end, any
user with complete facts but no facts_ready row (a crash in between) is queued again; the task name makes that a no-op
when it was already queued.

Failures:
  - a user whose stage fails (node error, timeout, or an error saving its output) is not run further; the reason is in
    batch_runs. Other users go on.
  - transient errors from BigQuery, GCS, Firestore or Cloud Tasks are retried; if they persist, the job raises.
run() returning means the batch ran to the end, even if some users failed (see batch_runs and the summary).

Running the same batch_id again resumes: a user's stage that is already 'ok' in batch_runs is not run again, unless an
earlier stage was run again for that user in this run (or redo). Users who failed a stage before from_stage are not run.
"""
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from smart_human.config import STAGE_TIMEOUT_S
from smart_human.jobs.profile_job import manifest_sha
from smart_human.pipeline import runner
from smart_human.pipeline.context import NodeContext
from smart_human.pipeline.registry import (BY_STAGE, FACT_STAGES, FACTS_CONTRACT, FACTS_LAST, LIBRARY_DIRS, PROFILE_STAGES,
                                           RANK, user_dir)
from smart_human.sources import raw_pull
from smart_human.storage import library as LIB
from smart_human.storage import rows as IO
from smart_human.storage import workspace as W
from smart_human.storage.store import open_blobs, open_store, retry, transient
from smart_human.storage.tasks import enqueuer


@dataclass
class FactsRequest:
    batch_id: str
    users: list
    as_of: str
    received: str = None        # default: as_of
    llm: bool = False
    max_usd: float = 5.0
    collect: bool = True        # collect raw data from the sources; False: copy each user's folder from inputs
    inputs: str = ""            # folder or gs://bucket/prefix holding <uid>/ input folders already in N1 layout
    emails: str = ""            # folder or gs:// prefix of the email export ({user_id} is replaced)
    unlocked: str = ""          # the same, for unlocked PDFs
    sms_start: str = None
    sms_end: str = None
    sms_table: str = None       # BigQuery SMS table for this request (default: [sources] sms_table)
    emails_table: str = None    # BigQuery table of Gmail messages, instead of an .eml export (raw_pull.read_emails_table)
    attachments: str = ""       # folder or gs:// prefix of <message id>/<file> attachment files for emails_table ({user_id} replaced)
    api_table: str = None       # BigQuery table of stored app API responses, instead of calling the APIs
    from_stage: str = FACT_STAGES[0]
    to_stage: str = FACT_STAGES[-1]
    redo: bool = False


def fetch_folder(src, dest):
    """Copies a local folder or every object under a gs:// prefix into dest; returns how many files."""
    n = 0
    if src.startswith("gs://"):
        from google.cloud import storage
        bucket, _, prefix = src[len("gs://"):].partition("/")
        prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        for bl in storage.Client().list_blobs(bucket, prefix=prefix):
            if bl.name.endswith("/"):
                continue
            p = os.path.join(dest, bl.name[len(prefix):])
            os.makedirs(os.path.dirname(p), exist_ok=True)
            bl.download_to_filename(p)
            n += 1
    elif os.path.isdir(src):
        shutil.copytree(src, dest, dirs_exist_ok=True)
        n = sum(len(f) for _, _, f in os.walk(dest))
    return n


class _Pending:
    """Users done with the stage but not yet saved: their rows, library copies and status rows."""

    def __init__(self, job, stage, sdir, start):
        self.job, self.stage, self.sdir, self.start, self.n = job, stage, sdir, start, 0
        self._reset()

    def _reset(self):
        self.rows = os.path.join(self.sdir, f"rows_{self.n}.ndjson")
        open(self.rows, "w").close()
        self.runs, self.lib, self.keep = [], {}, []

    def add_user(self, upath, libs):
        with open(self.rows, "ab") as out, open(upath, "rb") as src:
            shutil.copyfileobj(src, out)
        os.remove(upath)
        for path, keep in libs:
            self.lib.setdefault(path, []).append(keep)
            self.keep.append(keep)

    def flush(self):
        """Rows, then library changes, then status: a user is 'ok' in batch_runs only once its output is saved."""
        if not self.runs:
            return
        j = self.job
        j.store.write_stage(self.stage, self.rows)
        if self.lib:
            LIB.write_changes(j.store, self.start, self.lib, f"{j.req.batch_id}:{self.stage}",
                              os.path.join(self.sdir, f"library_ops_{self.n}.ndjson"))
        j.store.insert_runs(self.runs)
        if self.stage == FACTS_LAST:
            j.publish([r["user_id"] for r in self.runs if r["status"] == "ok"])
        os.remove(self.rows)
        for k in self.keep:
            os.remove(k)
        self.n += 1
        self._reset()


def _print(msg):
    print(msg, flush=True)


class FactsJob:
    def __init__(self, settings, req, store=None, blobs=None, tasks=None, log=_print):
        self.s, self.req = settings, req
        self.received = req.received or req.as_of
        if not settings.blobs and blobs is None:
            raise ValueError("storage.blobs is required: gs://bucket/prefix, or a folder for local runs")
        self.store = store or open_store(settings)
        self.blobs = blobs or open_blobs(settings.blobs)
        self.tasks = tasks or enqueuer(settings)
        self.work = os.path.join(settings.work, "sh-batch", req.batch_id)
        self.log = log

    # ------------------------------------------------------------ records
    def run_rec(self, uid, stage, status, last, error=None, secs=0):
        return dict(batch_id=self.req.batch_id, user_id=uid, stage=stage, status=status, secs=secs, last=(last or "")[:300],
                    error=error[:2000] if error else None, created_at=IO.now())

    def ctx(self, uid):
        return NodeContext(user_id=uid, as_of=self.req.as_of, received=self.received, llm=self.req.llm,
                           max_usd=self.req.max_usd, model=self.s.model)

    # ------------------------------------------------------------ n0_inputs
    def collect_inputs(self, uid, ws):
        """Raw data -> the user's input folder (sources/raw_pull.py): SMS from the BigQuery SMS table, the GoodScore
        app APIs, and the email export and unlocked PDFs if the user has them. A source that fails fails the user."""
        r = self.req
        raw = os.path.join(ws, "_raw")  # outside the user's folders, so never saved as node rows
        local = {}
        for k, tmpl in (("emails", r.emails), ("unlocked", r.unlocked), ("attachments", r.attachments)):
            if tmpl:
                dest = os.path.join(raw, k)
                if fetch_folder(tmpl.replace("{user_id}", uid), dest):
                    local[k] = dest
        pull = raw_pull.from_settings(self.s, uid, self.received, os.path.join(ws, "data", "smart-human", "users"),
                                      emails=local.get("emails"), unlocked=local.get("unlocked"),
                                      sms_start=r.sms_start, sms_end=r.sms_end, sms_table=r.sms_table,
                                      emails_table=r.emails_table, attachments=local.get("attachments"), api_table=r.api_table)
        log_path = os.path.join(ws, ".n0_collect.log")
        code, timed_out = runner.run_isolated(raw_pull.collect, (pull,), log_path, cwd=ws, timeout=STAGE_TIMEOUT_S)
        shutil.rmtree(raw, ignore_errors=True)
        status, _, last, error = runner.summarize(log_path, code, timed_out, STAGE_TIMEOUT_S, 0)
        if status != "ok":
            raise RuntimeError("collecting raw data failed: " + " | ".join((error or last or "").splitlines()[-3:]))
        return last or "collected"

    def fetch_inputs(self, uid, ws):
        """Batch ingestion: the user's input folder, collected from the sources or copied from inputs."""
        r = self.req
        if r.collect:
            return self.collect_inputs(uid, ws)
        if not r.inputs:
            raise ValueError("n0_inputs needs inputs or collect")
        src = r.inputs if r.inputs.startswith("gs://") else r.inputs.rstrip("/")
        if not fetch_folder(src.rstrip("/") + "/" + uid, os.path.join(ws, user_dir(uid))):
            raise FileNotFoundError(f"no input files under {src}/{uid}")
        return "inputs fetched"

    # ------------------------------------------------------------ one stage
    def run_one(self, stage, uid, ws):
        status, secs, last, error = runner.run_node(stage, self.ctx(uid), ws, STAGE_TIMEOUT_S, f".{stage}.log", self.s)
        return self.run_rec(uid, stage, status, last, error, secs)

    def publish(self, uids):
        """Facts complete for these users: queue a profile task each, then record the manifest in facts_ready."""
        if not uids:
            return
        b = self.req.batch_id
        shas = self.store.fact_shas(b, uids, RANK[PROFILE_STAGES[0]])
        rows = []
        for u in uids:
            files = shas.get(u)
            if not files:
                print(f"warning  {u}: facts complete but no facts files found; not queued", file=sys.stderr, flush=True)
                continue
            msha = manifest_sha(files)
            self.tasks.enqueue(dict(user_id=u, batch_id=b, as_of=self.req.as_of, source="smart_human", contract=FACTS_CONTRACT,
                                    manifest_sha=msha, files=files))
            rows.append(dict(batch_id=b, user_id=u, as_of=self.req.as_of, source="smart_human", contract=FACTS_CONTRACT,
                             manifest_sha=msha, files=json.dumps(files), created_at=IO.now()))
        self.store.insert_rows("facts_ready", rows, [f"{r['batch_id']}|{r['user_id']}|{r['manifest_sha']}" for r in rows])

    def open_group(self, stage, sdir, chunk, lib0):
        """Scratch folders for a group, filled from BigQuery (and GCS). Returns (folders, {uid: error} for users whose
        files could not be written, such as a missing blob). A transient error is raised so the whole group is retried."""
        wss = {u: W.new_workspace(sdir, u) for u in chunk}
        writers = {u: W.FileWriter(wss[u], u, self.blobs) for u in chunk}
        bad = {}
        for uid, path, _, content, uri in self.store.iter_latest(self.req.batch_id, chunk, RANK[stage]):
            if uid in bad:
                continue
            try:
                writers[uid].add(path, content, uri)
            except Exception as e:  # noqa: BLE001
                if transient(e):
                    raise
                bad[uid] = e
                writers[uid].close()
        for w in writers.values():
            w.close()
        for u in chunk:
            if u not in bad:
                for d in LIBRARY_DIRS:
                    shutil.copytree(os.path.join(lib0, d), os.path.join(wss[u], d), dirs_exist_ok=True)
        return wss, bad

    def save_user(self, stage, sdir, u, ws, before, lib0_files, pend):
        """The user's output as rows, and its changed library files."""
        upath = os.path.join(sdir, "_rows", u + ".ndjson")
        os.makedirs(os.path.dirname(upath), exist_ok=True)
        with open(upath, "w", encoding="utf-8") as out:
            IO.file_rows(self.req.batch_id, stage, u, ws, before, out, self.blobs)
        libs = []
        for path, full in W.library_files(ws).items():
            if lib0_files.get(path) != W.sha(full):
                keep = os.path.join(sdir, "_lib_changes", u, path)
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                shutil.copyfile(full, keep)
                libs.append((path, keep))
        pend.add_user(upath, libs)

    def run_stage(self, stage, sdir, todo):
        s = self.s
        lib0 = os.path.join(sdir, "_library")
        has_lib = stage != "n0_inputs"
        start = retry(lambda: LIB.materialize(self.store, lib0), "read library_entries") if has_lib else {}  # live library, BigQuery only
        lib0_files = {k: W.sha(v) for k, v in W.library_files(lib0).items()} if has_lib else {}
        pend = _Pending(self, stage, sdir, start)
        out = []
        step = max(s.group, s.parallel)
        for i in range(0, len(todo), step):
            chunk = todo[i:i + step]
            runs = []
            if stage == "n0_inputs":
                wss = {u: W.new_workspace(sdir, u) for u in chunk}
                befores = {u: {} for u in chunk}
                for u in chunk:
                    try:
                        last = retry(lambda u=u: self.fetch_inputs(u, wss[u]), f"fetch inputs {u}")
                        runs.append(self.run_rec(u, stage, "ok", last))
                    except Exception as e:  # noqa: BLE001
                        runs.append(self.run_rec(u, stage, "failed", str(e), repr(e)))
            else:
                wss, bad = retry(lambda: self.open_group(stage, sdir, chunk, lib0), f"read {stage} inputs")
                runs += [self.run_rec(u, stage, "failed", f"could not write its files: {e}", repr(e)) for u, e in bad.items()]
                go = [u for u in chunk if u not in bad]
                befores = {u: W.snapshot(wss[u], u) for u in go}
                with ThreadPoolExecutor(max_workers=s.parallel) as ex:
                    runs += list(ex.map(lambda u: self.run_one(stage, u, wss[u]), go))
            for r in runs:
                if r["status"] == "ok":
                    u = r["user_id"]
                    try:
                        self.save_user(stage, sdir, u, wss[u], befores[u], lib0_files, pend)
                    except Exception as e:  # noqa: BLE001  (one user's output could not be saved: that user stops, others go on)
                        r.update(status="failed", last=f"could not save its output: {e}"[:300], error=repr(e)[:2000])
                pend.runs.append(r)
            out += runs
            for u in chunk:
                shutil.rmtree(wss[u], ignore_errors=True)
            if len(pend.runs) >= s.flush_users:
                pend.flush()
        pend.flush()
        return out

    # ------------------------------------------------------------ the batch
    def run(self):
        """Runs the batch to the end; returns the summary (also logged as the job's last line)."""
        r, store = self.req, self.store
        users = list(dict.fromkeys(u for u in r.users if u))
        if not users:
            raise ValueError("no users")
        retry(store.ensure, "create tables")
        os.makedirs(self.work, exist_ok=True)
        prior = store.latest_status(r.batch_id)
        lo, hi = RANK[r.from_stage], RANK[r.to_stage]
        stopped = [u for u in users if any(prior.get((u, s)) == "failed" for s in FACT_STAGES if RANK[s] < lo)]
        alive = [u for u in users if u not in set(stopped)]
        if stopped:
            self.log(f"not run  {len(stopped)} users failed a stage before {r.from_stage} in this batch")
        redone = set()  # users that ran a stage in this run: their later stages must run again
        summary = []
        for stage in [s for s in FACT_STAGES if lo <= RANK[s] <= hi]:
            t_stage = time.time()
            needs_llm = stage != "n0_inputs" and BY_STAGE[stage].needs_llm
            # done already: 'ok', or 'skipped' as an LLM step and still run without the LLM (it would be skipped again)
            done_status = {"ok", "skipped"} if needs_llm and not r.llm else {"ok"}
            todo = [u for u in alive if r.redo or u in redone or prior.get((u, stage)) not in done_status]
            sdir = os.path.join(self.work, stage)
            shutil.rmtree(sdir, ignore_errors=True)
            os.makedirs(sdir)
            runs = []
            if todo:
                store.clear(r.batch_id, stage, todo)  # rows an earlier, unfinished attempt left for these users
                if needs_llm and not r.llm:
                    runs = [self.run_rec(u, stage, "skipped", "LLM step (use --llm)") for u in todo]
                    store.insert_runs(runs)
                else:
                    runs = self.run_stage(stage, sdir, todo)
            redone |= set(todo)
            failed = [x for x in runs if x["status"] == "failed"]
            alive = [u for u in alive if u not in {x["user_id"] for x in failed}]
            for x in failed:
                self.log(f"failed   {stage:22} {x['user_id']}  {(x['error'] or x['last']).splitlines()[-1][:150]}")
            self.log(f"done     {stage:22} {round(time.time() - t_stage, 1):>6}s  ok {sum(x['status'] == 'ok' for x in runs)}  "
                     f"failed {len(failed)}  skipped {sum(x['status'] == 'skipped' for x in runs)}  "
                     f"already done {len(alive) + len(failed) - len(todo)}")
            summary.append(dict(stage=stage, ok=sum(x["status"] == "ok" for x in runs), failed=[x["user_id"] for x in failed]))
            shutil.rmtree(sdir, ignore_errors=True)

        # Hand-off backfill: users whose facts are complete but who have no facts_ready row (a crash between saving and queuing).
        if RANK[FACTS_LAST] <= hi:
            final = store.latest_status(r.batch_id)
            have = store.facts_users(r.batch_id)
            late = [u for u in alive if final.get((u, FACTS_LAST)) == "ok" and u not in have]
            if late:
                self.log(f"queue    {len(late)} users whose facts were complete but not yet handed to the profile service")
                for i in range(0, len(late), 100):
                    self.publish(late[i:i + 100])
        out = dict(batch_id=r.batch_id, users=len(users), finished=len(alive), not_run=len(stopped), stages=summary)
        self.log(json.dumps(out))
        return out


def run_request(settings_dict, req_dict):
    """A facts job in its own process (api/facts.py starts it with runner.run_isolated): plain-dict arguments."""
    from smart_human.config import Settings
    FactsJob(Settings.from_dict(settings_dict), FactsRequest(**req_dict)).run()
