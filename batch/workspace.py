"""Scratch folders and the file <-> row conversion used between a node's BigQuery tables and the unchanged scripts.

A logical path names a file without the user id:  user/<path under the user's input folder>
                                                   run/<path under the user's run folder>
Text files become rows: a .jsonl file one row per line (split on \\n only, so each record can be queried), any other
text file in 1 MiB parts. Joining a file's rows in part order gives back the exact bytes. Files that are not UTF-8 text (PDFs,
zips, images) go to the blob store (GCS) and their row carries only the link.
"""
import codecs
import hashlib
import os
import shutil

from stages import LIBRARY_DIRS, run_dir, user_dir

PART = 1 << 20  # characters per row for non-.jsonl text, and the most one .jsonl line row may hold


def roots(uid):
    return {"user": user_dir(uid), "run": run_dir(uid)}


def to_logical(uid, rel):
    for k, base in roots(uid).items():
        if rel == base or rel.startswith(base + "/"):
            return k + "/" + rel[len(base) + 1:]
    return None


def to_rel(uid, logical):
    k, rest = logical.split("/", 1)
    return os.path.join(roots(uid)[k], rest)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def snapshot(ws, uid):
    """{logical path: sha256} for every file in the user's input and run folders."""
    out = {}
    for base in roots(uid).values():
        top = os.path.join(ws, base)
        for d, _, files in os.walk(top):
            for f in files:
                p = os.path.join(d, f)
                if os.path.islink(p):
                    continue
                out[to_logical(uid, os.path.relpath(p, ws))] = sha(p)
    return out


READ = 8 << 20  # bytes read at a time: a large mailbox export is never held in memory whole


def _is_text(path):
    """UTF-8 without NUL bytes, checked while streaming."""
    dec = codecs.getincrementaldecoder("utf-8")()
    try:
        with open(path, "rb") as fh:
            for b in iter(lambda: fh.read(READ), b""):
                if b"\x00" in b:
                    return False
                dec.decode(b)
        dec.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def _chars(path):
    dec = codecs.getincrementaldecoder("utf-8")()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(READ), b""):
            s = dec.decode(b)
            if s:
                yield s
    s = dec.decode(b"", final=True)
    if s:
        yield s


def _jsonl_parts(path):
    """One part per line (split on \\n only), a line longer than PART in PART-sized pieces."""
    buf, n = "", 0
    for s in _chars(path):
        lines = (buf + s).split("\n")
        buf = lines.pop()
        for line in lines:
            line += "\n"
            for i in range(0, len(line), PART):
                n += 1
                yield line[i:i + PART]
        while len(buf) > PART:  # a very long line: send its full pieces now, keep the rest
            n += 1
            yield buf[:PART]
            buf = buf[PART:]
    if buf or not n:
        yield buf


def _fixed_parts(path):
    buf, n = "", 0
    for s in _chars(path):
        buf += s
        while len(buf) >= PART:
            n += 1
            yield buf[:PART]
            buf = buf[PART:]
    if buf or not n:
        yield buf


def text_parts(path, logical):
    """The file's rows as strings (a generator, read from disk as it goes), or None when it is not UTF-8 text (it then
    goes to the blob store). Joining the parts in order gives back the exact bytes."""
    if not _is_text(path):
        return None
    return _jsonl_parts(path) if logical.endswith(".jsonl") else _fixed_parts(path)


def new_workspace(base, uid):
    """A fresh scratch folder for one user and one stage, with the code link and the folders the scripts expect."""
    ws = os.path.join(base, uid)
    shutil.rmtree(ws, ignore_errors=True)
    for d in roots(uid).values():
        os.makedirs(os.path.join(ws, d), exist_ok=True)
    os.makedirs(os.path.join(ws, "data", "smart-human"), exist_ok=True)
    from stages import CODE
    os.symlink(CODE, os.path.join(ws, "smart-human"))
    return ws


class FileWriter:
    """Rebuilds files from rows that arrive ordered by (path, part_no)."""

    def __init__(self, ws, uid, blobs):
        self.ws, self.uid, self.blobs = ws, uid, blobs
        self.cur, self.fh = None, None

    def add(self, path, content, blob_uri):
        if path != self.cur:
            self.close()
            self.cur = path
            dest = os.path.join(self.ws, to_rel(self.uid, path))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if blob_uri:
                self.blobs.download(blob_uri, dest)
                return
            self.fh = open(dest, "w", encoding="utf-8", newline="")
        if self.fh and content is not None:
            self.fh.write(content)

    def close(self):
        if self.fh:
            self.fh.close()
        self.fh = None


def library_files(ws_or_dir):
    """{library path: absolute path} for every shared library file under a folder laid out like the workspace."""
    out = {}
    for d in LIBRARY_DIRS:
        top = os.path.join(ws_or_dir, d)
        for dd, _, files in os.walk(top):
            for f in files:
                p = os.path.join(dd, f)
                out[os.path.relpath(p, ws_or_dir)] = p
    return out

