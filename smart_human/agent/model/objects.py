"""The shared data objects of 00_SYSTEM_v1.md §5. Field names are the contract: change them only by changing that doc.

Every object is a plain dataclass with to_dict() / from_dict(), so it round-trips through the run store as JSON.
Additions over §5, from the closed tool specs: Finding.subject and Finding.kind (T6 K2, K4); Run.placeholders,
Run.missing_sources, Run.source_freshness, Run.steps (run prep, orchestrator).
"""
from dataclasses import asdict, dataclass, field, fields

CLAIM_TYPES = ("data", "knowledge", "derived")
STRENGTHS = ("is", "likely")
PERSONS = ("holder", "family", "unknown")
DEPTHS = ("D1", "D2", "D3", "D4")
FINDING_STATUSES = ("draft", "proposed", "passed", "fixed", "held", "removed", "sent")
END_STATUSES = ("held", "removed", "sent")  # A8: a finding ends the run in one of these, or on didnt_finish


class _Obj:
    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})


@dataclass
class Run(_Obj):
    """§5.2."""
    run_id: str
    user_id: str
    mode: str = "deep"                 # deep | daily
    started_at: str = ""
    data_cutoff: str = ""              # newest data the run may see (YYYY-MM-DD)
    send_date: str = ""
    watermark_from: str = ""           # daily only
    limits: dict = field(default_factory=dict)
    status: str = "running"            # running | done | failed
    didnt_finish: list = field(default_factory=list)   # {item, reason}
    # added by run prep and the orchestrator
    source: str = ""
    source_freshness: list = field(default_factory=list)
    missing_sources: list = field(default_factory=list)
    placeholders: list = field(default_factory=list)
    steps: list = field(default_factory=list)          # {step, status, note, secs}
    ended_at: str = ""


@dataclass
class StateLine(_Obj):
    text: str
    source: str
    as_of: str
    section: str = ""


@dataclass
class CurrentState(_Obj):
    """§5.3: lines with source and as-of; built by run prep."""
    lines: list = field(default_factory=list)          # StateLine dicts
    built_by: str = "run prep"


@dataclass
class AreaEntry(_Obj):
    """§5.4 plus W2-02 §10."""
    area: str
    status: str = "no_data"            # has_signal | promo_only | partial | no_data
    evidence_count: int = 0
    amount_count: int = 0
    fact_vs_offer: dict = field(default_factory=dict)
    date_range: list = field(default_factory=list)
    senders: list = field(default_factory=list)
    sample_ids: list = field(default_factory=list)
    required_sources: list = field(default_factory=list)
    in_profile: bool = False
    profile_facts: list = field(default_factory=list)
    search_words: list = field(default_factory=list)
    person_tags: dict = field(default_factory=dict)
    checker_findings: list = field(default_factory=list)
    derived: bool = False
    extra: dict = field(default_factory=dict)          # unmapped: label_gap, money_no_payee


@dataclass
class Claim(_Obj):
    """§5.5."""
    text: str
    type: str
    support: list = field(default_factory=list)
    numbers: list = field(default_factory=list)        # optional {value, source}
    as_of: str = ""
    strength: str = "is"


@dataclass
class Question(_Obj):
    """§5.7."""
    question_id: str = ""
    text: str = ""
    why: str = ""
    answers_expected: list = field(default_factory=list)
    asked_at: str = ""
    answer_id: str = ""


@dataclass
class Finding(_Obj):
    """§5.6 plus subject and kind (T6)."""
    finding_id: str = ""
    insight_key: str = ""
    area: str = ""
    subject: str = "general"
    kind: str = ""
    person: str = "unknown"
    depth: str = "D1"
    title: str = ""
    claims: list = field(default_factory=list)         # Claim dicts
    money_at_stake: dict = field(default_factory=dict)  # {value, unit, period, source: calc:...}
    deadline: dict = field(default_factory=dict)        # {date, what, source}
    action: dict = field(default_factory=dict)          # {text, cites[]}
    questions: list = field(default_factory=list)       # Question dicts
    produced_by: dict = field(default_factory=dict)     # {checker | phase | procedure}
    related: list = field(default_factory=list)
    verification: dict = field(default_factory=dict)
    status: str = "proposed"
    status_reason: str = ""
    warnings: list = field(default_factory=list)


@dataclass
class FollowUp(_Obj):
    """§5.8."""
    followup_id: str
    finding_id: str
    check: str
    trigger: str
    status: str = "waiting"


@dataclass
class TraceEvent(_Obj):
    """§5.9."""
    run_id: str
    step: str
    tool: str = ""
    input_hash: str = ""
    output_ids: list = field(default_factory=list)
    tokens: int = 0
    cost: float = 0.0
    duration: float = 0.0
    error: str = ""
    at: str = ""
    seq: int = 0
    detail: dict = field(default_factory=dict)
