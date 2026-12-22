"""The orchestrator (BUILD_PLAN §6; 00_SYSTEM §3). No spec of its own: built from 00_SYSTEM.

    run = run_user("TEST01", "facts_v1:/path", cfg)

1. take the user lock (A9) and create the Run (or reload it with resume_run_id + from_step)
2. run each step with ctx in order; a StepError (or a bug in a non-critical step) is recorded and the run continues;
   a HardFail, or any failure in a critical step (start, run prep), stops the run and lands in didnt_finish
3. the fix loop and coverage loop hook in here once steps 6–10 exist (loop_hooks)
4. close always runs (A8); the lock is always released
Each step's status, note and seconds go into run.steps; the run record is saved after every step.
"""
import os
import time
import traceback
from datetime import datetime, timezone

from smart_human.agent.context import RunContext
from smart_human.agent.core.assets import Assets
from smart_human.agent.core.errors import HardFail, StepError
from smart_human.agent.core.lock import open_lock
from smart_human.agent.core.memory import open_memory
from smart_human.agent.core.store import open_store
from smart_human.agent.llm import open_provider
from smart_human.agent.model.objects import Run
from smart_human.agent.sources import open_source
from smart_human.agent.steps import registry
from smart_human.agent.tools import build_registry


def new_run_id(now):
    return "r" + now.strftime("%Y%m%dT%H%M%S")


def make_context(user_id, source_spec, cfg, run=None, llm=None, counters=None):
    now = datetime.now(timezone.utc)
    run = run or Run(run_id=new_run_id(now), user_id=user_id, started_at=now.isoformat(timespec="seconds"), source=source_spec.split(":", 1)[0])
    src = open_source(source_spec, user_id)
    ctx = RunContext(run, cfg, src, open_store(cfg.runs), open_store(cfg.shared), open_memory(cfg.memory, user_id),
                     tools=build_registry(), llm=llm if llm is not None else open_provider(cfg), assets=Assets(cfg.assets_dir or None),
                     counter_state=counters)
    return ctx


def _record(ctx, step, status, note="", secs=0.0, extra=None):
    ctx.run.steps = [s for s in ctx.run.steps if s["step"] != step.name]
    ctx.run.steps.append(dict(step=step.name, n=step.n, status=status, note=str(note)[:500], secs=round(secs, 2), **(extra or {})))
    ctx.save_run()


def run_step(ctx, step):
    ctx.trace.step = step.name
    t0 = time.time()
    try:
        out = registry.handler(step)(ctx) or {}
        _record(ctx, step, out.get("status", "done"), out.get("note") or out.get("report") or "", time.time() - t0,
                {k: v for k, v in out.items() if k not in ("status", "note", "report") and isinstance(v, (int, float, str))})
        return out
    except HardFail:
        _record(ctx, step, "hard_fail", traceback.format_exc(limit=1).strip().splitlines()[-1], time.time() - t0)
        raise
    except StepError as e:
        _record(ctx, step, "error", str(e), time.time() - t0)
        ctx.trace.event(tool=f"step:{step.name}", error=str(e))
        if step.n in registry.CRITICAL:
            raise HardFail(f"{step.name}: {e}")
        return None
    except Exception as e:  # a bug in a step: recorded; the run goes on unless the step is critical
        note = f"{type(e).__name__}: {e}"
        _record(ctx, step, "error", note, time.time() - t0)
        ctx.trace.event(tool=f"step:{step.name}", error=note, tb=traceback.format_exc(limit=5)[-1500:])
        if step.n in registry.CRITICAL:
            raise HardFail(f"{step.name}: {note}")
        return None


def loop_hooks(ctx, step):
    """The fix loop (after 8–10) and the coverage loop (step 6) re-enter the investigator here once those steps are built."""
    return None


def run_user(user_id, source_spec, cfg, llm=None, from_step=None, resume_run_id=None, only=None, close=True):
    """Run the deep run for one user. Returns the RunContext (ctx.run is the Run record).
    close=False leaves the run open (no close step): the trigger builds a context this way and agent-platform runs the
    rest, ending with insight_close."""
    run, counters = None, None
    if resume_run_id:
        rec = open_store(cfg.runs).get_json(f"{user_id}/{resume_run_id}/run.json")
        if not rec:
            raise HardFail(f"no run {resume_run_id} for {user_id}")
        counters = rec.pop("counters", None)
        run = Run.from_dict(rec)
        run.status, run.ended_at = "running", ""
    ctx = make_context(user_id, source_spec, cfg, run=run, llm=llm, counters=counters)
    if ctx.source.is_fixture is False and not cfg.allow_real_users and ctx.llm is not None and getattr(ctx.llm, "name", "") != "mock":
        ctx.trace.event(tool="orchestrator", note="real user with a real LLM and allow_real_users off: LLM steps will refuse (privacy guard)")
    lock_dir = cfg.runs if "://" not in cfg.runs else os.path.join(cfg.work, "locks")
    lock = open_lock(cfg.lock, os.path.join(lock_dir, "_locks"))
    lock.acquire(user_id, ctx.run.run_id)
    start = registry.by_ref(from_step).n if from_step is not None else 0
    try:
        ctx.save_run()
        for step in registry.STEPS:
            if step.name == "close" or step.n < start or (only and step.n not in only):
                continue
            lock.check(user_id, ctx.run.run_id)
            run_step(ctx, step)
            loop_hooks(ctx, step)
    except HardFail as e:
        ctx.run.status = "failed"
        ctx.run.didnt_finish.append(dict(item="run", reason=str(e)))
        ctx.trace.event(tool="orchestrator", error=f"hard fail: {e}")
    finally:
        try:
            if close or ctx.run.status == "failed":
                run_step(ctx, registry.by_ref("close"))
        finally:
            ctx.save_run()
            lock.release(user_id, ctx.run.run_id)
    return ctx
