"""T4 reference lookup with a scripted search and a fake page fetcher (no network, no Gemini)."""
from tests.agent.conftest import call

S1 = "PMJJBY gives life cover of ₹2 lakh for a premium of ₹436 a year."
S2 = "It is open to people aged 18 to 50."
S3 = "The premium was cut to ₹199 last month."
REDIRECT = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"
PAGE = ("Pradhan Mantri Jeevan Jyoti Bima Yojana. Life cover of Rs. 2,00,000 on death due to any reason. "
        "Premium of Rs. 436 per annum per member. Available to people in the age group of 18 to 50 years.")


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def fetch(self, url):
        self.calls.append(url)
        final, text = self.pages.get(url, (None, None))
        if text is None:
            return dict(ok=False, url=url, final_url=None, error="404")
        return dict(ok=True, url=url, final_url=final, text=text)


SEARCH = [dict(match="PMJJBY", text=f"{S1} {S2} {S3}", chunks=[dict(uri=REDIRECT, title="jansuraksha.gov.in")],
               supports=[dict(text=S1, chunk_indices=[0]), dict(text=S2, chunk_indices=[0]), dict(text=S3, chunk_indices=[0])],
               queries=["pmjjby premium"])]


def verify_script(verdict):
    return [[{"calls": [{"name": "submit_support", "args": {"verdict": verdict, "reason": "the quote states it"}}]}]] * 5


def ref_ctx(make_ctx, verdict="yes"):
    ctx = make_ctx(script=dict(search=SEARCH, verify_support=verify_script(verdict)))
    ctx.state["_fetcher"] = FakeFetcher({REDIRECT: ("https://jansuraksha.gov.in/pmjjby", PAGE)})
    return ctx


def test_lookup_found_with_usable_sentences(make_ctx):
    ctx = ref_ctx(make_ctx)
    r = call(ctx, "t4_lookup", question="What is the PMJJBY premium and cover?", kind="rule", entity="PMJJBY")
    assert r["status"] == "found" and not r["conflict"]
    assert [s["sid"] for s in r["sentences"]] == [r["ref_id"] + "#s1", r["ref_id"] + "#s2"]
    c = r["sentences"][0]["citations"][0]
    assert c["domain"] == "jansuraksha.gov.in" and c["source_type"] == "government" and c["numbers_ok"]
    assert "436" in c["cited_text"]
    assert r["unusable"][0]["reason"] == "numbers not on the cited page"   # ₹199 is not on the page
    again = call(ctx, "t4_lookup", question="what is the pmjjby premium and cover", kind="rule", entity="PMJJBY")
    assert again["cached"] is True and again["ref_id"] == r["ref_id"]
    assert call(ctx, "t4_get_ref", ref_id=r["ref_id"] + "#s1")["status"] == "found"


def test_privacy_gate(make_ctx):
    ctx = ref_ctx(make_ctx)
    for q in ("Is 9876543210 a lender's number?", "Loan account 123456789 status", "Who is Ravi Kumar?"):
        assert call(ctx, "t4_lookup", question=q, kind="institution")["error"] == "personal_data_in_question"


def test_not_found_and_unfetchable(make_ctx):
    ctx = ref_ctx(make_ctx)
    assert call(ctx, "t4_lookup", question="Something nobody knows", kind="rule")["status"] == "not_found"
    ctx.state["_fetcher"] = FakeFetcher({})
    ctx.shared = ctx.shared  # page cache is empty for a new shared store
    r = call(ctx, "t4_lookup", question="PMJJBY premium today", kind="rate")
    assert r["status"] in ("unsure", "not_found") and not r["sentences"]


def test_verify_support(make_ctx):
    from smart_human.agent.tools.t4_reference import verify_support
    ctx = ref_ctx(make_ctx, "partly")
    r = call(ctx, "t4_lookup", question="What is the PMJJBY premium and cover?", kind="rule")
    v = verify_support(ctx, [r["ref_id"] + "#s1"], "PMJJBY costs ₹436 a year")
    assert v[r["ref_id"] + "#s1"]["verdict"] == "partly"


def test_verify_support_never_runs_a_real_model_on_a_placeholder_prompt(make_ctx, tmp_path):
    from smart_human.agent.tools.t4_reference import verify_support
    d = tmp_path / "assets"
    (d / "prompts").mkdir(parents=True)
    (d / "prompts" / "verify_support.md").write_text("---\nstatus: placeholder\nwhy: test\n---\nplaceholder\n")
    ctx = ref_ctx(make_ctx, "yes")
    ctx.assets.prompt_dirs = [str(d / "prompts")] + ctx.assets.prompt_dirs
    ctx.assets._cache.clear()
    r = call(ctx, "t4_lookup", question="What is the PMJJBY premium and cover?", kind="rule")
    ctx.llm.name = "gemini"
    v = verify_support(ctx, [r["ref_id"] + "#s1"], "PMJJBY costs ₹436 a year")
    assert v[r["ref_id"] + "#s1"]["verdict"] == "unchecked" and "placeholder" in v[r["ref_id"] + "#s1"]["reason"]
