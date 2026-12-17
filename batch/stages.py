"""The profile pipeline's steps, in run order, as the batch runner runs them.

Same scripts, same order, same arguments as smart-human/run_user_v2.py. The runner sets the working directory to a
per-user scratch folder laid out the way the scripts expect, so every relative path inside them resolves there:
    data/smart-human/users/<uid>/        the user's inputs (N1 adds to it)
    data/smart-human/{registry,templates} shared libraries (sender registry, SMS templates, merchants, layouts)
    runs/smart-human/v2/<uid>/            node outputs
    smart-human -> code                   n4_loop reads smart-human/SMS_TEMPLATE_BUILD_SPEC.md
"""
import os
import sys

CODE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "smart-human")
SCRIPTS = os.path.join(CODE, "scripts")
COLLECT = os.path.join(CODE, "collect")  # raw data importer (n1_pull.py), copied unchanged from profile-pipeline


def user_dir(uid):
    return f"data/smart-human/users/{uid}"


def run_dir(uid):
    return f"runs/smart-human/v2/{uid}"


def steps(uid, as_of, received=None, llm=False, max_usd=5.0):
    """(name, argv, needs_llm) for one user; mirrors STEPS in run_user_v2.py."""
    py = sys.executable
    iso, reg = [py, "-I"], [py]
    S = lambda f: os.path.join(SCRIPTS, f)  # noqa: E731
    U, R = user_dir(uid), run_dir(uid)
    usd = ["--max-usd", str(max_usd)]
    n1 = iso + [S("n1_ingest.py"), "--user", uid, "--received", received or as_of, "--data-root", "data/smart-human/users"]
    return [
        ("n1_ingest", n1, False),
        ("n3_clean", iso + [S("n3_clean.py"), U, R], False),
        ("n3_identity", iso + [S("n3_identity.py"), U, R], False),
        ("n4_label", reg + [S("n4_label.py"), R], False),
        ("n4_loop", reg + [S("n4_loop.py"), R] + usd, True),
        ("n4_label_after_loop", reg + [S("n4_label.py"), R], True),
        ("n6_docs", iso + [S("n6_docs.py"), U, R], False),
        ("n6_statements", reg + [S("n6_statements.py"), R] + (["--llm"] + usd if llm else []), False),
        ("n6_extract", reg + [S("n6_extract.py"), R] + usd + ([] if llm else ["--no-llm"]), False),
        ("n5_ledger", iso + [S("n5_ledger.py"), R], False),
        ("n8_bureau", iso + [S("n8_bureau.py"), U, R], False),
        ("n7_counterparties", reg + [S("n7_counterparties.py"), R] + (["--llm"] + usd if llm else []), False),
        ("n8_loans", iso + [S("n8_loans.py"), R], False),
        ("n9_build_profile", iso + [S("n9_build_profile.py"), U, R, "--as-of", as_of], False),
        ("n9_render", iso + [S("n9_render_md.py"), R], False),
        ("coverage", iso + [S("run_coverage.py"), R], False),
    ]


# n0_inputs is the batch ingestion stage (the user's raw files); every later stage is a script above.
STAGES = ["n0_inputs"] + [s[0] for s in steps("x", "2000-01-01")]
RANK = {s: i for i, s in enumerate(STAGES)}

# The two functions. Facts (run_facts.py, a batch job): raw SMS, emails, PDFs and app data -> facts.
# Profile (profile_api.py, an HTTP service Cloud Tasks calls): facts -> profile. Neither changes a script.
PROFILE_STAGES = ["n9_build_profile", "n9_render"]
FACT_STAGES = [s for s in STAGES if s not in PROFILE_STAGES]  # coverage (a parsing report) stays with the facts
FACTS_LAST = "n8_loans"  # once a user's stages up to here are saved, its facts are complete and the profile can be built

# The facts contract: every file the profile scripts read (n9_build_profile.py reads these and nothing else; n9_render
# reads only n9's own output). Paths are logical (see workspace.py); one ending in "/" names a folder.
# Whoever produces facts (this pipeline today, possibly another team's data platform later) must supply these files.
FACTS_CONTRACT = "smart-human-facts-v1"
FACTS_FILES = (
    "run/n3/messages.jsonl", "run/n3/dedupe_report.json", "run/n3/identity_summary.json",
    "run/n4/labelled_messages.jsonl", "run/n4/coverage.json",
    "run/n5/accounts.json", "run/n5/summary.json", "run/n5/events.jsonl", "run/n5/ledger.jsonl",
    "run/n6/doc_facts.json", "run/n6/documents.json", "run/n6/statement_txns.jsonl", "run/n6/text/",
    "run/n7/coverage.json", "run/n7/ledger_categorised.jsonl",
    "run/n8/app_data.json", "run/n8/bureau.json", "run/n8/loans.json",
    "run/_private/party_codes.json",
)


def is_fact(path):
    return any(path == f or (f.endswith("/") and path.startswith(f)) for f in FACTS_FILES)

# Shared libraries the scripts read and three of them extend (n4_loop, n6_statements, n7_counterparties).
# Their only copy is BigQuery (library_entries); the runner writes them into each scratch folder under these paths.
LIBRARY_DIRS = ("data/smart-human/registry", "data/smart-human/templates")
