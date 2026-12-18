"""Every setting the service reads, in one place. Values come from the environment (the Dockerfile sets them per
environment); nothing else in the package reads os.environ for configuration.

    from smart_human.config import settings
    s = settings()          # read once per process, then cached
    s.require("facts")      # raises ConfigError naming every missing setting for that service

The README's settings table describes each one.
"""
import os
from dataclasses import asdict, dataclass, fields


class ConfigError(Exception):
    pass


def _env(name, default=""):
    v = os.environ.get(name)
    return default if v is None or v == "" else v


def _int(name, default):
    return int(_env(name, str(default)))


def _float(name, default):
    return float(_env(name, str(default)))


@dataclass(frozen=True)
class Settings:
    # which API this process serves
    service: str
    port: int
    env: str
    # Google Cloud projects
    project: str            # Firestore and Cloud Tasks
    bq_project: str         # BigQuery queries (raw SMS)
    vertex_project: str
    vertex_location: str
    model: str
    # where raw data is read from
    sms_table: str
    sms_start: str
    sms_end: str
    emails: str             # gs://... with {user_id}; empty: no email export
    unlocked: str           # gs://... with {user_id}; empty: no unlocked PDFs
    users_api: str
    run_url: str            # GoodScore Cloud Run functions, "{}" is the function name
    user_details_url: str
    loan_offers_url: str
    # where data is written
    backend: str            # bq | sqlite (local runs)
    bq_dataset: str
    bq_location: str
    sqlite: str
    blobs: str              # gs://bucket/prefix, or a folder for local runs
    profiles: str           # firestore | dir:<folder> | none
    profile_collection: str
    facts_runs: str         # Firestore collection of facts requests
    facts_runs_store: str   # firestore | file:<path> (local runs)
    work: str
    # hand-off from facts to profile
    enqueue: str            # tasks | http(s)://.../v1/profile | none
    tasks_queue: str
    profile_url: str
    profile_audience: str
    tasks_sa: str
    tasks_delay: float
    # auth inside the app (off on Cloud Run, where IAM checks callers)
    auth: str
    facts_audience: str
    facts_callers: str
    # limits
    parallel: int
    group: int
    flush_users: int
    stage_timeout: int
    facts_slots: int
    facts_poll: int
    facts_stale: int
    facts_attempts: int
    facts_max_users: int
    facts_workers: bool
    profile_workers: int
    profile_timeout: int
    # testing only
    llm_mock: str

    @classmethod
    def from_env(cls):
        profile_url = _env("SH_PROFILE_URL")
        return cls(
            service=_env("SH_SERVICE", "profile"),
            port=_int("PORT", 8080),
            env=_env("SH_ENV", "local"),
            project=_env("GOOGLE_CLOUD_PROJECT"),
            bq_project=_env("BQ_PROJECT", "goodscore-stage"),
            vertex_project=_env("SH_VERTEX_PROJECT", "goodscore-stage"),
            vertex_location=_env("SH_VERTEX_LOCATION", "global"),
            model=_env("SH_MODEL", "gemini-3.1-flash-lite"),
            sms_table=_env("SH_SMS_TABLE"),
            sms_start=_env("SH_SMS_START", "2026-04-01 00:00:00"),
            sms_end=_env("SH_SMS_END", "2026-10-01 00:00:00"),
            emails=_env("SH_EMAILS"),
            unlocked=_env("SH_UNLOCKED"),
            users_api=_env("SH_USERS_API", "https://goodscore-zn6mbtczxq-el.a.run.app/users/"),
            run_url=_env("SH_RUN_URL", "https://{}-zn6mbtczxq-el.a.run.app/"),
            user_details_url=_env("SH_USER_DETAILS_URL", "https://getuserdetailsbyphone-zn6mbtczxq-el.a.run.app/"),
            loan_offers_url=_env("SH_LOAN_OFFERS_URL", "https://personal-loan.goodscore.io/loan/offers/get"),
            backend=_env("SH_BACKEND", "bq"),
            bq_dataset=_env("SH_BQ_DATASET", "smart_human"),
            bq_location=_env("SH_BQ_LOCATION", "asia-south1"),
            sqlite=_env("SH_SQLITE", "smart_human.db"),
            blobs=_env("SH_BLOBS"),
            profiles=_env("SH_PROFILES", "firestore"),
            profile_collection=_env("SH_PROFILE_COLLECTION", "smartHumanProfiles"),
            facts_runs=_env("SH_FACTS_RUNS", "smartHumanFactsRuns"),
            facts_runs_store=_env("SH_FACTS_RUNS_STORE", "firestore"),
            work=_env("SH_WORK", "/tmp"),
            enqueue=_env("SH_ENQUEUE", "tasks"),
            tasks_queue=_env("SH_TASKS_QUEUE"),
            profile_url=profile_url,
            profile_audience=_env("SH_PROFILE_AUDIENCE", profile_url),
            tasks_sa=_env("SH_TASKS_SA"),
            tasks_delay=_float("SH_TASKS_DELAY", 0),
            auth=_env("SH_AUTH", "oidc"),
            facts_audience=_env("SH_FACTS_AUDIENCE"),
            facts_callers=_env("SH_FACTS_CALLERS"),
            parallel=_int("SH_PARALLEL", 2),
            group=_int("SH_GROUP", 4),
            flush_users=_int("SH_FLUSH_USERS", 50),
            stage_timeout=_int("SH_STAGE_TIMEOUT", 7200),
            facts_slots=_int("SH_FACTS_SLOTS", 1),
            facts_poll=_int("SH_FACTS_POLL", 10),
            facts_stale=_int("SH_FACTS_STALE", 600),
            facts_attempts=_int("SH_FACTS_ATTEMPTS", 3),
            facts_max_users=_int("SH_FACTS_MAX_USERS", 1000),
            facts_workers=_env("SH_FACTS_WORKERS", "on") != "off",
            profile_workers=_int("SH_PROFILE_WORKERS", 2),
            profile_timeout=_int("SH_PROFILE_TIMEOUT", 1800),
            llm_mock=_env("SH_LLM_MOCK"),
        )

    def missing(self, service):
        """The settings that service cannot start without, by environment variable name."""
        need = {}
        if service == "facts":
            need.update(GOOGLE_CLOUD_PROJECT=self.project, BQ_PROJECT=self.bq_project, SH_SMS_TABLE=self.sms_table,
                        SH_VERTEX_PROJECT=self.vertex_project)
            if self.enqueue == "tasks":
                need.update(SH_TASKS_QUEUE=self.tasks_queue, SH_PROFILE_URL=self.profile_url, SH_TASKS_SA=self.tasks_sa)
            if self.auth != "none":
                need.update(SH_FACTS_AUDIENCE=self.facts_audience, SH_FACTS_CALLERS=self.facts_callers)
        elif service == "profile":
            need.update(GOOGLE_CLOUD_PROJECT=self.project)
            if self.auth != "none":
                need.update(SH_TASKS_SA=self.tasks_sa, SH_PROFILE_AUDIENCE=self.profile_audience)
        else:
            return ["SH_SERVICE (facts or profile)"]
        out = [k for k, v in need.items() if not v]
        if self.backend == "bq" and not self.blobs.startswith("gs://"):
            out.append("SH_BLOBS (gs://bucket/prefix)")
        return out

    def require(self, service):
        miss = self.missing(service)
        if miss:
            raise ConfigError(f"{service} service: missing settings: " + ", ".join(miss))
        return self

    def as_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


_cached = []


def settings():
    if not _cached:
        _cached.append(Settings.from_env())
    return _cached[0]
