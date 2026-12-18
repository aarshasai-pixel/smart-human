"""Runs a piece of work in its own process: a node for one user, the raw-data collection, or a whole facts job.

Why a process and not a thread: a node can run for a long time and hold a lot of memory, and it starts tools of its
own (pdftotext). Its own process (and process group) lets the caller stop it after a timeout, kill everything it
started, and get all its memory back. The work is an ordinary function; the child is started with `spawn`, so it
imports the package fresh and shares nothing with the server.

    status, secs, last, error = run_node("n3_clean", ctx, ws, timeout=7200, log_name=".n3_clean.log")
"""
import multiprocessing
import os
import signal
import sys
import time
import traceback

from smart_human.pipeline.context import NodeContext, NodeError

_SPAWN = multiprocessing.get_context("spawn")
_LIVE = set()  # process groups of the children this process started and has not seen end


def _stop_children(signum, _frame):
    """SIGTERM in a child: kill the children it started (each in its own process group), then exit."""
    for pid in list(_LIVE):
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    os._exit(128 + signum)


def _child(target, args, cwd, log_path):
    """In the child: own process group, output to the log file, then the work. Exit code 0 ok, 1 failed."""
    os.setsid()
    signal.signal(signal.SIGTERM, _stop_children)  # being stopped stops what this process started, too
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    os.close(fd)
    sys.stdout = os.fdopen(1, "w", buffering=1, encoding="utf-8", errors="replace", closefd=False)
    sys.stderr = os.fdopen(2, "w", buffering=1, encoding="utf-8", errors="replace", closefd=False)
    if cwd:
        os.chdir(cwd)
    code = 0
    try:
        target(*args)
    except NodeError as e:
        print(str(e), file=sys.stderr)
        code = 1
    except SystemExit as e:
        if e.code not in (None, 0):
            if not isinstance(e.code, int):
                print(e.code, file=sys.stderr)
            code = e.code if isinstance(e.code, int) else 1
    except BaseException:  # noqa: BLE001
        traceback.print_exc()
        code = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def run_isolated(target, args, log_path, cwd=None, timeout=None, tick=None, tick_every=60):
    """Runs target(*args) in a child process. Returns (exit code, timed_out). tick() is called every tick_every
    seconds while it runs; if it returns False the child is killed (another worker took the job over)."""
    p = _SPAWN.Process(target=_child, args=(target, args, cwd, log_path), daemon=False)
    p.start()
    _LIVE.add(p.pid)
    try:
        return _watch(p, timeout, tick, tick_every)
    finally:
        _LIVE.discard(p.pid)


def _watch(p, timeout, tick, tick_every):
    t0, last_tick, killed = time.time(), time.time(), False
    timed_out = False
    while True:
        p.join(timeout=1)
        if p.exitcode is not None:
            break
        now = time.time()
        if timeout and now - t0 > timeout:
            timed_out = killed = True
        elif tick and now - last_tick >= tick_every:
            last_tick = now
            try:
                if tick() is False:
                    killed = True
            except Exception:  # noqa: BLE001  (a missed heartbeat is not fatal; the next one may succeed)
                traceback.print_exc()
        if killed:
            _kill(p)
            break
    return (p.exitcode if not killed else -9), timed_out


def _kill(p):
    """SIGTERM to the child's process group (the child then kills the children it started), SIGKILL after 10 s."""
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, None)):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            break
        p.join(wait)
        if p.exitcode is not None:
            break


def summarize(log_path, code, timed_out, timeout, secs):
    """(status 'ok' or 'failed', seconds, last output line, error or None) from a finished run's log."""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as fh:
            lines = [l for l in fh.read().splitlines() if l.strip()]
    except FileNotFoundError:
        lines = []
    if timed_out:
        return "failed", secs, f"timed out after {timeout}s", f"timed out after {timeout}s\n" + "\n".join(lines[-3:])
    if code:
        return "failed", secs, (lines[-1:] or [""])[0], "\n".join(lines[-3:])
    return "ok", secs, (lines[-1:] or [""])[0], None


def _run_node(stage, ctx_dict, settings_dict):
    from smart_human.config import VERTEX_LOCATION, Settings
    from smart_human.llm import client as llm
    from smart_human.pipeline.registry import node_function
    s = Settings.from_dict(settings_dict)
    ctx = NodeContext(**ctx_dict)
    llm.configure(model=s.model, max_usd=ctx.max_usd, vertex_project=s.project, vertex_location=VERTEX_LOCATION,
                  mock=s.llm_mock)
    node_function(stage)(ctx)


def run_node(stage, ctx, ws, timeout, log_name, settings=None):
    """Runs one node for one user in the scratch folder ws. Returns (status, seconds, last line, error)."""
    from smart_human.config import settings as current
    s = settings or current()
    log_path = os.path.join(ws, log_name)
    t0 = time.time()
    try:
        code, timed_out = run_isolated(_run_node, (stage, ctx.as_dict(), s.as_dict()), log_path, cwd=ws, timeout=timeout)
    except Exception as e:  # noqa: BLE001  (could not start the process)
        with open(log_path, "w") as fh:
            fh.write(repr(e) + "\n")
        code, timed_out = -1, False
    return summarize(log_path, code, timed_out, timeout, round(time.time() - t0, 1))
