"""Where node inputs and outputs live between stages: BigQuery (production) or SQLite (local runs and tests).

Tables (dataset config.BQ_DATASET, smart_human):
  node_<stage>   one per stage: what that stage added or changed, per batch and user.
                 batch_id, user_id, stage, path, part_no, content, blob_uri, deleted, sha256, created_at
                 partitioned by day on created_at, clustered by batch_id, user_id, path
  library_entries  shared libraries, the only copy: one row per line (see library.py).
                 file, seq, line, deleted, version, updated_at   clustered by file
  batch_runs     one row per batch, stage and user: status, seconds, last output line, error (streamed in; a rerun
                 adds rows, the newest per user and stage counts).
  facts_ready    one row per batch and user whose facts are complete: the contract, a hash over the facts files
                 (manifest_sha) and each file's sha256 (files, JSON). Written by the facts job when it queues the
                 profile task (streamed in).
The facts job loads node rows with load jobs (and clears a rerun's rows with DML first). The profile service streams
its rows in instead (one user per request), so no DML is ever run on node_n9_* tables. Readers take, per user and
path, the newest stage and within it the newest write (created_at), so a retried attempt simply replaces the earlier one.
Binary files (PDFs, zips) are stored by a blob store (GCS in production) and the row keeps blob_uri.
Calls to Google services are retried on transient errors (rate limits, 5xx, concurrent DML, dropped connections).
"""
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
import uuid

from smart_human.pipeline.registry import FACTS_FILES, RANK, STAGES

FACT_EXACT = [f for f in FACTS_FILES if not f.endswith("/")]
FACT_DIRS = [f for f in FACTS_FILES if f.endswith("/")]


def transient(e):
    """True for errors worth retrying: rate limits, 5xx, concurrent DML conflicts, dropped connections."""
    try:
        from google.api_core import exceptions as X
        if isinstance(e, (X.TooManyRequests, X.InternalServerError, X.BadGateway, X.ServiceUnavailable, X.GatewayTimeout,
                          X.DeadlineExceeded)):
            return True
        if isinstance(e, X.GoogleAPICallError):
            m = str(e).lower()
            return any(k in m for k in ("ratelimitexceeded", "rate limit", "quota exceeded", "concurrent", "aborted",
                                         "backenderror", "internalerror", "try again"))
    except ImportError:
        pass
    mod = type(e).__module__ or ""
    return isinstance(e, (ConnectionError, TimeoutError)) or mod.startswith(("requests", "urllib3", "google.auth.exceptions"))


def retry(fn, what, tries=6):
    """fn() with retries on transient errors (2, 4, 8, ... seconds, at most 60); other errors are raised at once."""
    for attempt in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if not transient(e) or attempt == tries - 1:
                raise
            wait = min(60, 2 ** (attempt + 1))
            print(f"retry    {what}: {type(e).__name__}: {str(e)[:200]} (again in {wait}s)", file=sys.stderr, flush=True)
            time.sleep(wait)

NODE_SCHEMA = [("batch_id", "STRING"), ("user_id", "STRING"), ("stage", "STRING"), ("path", "STRING"), ("part_no", "INT64"),
               ("content", "STRING"), ("blob_uri", "STRING"), ("deleted", "BOOL"), ("sha256", "STRING"), ("created_at", "TIMESTAMP")]
LIB_SCHEMA = [("file", "STRING"), ("seq", "INT64"), ("line", "STRING"), ("deleted", "BOOL"), ("version", "STRING"),
              ("updated_at", "TIMESTAMP")]
OPS_SCHEMA = [("file", "STRING"), ("seq", "INT64"), ("line", "STRING"), ("op", "STRING"), ("version", "STRING"), ("updated_at", "TIMESTAMP")]
FACTS_SCHEMA = [("batch_id", "STRING"), ("user_id", "STRING"), ("as_of", "STRING"), ("source", "STRING"), ("contract", "STRING"),
                ("manifest_sha", "STRING"), ("files", "STRING"), ("created_at", "TIMESTAMP")]
RUN_SCHEMA = [("batch_id", "STRING"), ("user_id", "STRING"), ("stage", "STRING"), ("status", "STRING"), ("secs", "FLOAT64"),
              ("last", "STRING"), ("error", "STRING"), ("created_at", "TIMESTAMP")]


def table(stage):
    return "node_" + stage


# ---------------------------------------------------------------- blobs
class LocalBlobs:
    def __init__(self, root):
        self.root = root

    def upload(self, src, key):
        dest = os.path.join(self.root, key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(src, dest)
        return "file://" + dest

    def download(self, uri, dest):
        shutil.copyfile(uri[len("file://"):], dest)


class GcsBlobs:
    def __init__(self, bucket, prefix="smart-human"):
        from google.cloud import storage
        self.client = storage.Client()
        self.bucket, self.prefix = self.client.bucket(bucket), prefix.strip("/")

    def upload(self, src, key):
        name = f"{self.prefix}/{key}"
        retry(lambda: self.bucket.blob(name).upload_from_filename(src), f"upload {name}")  # streams from disk
        return f"gs://{self.bucket.name}/{name}"

    def download(self, uri, dest):
        bucket, name = uri[len("gs://"):].split("/", 1)
        self.client.bucket(bucket).blob(name).download_to_filename(dest)  # streams to disk; the caller retries the group


# ---------------------------------------------------------------- BigQuery
class BigQueryStore:
    def __init__(self, project=None, dataset=None, location=None):
        from google.cloud import bigquery
        self.bq = bigquery
        self.client = bigquery.Client(project=project)
        self.ds = f"{self.client.project}.{dataset or 'smart_human'}"
        self.location = location or "asia-south1"

    def _schema(self, cols):
        return [self.bq.SchemaField(n, t) for n, t in cols]

    def ensure(self):
        ds = self.bq.Dataset(self.ds)
        ds.location = self.location
        self.client.create_dataset(ds, exists_ok=True)
        for name, cols, cluster in [(table(s), NODE_SCHEMA, ["batch_id", "user_id", "path"]) for s in STAGES] + [
                ("library_entries", LIB_SCHEMA, ["file"]), ("batch_runs", RUN_SCHEMA, ["batch_id", "user_id"]),
                ("facts_ready", FACTS_SCHEMA, ["batch_id", "user_id"])]:
            t = self.bq.Table(f"{self.ds}.{name}", schema=self._schema(cols))
            if name != "library_entries":  # library rows are updated (deleted flag), so no time partition
                t.time_partitioning = self.bq.TimePartitioning(field="created_at")
            t.clustering_fields = cluster
            self.client.create_table(t, exists_ok=True)

    def _q(self, sql, params):
        P = []
        for k, v in params.items():
            if isinstance(v, list):
                P.append(self.bq.ArrayQueryParameter(k, "STRING", v))
            else:
                P.append(self.bq.ScalarQueryParameter(k, "INT64" if isinstance(v, int) else "STRING", v))
        return self.client.query(sql, job_config=self.bq.QueryJobConfig(query_parameters=P), location=self.location).result(page_size=200)  # rows hold up to 1 MiB each

    def clear(self, batch_id, stage, user_ids):
        """Drops rows a stage wrote earlier for these users in this batch, so a rerun never doubles them."""
        retry(lambda: self._q(f"DELETE FROM `{self.ds}.{table(stage)}` WHERE batch_id = @b AND user_id IN UNNEST(@u)",
                              dict(b=batch_id, u=list(user_ids))), f"clear {table(stage)}")

    def load(self, name, ndjson_path, cols):
        """One load job. A retry after a lost reply finds the same job by id instead of loading the rows twice."""
        if os.path.getsize(ndjson_path) == 0:
            return
        from google.api_core import exceptions as X
        cfg = self.bq.LoadJobConfig(schema=self._schema(cols), source_format="NEWLINE_DELIMITED_JSON", write_disposition="WRITE_APPEND")
        job_id = [f"sh_load_{uuid.uuid4().hex}"]

        def go():
            try:
                with open(ndjson_path, "rb") as fh:
                    job = self.client.load_table_from_file(fh, f"{self.ds}.{name}", job_config=cfg, location=self.location,
                                                           job_id=job_id[0])
            except X.Conflict:  # the job was created by an earlier attempt
                job = self.client.get_job(job_id[0], location=self.location)
            try:
                job.result()
            except Exception:
                try:
                    if job.done() and job.error_result:  # the job itself failed: a retry must start a new one
                        job_id[0] = f"sh_load_{uuid.uuid4().hex}"
                except Exception:  # noqa: BLE001
                    pass
                raise
        retry(go, f"load {name}")

    def write_stage(self, stage, ndjson_path):
        self.load(table(stage), ndjson_path, NODE_SCHEMA)

    def _latest_sql(self, before_rank, cols, facts_only):
        """Per user and path: the newest stage below before_rank, and within it the newest write."""
        only = (" AND (path IN UNNEST(@fe) OR EXISTS (SELECT 1 FROM UNNEST(@fd) d WHERE STARTS_WITH(path, d)))" if facts_only else "")
        parts = [f"SELECT user_id, path, part_no, content, blob_uri, deleted, sha256, created_at, {RANK[s]} AS r "
                 f"FROM `{self.ds}.{table(s)}` WHERE batch_id = @b AND user_id IN UNNEST(@u){only}" for s in STAGES if RANK[s] < before_rank]
        return ("WITH x AS (" + " UNION ALL ".join(parts) + "), y AS (SELECT * FROM x WHERE TRUE "
                "QUALIFY r = MAX(r) OVER (PARTITION BY user_id, path)), z AS (SELECT * FROM y WHERE TRUE "
                f"QUALIFY created_at = MAX(created_at) OVER (PARTITION BY user_id, path)) SELECT {cols} FROM z WHERE NOT deleted "
                "ORDER BY user_id, path, part_no")

    def iter_latest(self, batch_id, user_ids, before_rank, facts_only=False):
        """Every file the users have after the stages ranked below before_rank (only the facts contract's files if
        facts_only): rows (user_id, path, part_no, content, blob_uri) ordered by user, path and part."""
        sql = self._latest_sql(before_rank, "user_id, path, part_no, content, blob_uri", facts_only)
        params = dict(b=batch_id, u=list(user_ids), **(dict(fe=FACT_EXACT, fd=FACT_DIRS) if facts_only else {}))
        for row in self._q(sql, params):
            yield row["user_id"], row["path"], row["part_no"], row["content"], row["blob_uri"]

    def fact_shas(self, batch_id, user_ids, before_rank):
        """{user_id: {path: sha256}} of the users' facts contract files."""
        sql = self._latest_sql(before_rank, "user_id, path, sha256", True).replace("WHERE NOT deleted", "WHERE NOT deleted AND part_no = 0")
        out = {}
        for row in retry(lambda: list(self._q(sql, dict(b=batch_id, u=list(user_ids), fe=FACT_EXACT, fd=FACT_DIRS))), "read facts"):
            out.setdefault(row["user_id"], {})[row["path"]] = row["sha256"]
        return out

    def insert_rows(self, name, rows, ids, what=None):
        """Streams rows in (requests of at most 500 rows and about 8 MB); insert ids make a retried request a no-op."""
        from google.api_core import exceptions as X
        i = 0
        while i < len(rows):
            n, size = 0, 0
            while i + n < len(rows) and n < 500 and (n == 0 or size + len(json.dumps(rows[i + n])) < 8_000_000):
                size += len(json.dumps(rows[i + n]))
                n += 1
            chunk, cids = rows[i:i + n], ids[i:i + n]

            def go(chunk=chunk, cids=cids):
                try:
                    errs = self.client.insert_rows_json(f"{self.ds}.{name}", chunk, row_ids=cids)
                except X.NotFound as e:  # a table created moments ago can be briefly unknown to streaming
                    raise ConnectionError(str(e)) from e
                if errs:
                    raise RuntimeError(f"{name} rows rejected: {errs[:3]}")
            retry(go, what or f"write {name}")
            i += n

    def facts_users(self, batch_id):
        return retry(lambda: {r["user_id"] for r in self._q(f"SELECT DISTINCT user_id FROM `{self.ds}.facts_ready` WHERE batch_id = @b",
                                                            dict(b=batch_id))}, "read facts_ready")

    def iter_library(self):
        sql = f"SELECT file, seq, line FROM `{self.ds}.library_entries` WHERE NOT deleted ORDER BY file, seq"
        for row in self._q(sql, {}):
            yield row["file"], row["seq"], row["line"]

    def library_files(self):
        return retry(lambda: {r["file"] for r in self._q(f"SELECT DISTINCT file FROM `{self.ds}.library_entries` WHERE NOT deleted", {})},
                     "read library_entries")

    def seed_library(self, ndjson_path, files):
        """Loads whole files as they are (duplicates kept); earlier live lines of those files are marked deleted."""
        retry(lambda: self._q(f"UPDATE `{self.ds}.library_entries` SET deleted = TRUE, version = 'reseed', "
                              "updated_at = CURRENT_TIMESTAMP() WHERE file IN UNNEST(@f) AND NOT deleted", dict(f=sorted(files))),
              "reseed library_entries")
        self.load("library_entries", ndjson_path, LIB_SCHEMA)

    def apply_library_ops(self, ops_path):
        """One atomic MERGE: drops by (file, seq), adds at the end unless the same line is live. Retried on a concurrent
        update; running it twice changes nothing more (drops are flags, adds skip lines already live)."""
        stg = f"{self.ds}._library_ops_{uuid.uuid4().hex[:12]}"
        self.load(stg.split(".")[-1], ops_path, OPS_SCHEMA)
        sql = (f"MERGE `{self.ds}.library_entries` T USING ("
               f"SELECT * FROM `{stg}` WHERE op = 'delete' UNION ALL "
               f"SELECT * FROM `{stg}` S WHERE op = 'add' AND NOT EXISTS (SELECT 1 FROM `{self.ds}.library_entries` L "
               "WHERE L.file = S.file AND L.line = S.line AND NOT L.deleted)) S "
               "ON T.file = S.file AND T.seq = S.seq "
               "WHEN MATCHED AND S.op = 'delete' THEN UPDATE SET deleted = TRUE, version = S.version, updated_at = S.updated_at "
               "WHEN NOT MATCHED AND S.op = 'add' THEN INSERT (file, seq, line, deleted, version, updated_at) "
               "VALUES (S.file, S.seq, S.line, FALSE, S.version, S.updated_at)")
        try:
            retry(lambda: self._q(sql, {}), "merge library_entries")
        finally:
            try:
                self.client.delete_table(stg, not_found_ok=True)
            except Exception as e:  # noqa: BLE001  (a leftover staging table is harmless)
                print(f"warning  could not delete {stg}: {e}", file=sys.stderr)

    def insert_runs(self, runs):
        """Streams status rows into batch_runs (streaming, so frequent writes do not use up load-job quota)."""
        self.insert_rows("batch_runs", runs, [f"{r['batch_id']}|{r['user_id']}|{r['stage']}|{r['created_at']}" for r in runs], "write batch_runs")

    def latest_status(self, batch_id):
        """{(user_id, stage): status} of the newest batch_runs row per user and stage in this batch."""
        sql = (f"SELECT user_id, stage, status FROM `{self.ds}.batch_runs` WHERE batch_id = @b "
               "QUALIFY ROW_NUMBER() OVER (PARTITION BY user_id, stage ORDER BY created_at DESC) = 1")
        return retry(lambda: {(r["user_id"], r["stage"]): r["status"] for r in self._q(sql, dict(b=batch_id))}, "read batch_runs")


# ---------------------------------------------------------------- SQLite (same tables, for local runs and tests)
class SqliteStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)

    def ensure(self):
        with self.lock:
            for name, cols in [(table(s), NODE_SCHEMA) for s in STAGES] + [("library_entries", LIB_SCHEMA), ("batch_runs", RUN_SCHEMA),
                                                                        ("facts_ready", FACTS_SCHEMA)]:
                self.db.execute(f"CREATE TABLE IF NOT EXISTS {name} (" + ", ".join(n for n, _ in cols) + ")")
            self.db.commit()

    def clear(self, batch_id, stage, user_ids):
        with self.lock:
            self.db.execute(f"DELETE FROM {table(stage)} WHERE batch_id = ? AND user_id IN ({','.join('?' * len(user_ids))})",
                            [batch_id] + list(user_ids))
            self.db.commit()

    def _load(self, name, ndjson_path, cols):
        names = [n for n, _ in cols]
        with self.lock, open(ndjson_path) as fh:
            self.db.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(names))})",
                                ([json.loads(l).get(n) for n in names] for l in fh))
            self.db.commit()

    def write_stage(self, stage, ndjson_path):
        self._load(table(stage), ndjson_path, NODE_SCHEMA)

    def _latest(self, batch_id, user_ids, before_rank, cols, facts_only):
        q = ",".join("?" * len(user_ids))
        only, oargs = "", []
        if facts_only:
            only = (f" AND (path IN ({','.join('?' * len(FACT_EXACT))})" + "".join(" OR substr(path, 1, ?) = ?" for _ in FACT_DIRS) + ")")
            oargs = list(FACT_EXACT) + [v for d in FACT_DIRS for v in (len(d), d)]
        parts, args = [], []
        for s in STAGES:
            if RANK[s] < before_rank:
                parts.append(f"SELECT user_id, path, part_no, content, blob_uri, deleted, sha256, created_at, rowid AS rid, {RANK[s]} AS r "
                             f"FROM {table(s)} WHERE batch_id = ? AND user_id IN ({q}){only}")
                args += [batch_id] + list(user_ids) + oargs
        sql = ("WITH x AS (" + " UNION ALL ".join(parts) + "), "
               "y AS (SELECT *, MAX(r) OVER (PARTITION BY user_id, path) AS mr FROM x), "
               "z AS (SELECT *, MAX(created_at) OVER (PARTITION BY user_id, path) AS mc FROM y WHERE r = mr) "
               f"SELECT {cols} FROM z WHERE created_at = mc AND NOT deleted ORDER BY user_id, path, part_no")
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def iter_latest(self, batch_id, user_ids, before_rank, facts_only=False):
        yield from self._latest(batch_id, user_ids, before_rank, "user_id, path, part_no, content, blob_uri", facts_only)

    def fact_shas(self, batch_id, user_ids, before_rank):
        out = {}
        for u, path, part, sha in self._latest(batch_id, user_ids, before_rank, "user_id, path, part_no, sha256", True):
            if part == 0:
                out.setdefault(u, {})[path] = sha
        return out

    def insert_rows(self, name, rows, ids, what=None):
        cols = {"batch_runs": RUN_SCHEMA, "facts_ready": FACTS_SCHEMA}.get(name, NODE_SCHEMA)
        names = [n for n, _ in cols]
        with self.lock:
            self.db.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(names))})", ([r.get(n) for n in names] for r in rows))
            self.db.commit()

    def facts_users(self, batch_id):
        with self.lock:
            return {r[0] for r in self.db.execute("SELECT DISTINCT user_id FROM facts_ready WHERE batch_id = ?", [batch_id])}

    def iter_library(self):
        with self.lock:
            rows = self.db.execute("SELECT file, seq, line FROM library_entries WHERE NOT deleted ORDER BY file, seq").fetchall()
        yield from rows

    def library_files(self):
        with self.lock:
            return {r[0] for r in self.db.execute("SELECT DISTINCT file FROM library_entries WHERE NOT deleted")}

    def seed_library(self, ndjson_path, files):
        with self.lock:
            self.db.execute(f"UPDATE library_entries SET deleted = 1, version = 'reseed' WHERE file IN ({','.join('?' * len(files))}) "
                            "AND NOT deleted", sorted(files))
            self.db.commit()
        self._load("library_entries", ndjson_path, LIB_SCHEMA)

    def apply_library_ops(self, ops_path):
        with self.lock, open(ops_path) as fh:
            cur = self.db.cursor()
            for o in map(json.loads, fh):
                if o["op"] == "delete":
                    cur.execute("UPDATE library_entries SET deleted = 1, version = ?, updated_at = ? WHERE file = ? AND seq = ?",
                                (o["version"], o["updated_at"], o["file"], o["seq"]))
                elif not cur.execute("SELECT 1 FROM library_entries WHERE file = ? AND line = ? AND NOT deleted", (o["file"], o["line"])).fetchone():
                    cur.execute("INSERT INTO library_entries VALUES (?, ?, ?, 0, ?, ?)", (o["file"], o["seq"], o["line"], o["version"], o["updated_at"]))
            self.db.commit()

    def insert_runs(self, runs):
        self.insert_rows("batch_runs", runs, None)

    def latest_status(self, batch_id):
        sql = ("SELECT user_id, stage, status FROM (SELECT user_id, stage, status, ROW_NUMBER() OVER (PARTITION BY user_id, stage "
               "ORDER BY created_at DESC, rowid DESC) AS n FROM batch_runs WHERE batch_id = ?) WHERE n = 1")
        with self.lock:
            return {(u, s): st for u, s, st in self.db.execute(sql, [batch_id])}


# ---------------------------------------------------------------- from settings
def open_store(s):
    """The node store the settings name: BigQuery (backend bq) or SQLite (backend sqlite, local runs)."""
    from smart_human.config import BQ_DATASET, BQ_LOCATION
    if s.backend == "bq":
        return BigQueryStore(project=s.project or None, dataset=BQ_DATASET, location=BQ_LOCATION)
    return SqliteStore(s.sqlite)


def open_blobs(spec):
    """gs://bucket/prefix -> GCS; anything else is a local folder (local runs)."""
    import tempfile
    if spec.startswith("gs://"):
        b, _, p = spec[len("gs://"):].partition("/")
        return GcsBlobs(b, p or "smart-human")
    return LocalBlobs(spec or tempfile.gettempdir())
