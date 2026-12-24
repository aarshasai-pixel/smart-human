"""Side-by-side counts on made-up fixture users. No stage users."""
from tests.agent.fixtures.make_staging_users import make_all
from tests.agent.test_cards import _script
from smart_human.agent.side_by_side import compare


def test_side_by_side_fixture_counts(tmp_path):
    make_all(str(tmp_path / "users"))
    script = _script(fix_empty=False)
    script["investigator"] = [[{"text": "done"}]]
    script["finding_support"] = {"verdicts": []}
    script["group"] = {"stories": []}
    script["repeats"] = {"stories": []}
    script["prioritize"] = {"order": []}
    users = ["TEST01", "TEST02", "TEST03", "TEST04", "TEST05"]
    rows = compare(users, lambda u: f"facts_v1:{tmp_path / 'users' / u}",
                   str(tmp_path / "sbs"), llm_name="mock", script=script)
    assert [r["user"] for r in rows] == users
    for r in rows:
        assert set(r["sessions"]) >= {"findings", "held", "removed", "llm_calls"}
        assert set(r["cards"]) >= {"findings", "cards", "send", "cached_share"}
        assert r["cards"]["investigator_mode"] == "cards"
