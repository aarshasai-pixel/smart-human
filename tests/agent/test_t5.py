"""T5 how-to library: only approved entries are findable; drafts go to review; stale entries say so."""
from smart_human.agent.tools.t5_howto import Library, specifics
from tests.agent.conftest import call

DATA = dict(entries=[
    dict(id="howto:a", status="approved", areas=["mandates_subscriptions"], action="Cancel a UPI AutoPay in Google Pay",
         steps=["Open Google Pay → Profile → AutoPay", "Pick the mandate → Cancel"], kind="app",
         source=dict(url="https://support.google.com/pay/india", publisher="Google", quote="You can cancel")),
    dict(id="howto:b", status="draft", areas=["mandates_subscriptions"], action="Cancel autopay in PhonePe", steps=["x"]),
    dict(id="howto:c", status="retired", areas=["telecom"], action="Old recharge steps", steps=["y"]),
    dict(id="howto:d", status="approved", areas=["govt_tax"], action="Pay house tax online", steps=["Visit nagarnigam.example.in"],
         recheck_by="2026-01-01", fallback="Call 1533"),
])


def test_find_only_approved():
    lib = Library(DATA, today="2026-11-04")
    assert [e["id"] for e in lib.find(area="mandates_subscriptions")] == ["howto:a"]
    assert lib.find(area="telecom") == []
    assert [e["id"] for e in lib.find(words="cancel google pay autopay")][0] == "howto:a"
    assert [e["id"] for e in Library(DATA, include_drafts=True).find(area="mandates_subscriptions")] == ["howto:a", "howto:b"]


def test_stale_and_get_any_status():
    lib = Library(DATA, today="2026-11-04")
    assert lib.get("howto:d")["stale"] is True
    assert lib.get("howto:c")["status"] == "retired"


def test_specifics_for_tier0():
    s = specifics(DATA["entries"][3])
    assert "nagarnigam.example.in" in s["urls"] and "1533" in s["phones"]
    assert any("Google Pay" in p for p in specifics(DATA["entries"][0])["paths"])


def test_tools_on_the_real_file(ctx):
    r = call(ctx, "t5_find", area="mandates_subscriptions")
    assert r["entries"] == [] and "general" in r["note"]   # every real entry is a draft today
    assert call(ctx, "t5_get", ids=["howto:upi_autopay_cancel_gpay"])["entries"][0]["status"] == "draft"
    p = call(ctx, "t5_propose", entry='{"action": "Stop a NACH mandate", "areas": ["mandates_subscriptions"], "steps": ["Write to the bank"], '
                                     '"source": {"url": "https://www.npci.org.in", "publisher": "NPCI", "quote": "..."}}')
    assert p["status"] == "draft" and ctx.shared.read_jsonl("howto_proposals.jsonl")[-1]["id"] == p["id"]
    assert call(ctx, "t5_find", words="stop nach mandate")["entries"] == []
