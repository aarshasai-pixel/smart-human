"""One command for the smart-human profile pipeline, N1 -> N9 (reference implementation, 1 Dec 2026).

Usage (from the repository root):
  python3 smart-human/run_user_v2.py <uid> --as-of YYYY-MM-DD [--out runs/smart-human/v2]
         [--sheet <xlsx> --emails <eml_dir> --unlocked <dir> --received YYYY-MM-DD]   # import a new export first (N1 readers)
         [--llm --max-usd 5]                                                         # also run the paid LLM steps
         [--from n5_ledger] [--only n9_build_profile]
Steps (order matters; each step reads only earlier outputs):
  n1_ingest -> n3_clean -> n3_identity -> n4_label -> [n4_loop -> n4_label] -> n6_docs -> n6_statements -> [n6_extract] -> n5_ledger
  -> n8_bureau -> n7_counterparties [--llm] -> n8_loans -> n9_build_profile
N6 runs before N5 (statements make ledger rows proven); N8's bureau part runs before N7 (lenders and EMIs); the loan dossier
after N7 (repayments). LLM steps run only with --llm and stop at --max-usd each; without it, cached answers are reused.
Writes <out>/<uid>/run_manifest_v2.json and RUN_REPORT_v2.md (status, seconds, last output line per step); every node also
writes its own log in its folder.
"""
import argparse, json, os, subprocess, sys, time
from datetime import datetime

ap = argparse.ArgumentParser()
ap.add_argument("uid")
ap.add_argument("--as-of", required=True)
ap.add_argument("--out", default="runs/smart-human/v2")
ap.add_argument("--data-root", default="data/smart-human/users")
ap.add_argument("--sheet")
ap.add_argument("--emails")
ap.add_argument("--unlocked")
ap.add_argument("--received")
ap.add_argument("--llm", action="store_true")
ap.add_argument("--max-usd", type=float, default=5.0)
ap.add_argument("--from", dest="from_step")
ap.add_argument("--only")
a = ap.parse_args()
S = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts")
U = os.path.join(a.data_root, a.uid)
R = os.path.join(a.out, a.uid)
os.makedirs(R, exist_ok=True)
py = sys.executable
iso = [py, "-I"]          # scripts that need only the standard library run isolated
reg = [py]                # scripts that import the `regex` module or the agent lib need the normal path
n1 = iso + [os.path.join(S, "n1_ingest.py"), "--user", a.uid, "--received", a.received or a.as_of, "--data-root", a.data_root]
for k in ("sheet", "emails", "unlocked"):
    if getattr(a, k):
        n1 += [f"--{k}", getattr(a, k)]
usd = ["--max-usd", str(a.max_usd)]
STEPS = [
    ("n1_ingest", n1, False),
    ("n3_clean", iso + [os.path.join(S, "n3_clean.py"), U, R], False),
    ("n3_identity", iso + [os.path.join(S, "n3_identity.py"), U, R], False),
    ("n4_label", reg + [os.path.join(S, "n4_label.py"), R], False),
    ("n4_loop", reg + [os.path.join(S, "n4_loop.py"), R] + usd, True),
    ("n4_label_after_loop", reg + [os.path.join(S, "n4_label.py"), R], True),
    ("n6_docs", iso + [os.path.join(S, "n6_docs.py"), U, R], False),
    ("n6_statements", reg + [os.path.join(S, "n6_statements.py"), R] + (["--llm"] + usd if a.llm else []), False),
    ("n6_extract", reg + [os.path.join(S, "n6_extract.py"), R] + usd + ([] if a.llm else ["--no-llm"]), False),
    ("n5_ledger", iso + [os.path.join(S, "n5_ledger.py"), R], False),
    ("n8_bureau", iso + [os.path.join(S, "n8_bureau.py"), U, R], False),
    ("n7_counterparties", reg + [os.path.join(S, "n7_counterparties.py"), R] + (["--llm"] + usd if a.llm else []), False),
    ("n8_loans", iso + [os.path.join(S, "n8_loans.py"), R], False),
    ("n9_build_profile", iso + [os.path.join(S, "n9_build_profile.py"), U, R, "--as-of", a.as_of], False),
    ("n9_render", iso + [os.path.join(S, "n9_render_md.py"), R], False),
    ("coverage", iso + [os.path.join(S, "run_coverage.py"), R], False),
]
names = [s[0] for s in STEPS]
todo = names[names.index(a.from_step):] if a.from_step else names
if a.only:
    todo = [a.only]
# required tools: without them N3 and N6 would read no PDF text and quietly treat every document as an image
import shutil
missing = [t for t in ("pdftotext", "pdfinfo") if not shutil.which(t)]
try:
    import regex  # noqa: F401  (N4 templates)
except ImportError:
    missing.append("python module regex (pip install regex)")
if missing:
    sys.exit("missing tools: " + ", ".join(missing) + ". On a Mac: brew install poppler; pip install regex")
man_p = os.path.join(R, "run_manifest_v2.json")
man = json.load(open(man_p)) if os.path.exists(man_p) else dict(user=a.uid, runs=[])
run = dict(started=datetime.now().isoformat(timespec="seconds"), as_of=a.as_of, llm=a.llm, steps=[])
failed = False
for name, cmd, needs_llm in STEPS:
    if name not in todo:
        continue
    if needs_llm and not a.llm:
        run["steps"].append(dict(step=name, status="skipped", note="LLM step (use --llm); cached answers are reused"))
        print(f"skipped  {name:22} (LLM step; use --llm)")
        continue
    if failed:
        run["steps"].append(dict(step=name, status="not_run", note="an earlier step failed"))
        continue
    t0 = time.time()
    print(f"--- {name} ---", flush=True)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    lines = []
    for line in p.stdout:
        line = line.rstrip("\n")
        lines.append(line)
        print(f"  [{name}] {line}", flush=True)
    p.wait()
    tail = [l for l in lines if l.strip()][-1:] or [""]
    rec = dict(step=name, status="ok" if p.returncode == 0 else "failed", secs=round(time.time() - t0, 1), last=tail[0][:300])
    if p.returncode:
        rec["error"] = lines[-3:]
        failed = True
    run["steps"].append(rec)
    print(f"{rec['status']:8} {name:22} {rec['secs']:>6}s  {(rec.get('error') or [rec['last']])[-1][:150]}")
run["finished"] = datetime.now().isoformat(timespec="seconds")
man["runs"].append(run)
json.dump(man, open(man_p, "w"), indent=1)
L = [f"# Run report v2: {a.uid}", "", f"{run['started']} → {run['finished']} · as of {a.as_of} · LLM steps {'on' if a.llm else 'off (cached answers reused)'}", "",
     "| Step | Status | Secs | Last output |", "|---|---|---|---|"]
L += [f"| {s['step']} | {s['status']} | {s.get('secs', '')} | {str((s.get('error') or [s.get('last') or s.get('note') or ''])[-1])[:140].replace('|', '/')} |" for s in run["steps"]]
open(os.path.join(R, "RUN_REPORT_v2.md"), "w").write("\n".join(L) + "\n")
sys.exit(1 if failed else 0)
