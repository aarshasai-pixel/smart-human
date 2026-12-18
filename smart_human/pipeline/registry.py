"""The pipeline's nodes, in run order, and the facts contract between the two services.

Each node is a module in smart_human.pipeline.nodes with run(ctx) (see context.py). The runner gives every node the
user's scratch folder as its working directory, laid out the way the nodes expect:
    data/smart-human/users/<uid>/        the user's inputs (N1 adds to it)
    data/smart-human/{registry,templates} shared libraries (sender registry, SMS templates, merchants, layouts)
    runs/smart-human/v2/<uid>/            node outputs
"""
import importlib
from dataclasses import dataclass

from smart_human.pipeline.context import LIBRARY_DIRS, RUNS_ROOT, USERS_ROOT


def user_dir(uid):
    return f"{USERS_ROOT}/{uid}"


def run_dir(uid):
    return f"{RUNS_ROOT}/{uid}"


@dataclass(frozen=True)
class Node:
    stage: str        # the name in batch_runs and node_<stage>
    module: str       # smart_human.pipeline.nodes.<module>
    needs_llm: bool   # skipped unless the request asks for the LLM


# Order matters: each node reads only earlier nodes' files. n4_label runs twice (after the template loop, again).
NODES = [
    Node("n1_ingest", "n1_ingest", False),
    Node("n3_clean", "n3_clean", False),
    Node("n3_identity", "n3_identity", False),
    Node("n4_label", "n4_label", False),
    Node("n4_loop", "n4_loop", True),
    Node("n4_label_after_loop", "n4_label", True),
    Node("n6_docs", "n6_docs", False),
    Node("n6_statements", "n6_statements", False),
    Node("n6_extract", "n6_extract", False),
    Node("n5_ledger", "n5_ledger", False),
    Node("n8_bureau", "n8_bureau", False),
    Node("n7_counterparties", "n7_counterparties", False),
    Node("n8_loans", "n8_loans", False),
    Node("n9_build_profile", "n9_build_profile", False),
    Node("n9_render", "n9_render", False),
    Node("coverage", "coverage", False),
]
BY_STAGE = {n.stage: n for n in NODES}


def node_function(stage):
    return importlib.import_module(f"smart_human.pipeline.nodes.{BY_STAGE[stage].module}").run


# n0_inputs is the batch ingestion stage (the user's raw files); every later stage is a node above.
STAGES = ["n0_inputs"] + [n.stage for n in NODES]
RANK = {s: i for i, s in enumerate(STAGES)}

# The two services. Facts (api/facts.py runs jobs/facts_job.py): raw SMS, emails, PDFs and app data -> facts.
# Profile (api/profile.py, called by Cloud Tasks): facts -> profile.
PROFILE_STAGES = ["n9_build_profile", "n9_render"]
FACT_STAGES = [s for s in STAGES if s not in PROFILE_STAGES]  # coverage (a parsing report) stays with the facts
FACTS_LAST = "n8_loans"  # once a user's stages up to here are saved, its facts are complete and the profile can be built

# The facts contract: every file the profile scripts read (n9_build_profile reads these and nothing else; n9_render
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

# Shared libraries (LIBRARY_DIRS) are read by the nodes and extended by three (n4_loop, n6_statements,
# n7_counterparties). Their only copy is BigQuery (library_entries); the runner writes them into each scratch folder.
