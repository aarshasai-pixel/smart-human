"""Facts job (function 1 of 2): raw SMS, emails, PDFs and app data -> facts, for a batch of users, with every
stage's input read from and output written to BigQuery. Function 2, the profile service (profile_api.py), builds
each profile from these facts when Cloud Tasks calls it.

  python3 batch/run_facts.py --batch-id 2026-12-17-a --users-file users.txt --as-of 2026-12-17
         (--collect [--emails gs://bucket/emails/{user_id}/] [--unlocked ...] [--sms-start ...] | --inputs gs://bucket/users)
         [--received YYYY-MM-DD] [--llm --max-usd 5] [--parallel 2] [--group 4] [--from n5_ledger] [--to n8_loans]
         [--timeout 7200] [--flush 50] [--redo] [--enqueue tasks | --enqueue http://localhost:8080/v1/profile | --enqueue none]
         [--backend bq | --backend sqlite --sqlite runs.db] [--blobs gs://bucket/prefix | --blobs <dir>] [--work /tmp/sh]

Stages: every stage of run_user_v2.py except the profile's (n9_build_profile, n9_render), in the same order.
For each stage, for each group of users (--group fetched in one query; --parallel scripts at once):
  1. make a scratch folder; write into it the user's files as the earlier stages left them (read from BigQuery;
     PDFs and zips from GCS) and the shared libraries (BigQuery library_entries, the only copy);
  2. run the stage's script, unchanged, in that folder (killed after --timeout seconds);
  3. every file it added, changed or removed becomes rows in node_<stage> (.jsonl: one row per line);
  4. delete the folder.
Every --flush users, their rows go to BigQuery in one load job, their library changes as one MERGE (library.py), and
then their status rows to batch_runs. A crash therefore loses at most the users not yet flushed.

Hand-off: when a user's facts are complete (stage n8_loans saved), a task for the profile service is queued with the
facts' manifest (each contract file's sha256, see stages.FACTS_FILES) and a row goes to facts_ready. At the end, any
user with complete facts but no facts_ready row (a crash in between) is queued again; the task name makes that a no-op
when it was already queued.

Failures:
  - a user whose stage fails (script error, timeout, or an error saving its output) is not run further, as in
    run_user_v2.py; the reason is in batch_runs. Other users go on.
  - transient errors from BigQuery, GCS, Firestore or Cloud Tasks are retried; if they persist, the job stops (exit 1).
Exit code 0 means the batch ran to the end, even if some users failed (see batch_runs and the printed summary).

Rerunning the same --batch-id resumes: a user's stage that is already 'ok' in batch_runs is not run again, unless an
earlier stage was run again for that user in this run (or --redo). Users who failed a stage before --from are not run.
The scripts are those in smart-human/scripts; their logic and checks are not changed by this job.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import workspace as W  # noqa: E402
import library as LIB  # noqa: E402
import nodeio as IO  # noqa: E402
from build_profile import manifest_sha  # noqa: E402
from stages import COLLECT, FACT_STAGES, FACTS_CONTRACT, FACTS_LAST, LIBRARY_DIRS, PROFILE_STAGES, RANK, steps, user_dir  # noqa: E402
from store import BigQueryStore, GcsBlobs, LocalBlobs, SqliteStore, retry, transient  # noqa: E402
from tasks import enqueuer  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--batch-id", required=True)
ap.add_argument("--users", help="comma-separated user ids")
ap.add_argument("--users-file", help="one user id per line")
ap.add_argument("--as-of", required=True)
ap.add_argument("--received")
ap.add_argument("--inputs", help="folder or gs://bucket/prefix holding <uid>/ input folders already in N1 layout")
ap.add_argument("--collect", action="store_true",
                help="collect raw data instead of --inputs: SMS from BigQuery, the GoodScore app APIs, and the user's email "
                     "export (smart-human/collect, n1_pull.py)")
ap.add_argument("--emails", default=os.environ.get("SH_EMAILS", ""),
                help="with --collect: folder or gs:// prefix of the user's email export (.eml files + attachments/<id>/); "
                     "{user_id} is replaced; a user with nothing there is collected without emails")
ap.add_argument("--unlocked", default=os.environ.get("SH_UNLOCKED", ""), help="with --collect: unlocked PDFs, same form as --emails")
ap.add_argument("--sms-start", help="with --collect: SMS window start (default: n1_pull's fixed window)")
ap.add_argument("--sms-end", help="with --collect: SMS window end (excluded)")
ap.add_argument("--llm", action="store_true")
ap.add_argument("--max-usd", type=float, default=5.0)
ap.add_argument("--parallel", type=int, default=int(os.environ.get("SH_PARALLEL", "2")), help="scripts running at once")
ap.add_argument("--group", type=int, default=int(os.environ.get("SH_GROUP", "4")),
                help="users fetched from BigQuery in one query and held on disk together")
ap.add_argument("--timeout", type=int, default=int(os.environ.get("SH_STAGE_TIMEOUT", "7200")),
                help="seconds one script may run for one user before it is killed and the user marked failed")
ap.add_argument("--flush", type=int, default=int(os.environ.get("SH_FLUSH_USERS", "50")),
                help="users per load into BigQuery (a crash loses at most this many users' work on the stage)")
ap.add_argument("--redo", action="store_true", help="run every stage again, even where batch_runs says 'ok'")
ap.add_argument("--from", dest="from_stage", default=FACT_STAGES[0], choices=FACT_STAGES)
ap.add_argument("--to", dest="to_stage", default=FACT_STAGES[-1], choices=FACT_STAGES)
ap.add_argument("--enqueue", default=os.environ.get("SH_ENQUEUE", "tasks"),
                help="tasks (Cloud Tasks, see tasks.py), an http(s):// URL of the profile service, or none")
ap.add_argument("--backend", default=os.environ.get("SH_BACKEND", "bq"), choices=["bq", "sqlite"])
ap.add_argument("--sqlite", default="smart_human.db")
ap.add_argument("--blobs", default=os.environ.get("SH_BLOBS", ""))
ap.add_argument("--work", default=os.environ.get("SH_WORK", tempfile.gettempdir()))
a = ap.parse_args()

users = [u.strip() for u in (a.users or "").split(",") if u.strip()]
if a.users_file:
    with open(a.users_file) as fh:
        users += [l.strip() for l in fh if l.strip()]
users = list(dict.fromkeys(users))
if not users:
    sys.exit("no users: give --users or --users-file")

store = BigQueryStore() if a.backend == "bq" else SqliteStore(a.sqlite)
if a.blobs.startswith("gs://"):
    b, _, p = a.blobs[len("gs://"):].partition("/")
    blobs = GcsBlobs(b, p or "smart-human")
elif a.blobs:
    blobs = LocalBlobs(a.blobs)
else:
    sys.exit("--blobs is required: gs://bucket/prefix, or a folder for local runs")
tasks = enqueuer(a.enqueue)
retry(store.ensure, "create tables")

WORK = os.path.join(a.work, "sh-batch", a.batch_id)
os.makedirs(WORK, exist_ok=True)
now = IO.now


def run_rec(uid, stage, status, last, error=None, secs=0):
    return dict(batch_id=a.batch_id, user_id=uid, stage=stage, status=status, secs=secs, last=(last or "")[:300],
                error=error[:2000] if error else None, created_at=now())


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


def collect_inputs(uid, ws):
    """Raw data -> the user's input folder, with the importer unchanged (smart-human/collect/profile_pipeline/ingest/
    n1_pull.py): SMS from the BigQuery SMS table, the GoodScore app APIs, and the email export and unlocked PDFs if the
    user has them. A source that fails makes the importer exit non-zero, and the user fails here."""
    raw = os.path.join(ws, "_raw")  # outside the user's folders, so never saved as node rows
    argv = [sys.executable, "-m", "profile_pipeline.ingest.n1_pull", "--user", uid, "--received", a.received or a.as_of,
            "--users", os.path.join(ws, "data", "smart-human", "users")]
    for flag, tmpl in (("--emails", a.emails), ("--unlocked", a.unlocked)):
        if tmpl:
            local = os.path.join(raw, flag[2:])
            if fetch_folder(tmpl.replace("{user_id}", uid), local):
                argv += [flag, local]
    if a.sms_start:
        argv += ["--sms-start", a.sms_start]
    if a.sms_end:
        argv += ["--sms-end", a.sms_end]
    env = dict(os.environ, PYTHONPATH=COLLECT)
    p = subprocess.run(argv, cwd=ws, env=env, capture_output=True, text=True, timeout=a.timeout)
    shutil.rmtree(raw, ignore_errors=True)
    lines = [l for l in (p.stdout + p.stderr).splitlines() if l.strip()]
    if p.returncode:
        raise RuntimeError("collecting raw data failed: " + " | ".join(lines[-3:]))
    return (lines[-1:] or ["collected"])[0]


def fetch_inputs(uid, ws):
    """Batch ingestion: the user's input folder, collected from the sources (--collect) or copied from --inputs."""
    if a.collect:
        return collect_inputs(uid, ws)
    if not a.inputs:
        raise SystemExit("n0_inputs needs --inputs or --collect")
    src = a.inputs if a.inputs.startswith("gs://") else a.inputs.rstrip("/")
    if not fetch_folder(src.rstrip("/") + "/" + uid, os.path.join(ws, user_dir(uid))):
        raise FileNotFoundError(f"no input files under {src}/{uid}")
    return "inputs fetched"


def run_one(stage, uid, ws, argv):
    status, secs, last, error = IO.run_script(argv, ws, a.timeout, f".{stage}.log")
    return run_rec(uid, stage, status, last, error, secs)


def publish(uids):
    """Facts complete for these users: queue a profile task each, then record the manifest in facts_ready."""
    if not uids:
        return
    shas = store.fact_shas(a.batch_id, uids, RANK[PROFILE_STAGES[0]])
    rows = []
    for u in uids:
        files = shas.get(u)
        if not files:
            print(f"warning  {u}: facts complete but no facts files found; not queued", file=sys.stderr)
            continue
        msha = manifest_sha(files)
        tasks.enqueue(dict(user_id=u, batch_id=a.batch_id, as_of=a.as_of, source="smart_human", contract=FACTS_CONTRACT,
                           manifest_sha=msha, files=files))
        rows.append(dict(batch_id=a.batch_id, user_id=u, as_of=a.as_of, source="smart_human", contract=FACTS_CONTRACT,
                         manifest_sha=msha, files=json.dumps(files), created_at=now()))
    store.insert_rows("facts_ready", rows, [f"{r['batch_id']}|{r['user_id']}|{r['manifest_sha']}" for r in rows])


class Pending:
    """Users done with the stage but not yet saved: their rows, library copies and status rows."""

    def __init__(self, stage, sdir, start):
        self.stage, self.sdir, self.start, self.n = stage, sdir, start, 0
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
        store.write_stage(self.stage, self.rows)
        if self.lib:
            LIB.write_changes(store, self.start, self.lib, f"{a.batch_id}:{self.stage}",
                              os.path.join(self.sdir, f"library_ops_{self.n}.ndjson"))
        store.insert_runs(self.runs)
        if self.stage == FACTS_LAST:
            publish([r["user_id"] for r in self.runs if r["status"] == "ok"])
        os.remove(self.rows)
        for k in self.keep:
            os.remove(k)
        self.n += 1
        self._reset()


def open_group(stage, sdir, chunk, lib0):
    """Scratch folders for a group, filled from BigQuery (and GCS). Returns (folders, {uid: error} for users whose
    files could not be written, such as a missing blob). A transient error is raised so the whole group is retried."""
    wss = {u: W.new_workspace(sdir, u) for u in chunk}
    writers = {u: W.FileWriter(wss[u], u, blobs) for u in chunk}
    bad = {}
    for uid, path, _, content, uri in store.iter_latest(a.batch_id, chunk, RANK[stage]):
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


def save_user(stage, sdir, u, ws, before, lib0_files, pend):
    """The user's output as rows, and its changed library files."""
    upath = os.path.join(sdir, "_rows", u + ".ndjson")
    os.makedirs(os.path.dirname(upath), exist_ok=True)
    with open(upath, "w", encoding="utf-8") as out:
        IO.file_rows(a.batch_id, stage, u, ws, before, out, blobs)
    libs = []
    for path, full in W.library_files(ws).items():
        if lib0_files.get(path) != W.sha(full):
            keep = os.path.join(sdir, "_lib_changes", u, path)
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            shutil.copyfile(full, keep)
            libs.append((path, keep))
    pend.add_user(upath, libs)


def run_stage(stage, sdir, todo):
    lib0 = os.path.join(sdir, "_library")
    has_lib = stage != "n0_inputs"
    start = retry(lambda: LIB.materialize(store, lib0), "read library_entries") if has_lib else {}  # live library, BigQuery only
    lib0_files = {k: W.sha(v) for k, v in W.library_files(lib0).items()} if has_lib else {}
    pend = Pending(stage, sdir, start)
    out = []
    step = max(a.group, a.parallel)
    for i in range(0, len(todo), step):
        chunk = todo[i:i + step]
        runs = []
        if stage == "n0_inputs":
            wss = {u: W.new_workspace(sdir, u) for u in chunk}
            befores = {u: {} for u in chunk}
            for u in chunk:
                try:
                    last = retry(lambda u=u: fetch_inputs(u, wss[u]), f"fetch inputs {u}")
                    runs.append(run_rec(u, stage, "ok", last))
                except Exception as e:  # noqa: BLE001
                    runs.append(run_rec(u, stage, "failed", str(e), repr(e)))
        else:
            wss, bad = retry(lambda: open_group(stage, sdir, chunk, lib0), f"read {stage} inputs")
            runs += [run_rec(u, stage, "failed", f"could not write its files: {e}", repr(e)) for u, e in bad.items()]
            go = [u for u in chunk if u not in bad]
            befores = {u: W.snapshot(wss[u], u) for u in go}
            argvs = {u: dict((s[0], s[1]) for s in steps(u, a.as_of, a.received, a.llm, a.max_usd))[stage] for u in go}
            with ThreadPoolExecutor(max_workers=a.parallel) as ex:
                runs += list(ex.map(lambda u: run_one(stage, u, wss[u], argvs[u]), go))
        for r in runs:
            if r["status"] == "ok":
                u = r["user_id"]
                try:
                    save_user(stage, sdir, u, wss[u], befores[u], lib0_files, pend)
                except Exception as e:  # noqa: BLE001  (one user's output could not be saved: that user stops, others go on)
                    r.update(status="failed", last=f"could not save its output: {e}"[:300], error=repr(e)[:2000])
            pend.runs.append(r)
        out += runs
        for u in chunk:
            shutil.rmtree(wss[u], ignore_errors=True)
        if len(pend.runs) >= a.flush:
            pend.flush()
    pend.flush()
    return out


prior = store.latest_status(a.batch_id)
lo, hi = RANK[a.from_stage], RANK[a.to_stage]
stopped = [u for u in users if any(prior.get((u, s)) == "failed" for s in FACT_STAGES if RANK[s] < lo)]
alive = [u for u in users if u not in set(stopped)]
if stopped:
    print(f"not run  {len(stopped)} users failed a stage before {a.from_stage} in this batch")
redone = set()  # users that ran a stage in this run: their later stages must run again
summary = []
for stage in [s for s in FACT_STAGES if lo <= RANK[s] <= hi]:
    t_stage = time.time()
    needs_llm = stage != "n0_inputs" and dict((s[0], s[2]) for s in steps("x", a.as_of))[stage]
    # done already: 'ok', or 'skipped' as an LLM step and still run without --llm (it would be skipped again)
    done_status = {"ok", "skipped"} if needs_llm and not a.llm else {"ok"}
    todo = [u for u in alive if a.redo or u in redone or prior.get((u, stage)) not in done_status]
    sdir = os.path.join(WORK, stage)
    shutil.rmtree(sdir, ignore_errors=True)
    os.makedirs(sdir)
    runs = []
    if todo:
        store.clear(a.batch_id, stage, todo)  # rows an earlier, unfinished attempt left for these users
        if needs_llm and not a.llm:
            runs = [run_rec(u, stage, "skipped", "LLM step (use --llm)") for u in todo]
            store.insert_runs(runs)
        else:
            runs = run_stage(stage, sdir, todo)
    redone |= set(todo)
    failed = [r for r in runs if r["status"] == "failed"]
    alive = [u for u in alive if u not in {r["user_id"] for r in failed}]
    for r in failed:
        print(f"failed   {stage:22} {r['user_id']}  {(r['error'] or r['last']).splitlines()[-1][:150]}")
    print(f"done     {stage:22} {round(time.time() - t_stage, 1):>6}s  ok {sum(r['status'] == 'ok' for r in runs)}  failed {len(failed)}  "
          f"skipped {sum(r['status'] == 'skipped' for r in runs)}  already done {len(alive) + len(failed) - len(todo)}", flush=True)
    summary.append(dict(stage=stage, ok=sum(r["status"] == "ok" for r in runs), failed=[r["user_id"] for r in failed]))
    shutil.rmtree(sdir, ignore_errors=True)

# Hand-off backfill: users whose facts are complete but who have no facts_ready row (a crash between saving and queuing).
if RANK[FACTS_LAST] <= hi:
    final = store.latest_status(a.batch_id)
    have = store.facts_users(a.batch_id)
    late = [u for u in alive if final.get((u, FACTS_LAST)) == "ok" and u not in have]
    if late:
        print(f"queue    {len(late)} users whose facts were complete but not yet handed to the profile service")
        for i in range(0, len(late), 100):
            publish(late[i:i + 100])
print(json.dumps(dict(batch_id=a.batch_id, users=len(users), finished=len(alive), not_run=len(stopped), stages=summary)))
sys.exit(0)  # the batch ran to the end; per-user failures are in batch_runs (a crash exits non-zero, and a rerun resumes)
