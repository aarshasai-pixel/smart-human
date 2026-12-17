"""Every location the pipeline reads or writes, in one place. Nothing outside this project folder is read.

    <project root>/
      data/lenders/      the lender dataset (source of truth; tools/lenders_registry builds data/registry from it)
      data/registry/     sender, lender, merchant and nomenclature registries
      data/templates/    the SMS / email template library (library/) and the statement layouts N6 learns
      docs/              node specs
      users/<uid>/       one user's input folder, written by N1 (personal data: git-ignored)
      runs/<uid>/        one user's run: every node's output (personal data: git-ignored)
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
LENDERS = os.path.join(DATA, "lenders")
REGISTRY = os.path.join(DATA, "registry")
TEMPLATES = os.path.join(DATA, "templates")
LIBRARY = os.path.join(TEMPLATES, "library")
DOCS = os.path.join(ROOT, "docs")
USERS = os.path.join(ROOT, "users")
RUNS = os.path.join(ROOT, "runs")
ENV_FILE = os.path.join(ROOT, ".env")  # optional ANTHROPIC_API_KEY for the `anthropic` LLM backend (git-ignored)

# a node started as a child process (python -m profile_pipeline...) finds the package from any working directory
if ROOT not in os.environ.get("PYTHONPATH", "").split(os.pathsep):
    os.environ["PYTHONPATH"] = os.pathsep.join(p for p in (ROOT, os.environ.get("PYTHONPATH")) if p)


def registry(name):
    return os.path.join(REGISTRY, name)


def library(name):
    return os.path.join(LIBRARY, name)
