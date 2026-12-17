"""Node-level run logging.

Every run writes, under <run_dir>/logs/:
  run.jsonl          one line per node: status, duration, LLM calls, tokens, cost
  nodes/<NODE>.jsonl every step a node took, in order (start, events, decisions, warnings, end)
  llm/<NODE>_<tag>_<n>.json  every LLM call in full (written by lib.llm)
  decisions.jsonl    every keep / drop / change, across nodes, with the reason
  RUN_LOG.md         the readable summary: per node, input → what it did → output, decisions, LLM cost, time, problems
Secrets are never logged. User data stays under runs/ (git-ignored).
"""
import json, os, time
from datetime import datetime

_CURRENT = {"log": None}


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class RunLog:
    def __init__(self, run_dir, title):
        self.dir = os.path.join(run_dir, "logs")
        for d in ("nodes", "llm"):
            os.makedirs(os.path.join(self.dir, d), exist_ok=True)
        self.title, self.started, self.nodes = title, now(), []
        self.node_name = None
        self.cur = None
        _CURRENT["log"] = self

    # ---- node lifecycle
    def node(self, name, what, inputs):
        return _Node(self, name, what, inputs)

    def _write(self, fname, rec):
        with open(os.path.join(self.dir, fname), "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    def finish(self, summary=None):
        lines = [f"# Run log: {self.title}", "", f"Started {self.started} · finished {now()}", ""]
        tot_cost = sum(n["llm_cost_usd"] for n in self.nodes)
        tot_calls = sum(n["llm_calls"] for n in self.nodes)
        lines += [f"**Nodes:** {len(self.nodes)} · **LLM calls:** {tot_calls} · **cost:** ${tot_cost:.3f} · "
                  f"**time:** {sum(n['seconds'] for n in self.nodes):.0f}s", ""]
        if summary:
            lines += [summary, ""]
        lines += ["| Node | Status | Time | LLM calls | Tokens in/out | Cost | Problems |", "|---|---|---|---|---|---|---|"]
        for n in self.nodes:
            lines.append(f"| {n['node']} | {n['status']} | {n['seconds']:.1f}s | {n['llm_calls']} | "
                         f"{n['tokens_in']:,}/{n['tokens_out']:,} | ${n['llm_cost_usd']:.3f} | {len(n['problems'])} |")
        for n in self.nodes:
            lines += ["", f"## {n['node']}: {n['what']}", "",
                      f"- **Input:** {n['inputs']}", f"- **Output:** {n['outputs']}",
                      f"- **Status:** {n['status']} · {n['seconds']:.1f}s · LLM {n['llm_calls']} calls, ${n['llm_cost_usd']:.3f}"]
            if n["steps"]:
                lines.append("- **What it did:**")
                lines += [f"  - {s}" for s in n["steps"][:40]]
                if len(n["steps"]) > 40:
                    lines.append(f"  - … {len(n['steps']) - 40} more in nodes/{n['node']}.jsonl")
            if n["decisions"]:
                lines.append(f"- **Decisions:** {len(n['decisions'])} (all in decisions.jsonl)")
                lines += [f"  - {d}" for d in n["decisions"][:15]]
            if n["problems"]:
                lines.append("- **Problems:**")
                lines += [f"  - {p}" for p in n["problems"][:20]]
        open(os.path.join(self.dir, "RUN_LOG.md"), "w").write("\n".join(lines) + "\n")
        return tot_cost


class _Node:
    def __init__(self, log, name, what, inputs):
        self.log, self.rec = log, dict(node=name, what=what, inputs=inputs, outputs="", status="running", seconds=0.0,
                                       llm_calls=0, tokens_in=0, tokens_out=0, llm_cost_usd=0.0,
                                       steps=[], decisions=[], problems=[])

    def __enter__(self):
        self.t0 = time.time()
        self.log.node_name = self.rec["node"]
        self.log.cur = self
        self._ev("start", what=self.rec["what"], inputs=self.rec["inputs"])
        return self

    def _ev(self, kind, **kv):
        self.log._write(f"nodes/{self.rec['node']}.jsonl", dict(at=now(), kind=kind, **kv))

    def step(self, text, **kv):
        self.rec["steps"].append(text)
        self._ev("step", text=text, **kv)

    def decide(self, item, decision, why, **kv):
        self.rec["decisions"].append(f"{item}: {decision} ({why})")
        rec = dict(at=now(), node=self.rec["node"], item=item, decision=decision, why=why, **kv)
        self.log._write("decisions.jsonl", rec)
        self._ev("decision", item=item, decision=decision, why=why, **kv)

    def problem(self, text, **kv):
        self.rec["problems"].append(text)
        self._ev("problem", text=text, **kv)

    def llm_used(self, tin, tout, cost):
        self.rec["llm_calls"] += 1
        self.rec["tokens_in"] += tin
        self.rec["tokens_out"] += tout
        self.rec["llm_cost_usd"] += cost

    def done(self, outputs):
        self.rec["outputs"] = outputs

    def __exit__(self, et, ev, tb):
        self.rec["seconds"] = time.time() - self.t0
        self.rec["status"] = "ok" if et is None else f"failed: {et.__name__}: {ev}"
        self._ev("end", status=self.rec["status"], outputs=self.rec["outputs"], seconds=round(self.rec["seconds"], 2))
        self.log._write("run.jsonl", {k: v for k, v in self.rec.items() if k not in ("steps", "decisions")})
        self.log.nodes.append(self.rec)
        self.log.node_name = None
        self.log.cur = None
        return False


def current():
    return _CURRENT.get("log")
