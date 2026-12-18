"""The service's settings, in three kinds kept apart:

  1. Environment variables: only what the deployment decides, never a tuning value.
       APP_ENV       local | staging | prod: which config file below is read (required in the image)
       APP_SERVICE   facts | profile: which API this process serves
       PORT          the HTTP port (Cloud Run sets it)
       APP_CONFIG    optional: read this TOML file instead of config/<APP_ENV>.toml (local runs and tests)
  2. Config files, one per environment, in this folder (local.toml, staging.toml, prod.toml): resource names
     and tuning. They are checked in, so a change to them is reviewed like code. Nothing secret goes in them.
  3. Secrets: none today. Google APIs (BigQuery, GCS, Firestore, Cloud Tasks, Vertex AI) use the service
     account the service runs as, and the GoodScore app APIs take no token. A secret added later is read from
     an environment variable that Cloud Run fills from Secret Manager (--set-secrets), and is declared in
     SECRETS below; it never goes in a config file or the image.

Values that are the same in every environment are constants (below, or next to the code that uses them),
not settings.

    from smart_human.config import settings
    s = settings()          # read once per process, then cached
    s.missing("facts")      # what that service cannot start without
"""
import os
import tomllib
from dataclasses import asdict, dataclass, fields
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
ENVS = ("local", "staging", "prod")
SERVICES = ("facts", "profile")

# Secrets the service reads: {attribute: environment variable}. Empty: the service needs none (see above).
SECRETS = {}


class ConfigError(Exception):
    pass


# ------------------------------------------------------------------------------------------------ constants
# Same in every environment. Change them in code, with review.
BQ_DATASET = "smart_human"                     # node tables, library_entries, batch_runs, facts_ready
BQ_LOCATION = "asia-south1"
PROFILE_COLLECTION = "smartHumanProfiles"      # Firestore: one document per user's profile
FACTS_REQUESTS_COLLECTION = "smartHumanFactsRuns"  # Firestore: one document per facts request
VERTEX_LOCATION = "global"
WORK = "/scratch"                              # scratch space in the image (local runs set local.work)
TASK_DELAY_S = 5                               # the queue waits this long before the first profile call
STAGE_TIMEOUT_S = 7200                         # one node for one user, at most
PROFILE_TIMEOUT_S = 1800                       # one profile node, at most (the Cloud Run request limit)
FACTS_POLL_S = 10                              # an idle facts worker looks for queued requests this often
FACTS_STALE_S = 600                            # a request whose worker stopped heartbeating this long is taken over
FACTS_ATTEMPTS = 3                             # a failing facts request is tried this many times
FACTS_MAX_USERS = 1000                         # users in one facts request, at most


# ------------------------------------------------------------------------------------------------ config file
# section -> {key: (attribute, type, default)}. A key not listed here is an error, so a typo cannot pass unnoticed.
SCHEMA = {
    "gcp": {"project": ("project", str, "")},
    "sources": {
        "sms_table": ("sms_table", str, ""),
        "sms_start": ("sms_start", str, "2026-04-01 00:00:00"),
        "sms_end": ("sms_end", str, "2026-10-01 00:00:00"),
        "emails": ("emails", str, ""),
        "unlocked": ("unlocked", str, ""),
    },
    "storage": {"blobs": ("blobs", str, "")},
    "profile_queue": {
        "queue": ("tasks_queue", str, ""),
        "profile_url": ("profile_url", str, ""),
        "service_account": ("tasks_sa", str, ""),
    },
    "llm": {"model": ("model", str, "gemini-3.1-flash-lite")},
    "facts": {
        "parallel": ("parallel", int, 2),
        "group": ("group", int, 4),
        "flush_users": ("flush_users", int, 50),
        "slots": ("facts_slots", int, 1),
    },
    "profile": {"workers": ("profile_workers", int, 2)},
    # local runs only: stand-ins for the Google services
    "local": {
        "store": ("store", str, "bigquery"),             # bigquery | sqlite:<file>
        "profiles": ("profiles", str, "firestore"),      # firestore | dir:<folder>
        "requests": ("facts_runs_store", str, "firestore"),  # firestore | file:<json file>
        "handoff": ("enqueue", str, "tasks"),            # tasks | http(s)://.../v1/profile | none
        "work": ("work", str, WORK),
        "llm_mock": ("llm_mock", str, ""),               # a JSON file of canned LLM answers (tests)
    },
}


@dataclass(frozen=True)
class Settings:
    env: str
    service: str
    port: int
    project: str
    sms_table: str
    sms_start: str
    sms_end: str
    emails: str
    unlocked: str
    blobs: str
    tasks_queue: str
    profile_url: str
    tasks_sa: str
    model: str
    parallel: int
    group: int
    flush_users: int
    facts_slots: int
    profile_workers: int
    store: str
    profiles: str
    facts_runs_store: str
    enqueue: str
    work: str
    llm_mock: str

    # derived
    @property
    def backend(self):
        return "bq" if self.store == "bigquery" else "sqlite"

    @property
    def sqlite(self):
        return self.store[len("sqlite:"):] if self.store.startswith("sqlite:") else ""

    @property
    def profile_audience(self):
        """The audience of the token the queue attaches: the profile service's URL without its path."""
        u = urlsplit(self.profile_url)
        return f"{u.scheme}://{u.netloc}" if u.netloc else ""

    @classmethod
    def load(cls, env=None, path=None):
        env = env or os.environ.get("APP_ENV") or "local"
        if env not in ENVS:
            raise ConfigError(f"APP_ENV={env!r}: one of {', '.join(ENVS)}")
        path = path or os.environ.get("APP_CONFIG") or os.path.join(HERE, f"{env}.toml")
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        vals = {}
        for section, keys in SCHEMA.items():
            given = data.pop(section, {})
            if section == "local" and given and env != "local":
                raise ConfigError(f"{path}: [local] is for local runs only (APP_ENV={env})")
            for k, v in given.items():
                if k not in keys:
                    raise ConfigError(f"{path}: unknown setting {section}.{k}")
            for k, (attr, typ, default) in keys.items():
                v = given.get(k, default)
                if not isinstance(v, typ):
                    raise ConfigError(f"{path}: {section}.{k} must be {typ.__name__}")
                vals[attr] = v
        if data:
            raise ConfigError(f"{path}: unknown section(s) {', '.join(sorted(data))}")
        return cls(env=env, service=os.environ.get("APP_SERVICE") or "profile", port=int(os.environ.get("PORT") or 8080),
                   **vals)

    def missing(self, service):
        """What that service cannot start without, as 'section.key' names of the config file."""
        if service not in SERVICES:
            return ["APP_SERVICE (facts or profile)"]
        if "APP_ENV" not in os.environ:
            return ["APP_ENV (staging or prod)"]
        need = {"gcp.project": self.project}
        if service == "facts":
            need["sources.sms_table"] = self.sms_table
            if self.enqueue == "tasks":
                need.update({"profile_queue.queue": self.tasks_queue, "profile_queue.profile_url": self.profile_url,
                             "profile_queue.service_account": self.tasks_sa})
        out = [k for k, v in need.items() if not v]
        if self.backend == "bq" and not self.blobs.startswith("gs://"):
            out.append("storage.blobs (gs://bucket/prefix)")
        return out

    def as_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


_cached = []


def settings():
    if not _cached:
        _cached.append(Settings.load())
    return _cached[0]
