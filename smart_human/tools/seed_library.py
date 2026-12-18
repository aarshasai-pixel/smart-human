"""Load the shared libraries into BigQuery once (library_entries); after that BigQuery is their only copy.

  python -m smart_human.tools.seed_library --src <folder holding data/smart-human/{registry,templates}> [--files a,b] [--reseed]
The table is the one the config names (APP_ENV picks config/<env>.toml: BigQuery in [gcp] project, or local.store).
Each file goes in line by line, exactly as it is (duplicate lines and records kept), with seq = line number.
Without --reseed, a file already in the table is skipped. With --reseed, its live lines are marked deleted and the
file is loaded again (use after a reviewed change to a library in the repo; lines learned since are then dropped).
"""
import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timezone

from smart_human.config import settings
from smart_human.storage import library as LIB
from smart_human.storage import workspace as W
from smart_human.storage.store import open_store

ap = argparse.ArgumentParser()
ap.add_argument("--src", required=True)
ap.add_argument("--files", help="comma-separated library paths to load (default: all under --src)")
ap.add_argument("--reseed", action="store_true")
a = ap.parse_args()
store = open_store(settings())
store.ensure()
found = W.library_files(a.src)
want = [f.strip() for f in a.files.split(",")] if a.files else sorted(found)
have = store.library_files()
todo = [f for f in want if f in found and (a.reseed or f not in have)]
missing = [f for f in want if f not in found]
if missing:
    sys.exit("not found under --src: " + ", ".join(missing))
if not todo:
    sys.exit("nothing to load: every file is already in the table (use --reseed to replace)")
at = datetime.now(timezone.utc).isoformat()
fd, path = tempfile.mkstemp(suffix=".ndjson")  # not under --src: the source may be read-only
os.close(fd)
n = 0
with open(path, "w", encoding="utf-8") as out:
    for f in todo:
        with open(found[f], encoding="utf-8", newline="") as fh:
            for i, line in enumerate(LIB.split_lines(fh.read())):
                out.write(json.dumps(dict(file=f, seq=i, line=line, deleted=False, version="seed", updated_at=at), ensure_ascii=False) + "\n")
                n += 1
store.seed_library(path, todo)
os.remove(path)
print(f"loaded {len(todo)} files, {n} lines: " + ", ".join(todo))
