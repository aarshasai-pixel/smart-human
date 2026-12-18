"""Shared libraries, with BigQuery as the only source of truth (table library_entries).

Each library file (sender registry, SMS templates, merchants, statement layouts) is stored one row per line:
  file   the path the scripts open, e.g. data/smart-human/templates/library/templates_learned_v1.jsonl
  seq    the line's position (lines are read back in seq order; new lines get a larger seq, so they go at the end)
  line   the line's exact text, newline included
  deleted, version (<batch_id>:<stage> that added or removed it), updated_at
Lines, not record keys, are the unit: the files hold records that share a key (41 merchant keys, 12 learned template
ids), and keying by record would collapse them and change what the scripts read.

Per stage: every user's scratch folder gets the live library. After the stage, each run's copy is compared line by
line with what it started from. Lines it dropped (n4_loop drops the old copy of a template it relearns) are marked
deleted by (file, seq); lines it added are inserted at the end, unless the same line is already live (two runs
learning the same thing add it once). All of a stage's changes go in as one MERGE, so a concurrent batch's changes
are never overwritten: rows are only ever added or marked deleted, never rewritten as a whole file.
The image carries no library data; smart_human.tools.seed_library loads it once.
"""
import collections
import json
import os
import time
from datetime import datetime, timezone


class LibraryEmpty(RuntimeError):
    pass


def materialize(store, dest):
    """Writes the live library under dest; returns {file: [(seq, line), ...]} as written."""
    out = collections.defaultdict(list)
    for f, seq, line in store.iter_library():
        out[f].append((seq, line))
    if not out:
        raise LibraryEmpty("the shared library in BigQuery is empty: load it once with python -m smart_human.tools.seed_library")
    for f, rows in out.items():
        p = os.path.join(dest, f)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            for i, (_, line) in enumerate(rows):
                fh.write(line if line.endswith("\n") or i == len(rows) - 1 else line + "\n")
    return dict(out)


def split_lines(s):
    """Lines ending in \\n (the last may have none). Only \\n splits: the learning steps write JSON with
    ensure_ascii=False, so a name can hold U+2028 or U+0085, which str.splitlines would wrongly treat as line ends."""
    parts = s.split("\n")
    return [p + "\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def read_lines(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return split_lines(fh.read())


def diff(start, copy_path):
    """(seqs the run dropped, lines the run added) for one file; duplicates are matched one for one."""
    pool = collections.defaultdict(collections.deque)
    for seq, line in start:
        pool[line].append(seq)
    added = []
    for line in read_lines(copy_path) if os.path.exists(copy_path) else []:
        if pool[line]:
            pool[line].popleft()
        else:
            added.append(line)
    dropped = {s for q in pool.values() for s in q}
    return dropped, added


def write_changes(store, start, changes, version, ops_path):
    """changes: {file: [each run's changed copy]}; one MERGE for the stage."""
    at = datetime.now(timezone.utc).isoformat()
    seq0 = time.time_ns()  # larger than every seeded seq and every earlier change; one per new line below
    n = 0
    with open(ops_path, "w", encoding="utf-8") as out:
        for f, copies in sorted(changes.items()):
            dropped, added = set(), {}  # dict: insertion-ordered set
            for c in copies:
                d, ad = diff(start.get(f, []), c)
                dropped |= d
                for l in ad:
                    added.setdefault(l if l.endswith("\n") else l + "\n", None)
            for s in sorted(dropped):
                out.write(json.dumps(dict(file=f, seq=s, line=None, op="delete", version=version, updated_at=at)) + "\n")
            for l in added:
                out.write(json.dumps(dict(file=f, seq=seq0 + n, line=l, op="add", version=version, updated_at=at), ensure_ascii=False) + "\n")
                n += 1
    store.apply_library_ops(ops_path)
