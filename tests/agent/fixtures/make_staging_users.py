"""Made-up users for the staging end-to-end run: TEST01 and two variants made from it. Everything is invented.

    python -m tests.agent.fixtures.make_staging_users <folder>       # writes <folder>/TEST01, TEST02, TEST03

  TEST01  the full fixture (make_test_user.py): bills, government, loans and loan apps, emails, documents, credit report
  TEST02  SMS only: no emails, documents, credit report or app data, so the areas that need them come out partial
  TEST04  full data, no profile at all (no n9 files): "no profile means: work from raw data"
  TEST05  tiny: eight SMS and nothing else, no profile: the thinnest user the agent can be given
  TEST03  no loan-app borrowing: the five app lenders and their payouts and repayments removed (the IDFC First EMI stays)

Each variant is TEST01's files filtered, with the profile's affected sections marked no_data (or filtered) and the
profile page re-rendered by the real N9 renderer. _fixture.json marks every folder as made up (privacy guard).
"""
import copy
import json
import os
import shutil
import sys

from tests.agent.fixtures.make_test_user import make

APP_LENDERS = ("Navi", "MoneyView", "KreditBee", "QuickCash", "Ram Fincorp")


def _rows(path):
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()] if os.path.exists(path) else []


def _write_rows(path, rows):
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def _load(path, default=None):
    return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else default


def _dump(path, data):
    json.dump(data, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)


def _drop_messages(folder, drop):
    """Remove messages (and their labels, events, ledger rows and categories) whose msg_id is in drop."""
    p = lambda *a: os.path.join(folder, *a)
    _write_rows(p("n3/messages.jsonl"), [m for m in _rows(p("n3/messages.jsonl")) if m["msg_id"] not in drop])
    _write_rows(p("n4/labelled_messages.jsonl"), [m for m in _rows(p("n4/labelled_messages.jsonl")) if m["msg_id"] not in drop])
    _write_rows(p("n5/events.jsonl"), [e for e in _rows(p("n5/events.jsonl")) if e.get("msg_id") not in drop])
    ledger = _rows(p("n5/ledger.jsonl"))
    gone = {r["row_id"] for r in ledger if r.get("msg_id") in drop or set(r.get("merged_from") or []) & drop}
    _write_rows(p("n5/ledger.jsonl"), [r for r in ledger if r["row_id"] not in gone])
    _write_rows(p("n7/ledger_categorised.jsonl"), [r for r in _rows(p("n7/ledger_categorised.jsonl")) if r["row_id"] not in gone])


def _finish(folder, user, profile, note):
    p = lambda *a: os.path.join(folder, *a)
    profile["user"] = user
    _dump(p("n9/profile_v1.1.json"), profile)
    from smart_human.pipeline.nodes.n9_render import _Page
    open(p("n9/profile_v1.1.md"), "w", encoding="utf-8").write("\n".join(_Page().render(profile, folder)) + "\n")
    fx = _load(p("_fixture.json"), {})
    fx.update(made_up=True, user=user, variant_of="TEST01", variant=note)
    _dump(p("_fixture.json"), fx)


def _no_data(why):
    return dict(status="no_data", why=[why])


def test02(src, folder):
    """SMS only."""
    shutil.copytree(src, folder)
    p = lambda *a: os.path.join(folder, *a)
    emails = {m["msg_id"] for m in _rows(p("n3/messages.jsonl")) if m.get("kind") == "email"}
    _drop_messages(folder, emails)
    _dump(p("n6/documents.json"), {"docs": []} if isinstance(_load(p("n6/documents.json")), dict) else [])
    shutil.rmtree(p("n6/text"), ignore_errors=True)
    os.makedirs(p("n6/text"), exist_ok=True)
    bureau = _load(p("n8/bureau.json"), {})
    _dump(p("n8/bureau.json"), dict(node=bureau.get("node", "N8"), part="bureau", report=None, accounts=[]))
    _dump(p("n8/app_data.json"), {})
    _dump(p("n8/loans.json"), _load(p("n8/loans.json"), {}) and {})
    prof = copy.deepcopy(_load(p("n9/profile_v1.1.json")))
    prof["credit"] = _no_data("no credit report for this user (made-up variant: SMS only)")
    prof["app_data"] = _no_data("no app data for this user (made-up variant: SMS only)")
    _finish(folder, "TEST02", prof, "SMS only: no emails, documents, credit report or app data")


def test03(src, folder):
    """No loan-app borrowing."""
    shutil.copytree(src, folder)
    p = lambda *a: os.path.join(folder, *a)
    cat = {r["row_id"]: r for r in _rows(p("n7/ledger_categorised.jsonl"))}
    drop = set()
    for r in _rows(p("n5/ledger.jsonl")):
        c = cat.get(r["row_id"]) or {}
        if c.get("counterparty") in APP_LENDERS:
            drop |= {r.get("msg_id")} | set(r.get("merged_from") or [])
    low = [n.lower() for n in APP_LENDERS]
    for m in _rows(p("n3/messages.jsonl")):
        text = f"{m.get('subject') or ''} {m.get('text') or ''} {m.get('sender_entity') or ''}".lower()
        if any(n in text for n in low) or "quickcash" in text:
            drop.add(m["msg_id"])
    drop.discard(None)
    _drop_messages(folder, drop)
    bureau = _load(p("n8/bureau.json"), {})
    bureau["accounts"] = [a for a in bureau.get("accounts") or [] if a.get("lender") not in APP_LENDERS]
    _dump(p("n8/bureau.json"), bureau)
    prof = copy.deepcopy(_load(p("n9/profile_v1.1.json")))
    loans = prof.get("loans") or {}
    if isinstance(loans, dict) and isinstance(loans.get("loans"), list):
        loans["loans"] = [l for l in loans["loans"] if l.get("lender") not in APP_LENDERS]
    prof["commitments"] = [c for c in prof.get("commitments") or [] if not any(n.lower() in str(c).lower() for n in APP_LENDERS)]
    _finish(folder, "TEST03", prof, "no loan-app borrowing: " + ", ".join(APP_LENDERS) + " removed")


def _no_profile(folder, user, note):
    p = lambda *a: os.path.join(folder, *a)
    shutil.rmtree(p("n9"), ignore_errors=True)
    fx = _load(p("_fixture.json"), {})
    fx.update(made_up=True, user=user, variant_of="TEST01", variant=note)
    _dump(p("_fixture.json"), fx)


def test04(src, folder):
    """Full data, no profile."""
    shutil.copytree(src, folder)
    _no_profile(folder, "TEST04", "full data, no profile")


def test05(src, folder):
    """Eight SMS, no emails, documents, bureau, app data or profile."""
    test02(src, folder)
    p = lambda *a: os.path.join(folder, *a)
    keep = {m["msg_id"] for m in sorted(_rows(p("n3/messages.jsonl")), key=lambda m: str(m.get("date") or m.get("ts") or ""))[-8:]}
    _drop_messages(folder, {m["msg_id"] for m in _rows(p("n3/messages.jsonl"))} - keep)
    _no_profile(folder, "TEST05", "tiny: eight SMS, no profile")


def make_all(root):
    os.makedirs(root, exist_ok=True)
    t1 = os.path.join(root, "TEST01")
    for d in ("TEST01", "TEST02", "TEST03", "TEST04", "TEST05"):
        shutil.rmtree(os.path.join(root, d), ignore_errors=True)
    make(t1)
    test02(t1, os.path.join(root, "TEST02"))
    test03(t1, os.path.join(root, "TEST03"))
    test04(t1, os.path.join(root, "TEST04"))
    test05(t1, os.path.join(root, "TEST05"))
    return [os.path.join(root, d) for d in ("TEST01", "TEST02", "TEST03", "TEST04", "TEST05")]


if __name__ == "__main__":
    for f in make_all(sys.argv[1] if len(sys.argv) > 1 else "/tmp/staging_users"):
        print(f)
