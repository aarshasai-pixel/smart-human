"""The run's steps in the order of 00_SYSTEM §3.1 (BUILD_PLAN §7). Adding a step = one entry here."""
from smart_human.agent.steps.base import Step

STEPS = [
    Step(0, "start", "s00_start"),
    Step(1, "run_prep", "s01_run_prep"),
    Step(2, "area_discovery", "s02_area_discovery"),
    Step(3, "person", "s03_person", needs=("step 3 spec",)),
    Step(4, "checkers", "s04_checkers", needs=("checker ports",)),
    Step(5, "investigator", "s05_investigator", kind="llm", needs=("investigator interface spec", "prompts/investigator.md")),
    Step(6, "coverage", "stubs:coverage", built=False),
    Step(7, "dedupe", "stubs:dedupe", built=False),
    Step(8, "tier0", "stubs:tier0", built=False),
    Step(9, "auditor", "s09_auditor", kind="llm"),
    Step(10, "safety", "stubs:safety", built=False),
    Step(11, "review", "stubs:review", built=False),
    Step(12, "ordering", "stubs:ordering", built=False),
    Step(13, "writer", "s13_writer", kind="llm"),
    Step(14, "outbox", "stubs:outbox", built=False),
    Step(15, "close", "s15_close"),
]
CRITICAL = {0, 1}   # a failure here stops the run (nothing later can work without it)


def by_ref(ref):
    """A step by number or name."""
    for s in STEPS:
        if str(ref) in (str(s.n), s.name, s.key):
            return s
    raise KeyError(f"no step {ref!r}; steps: {', '.join(s.name for s in STEPS)}")


def handler(step):
    import importlib
    mod, _, fn = step.module.partition(":")
    m = importlib.import_module(f"smart_human.agent.steps.{mod}")
    return getattr(m, fn or "run")
