"""The agent-platform seed (smart_human/agent/platform_seed.py): the rows it would write pass the checks agent-platform runs
on a config write (src/services/config-validation.ts), and nothing that needs a placeholder prompt is written."""
import re

from smart_human.agent.platform_seed import CLIENT_ID, load_published_spec, plan
from smart_human.agent.service.routes import ROUTES

PLACEHOLDER = re.compile(r"\{([A-Za-z_]\w*(?:\.[A-Za-z_]\w*|\[\d+\])*)(?:\|[a-z]+)?\}")


def rows_by(rows):
    out = {}
    for entity, key, row in rows:
        out.setdefault(entity, {})[row[key]] = row
    return out


def test_seed_rows_pass_the_platform_write_checks():
    rows, skipped = plan("gemini-2.5-flash", None)
    by = rows_by(rows)
    tools, agents, intents, templates = by["tools"], by.get("agents", {}), by["intents"], by["templates"]
    assert len(tools) == len(ROUTES)
    for t in tools.values():
        assert not (t["sideEffect"] and t["cacheable"]), t["toolId"]                 # validateTool
        assert t["source"]["package"] == "@arthvit/smart-human-client" and t["source"]["apiVersion"] == "v1"
        assert 100 <= t["timeoutMs"] <= 60000 and t["requiresApproval"] is False
        assert isinstance(t["description"], str) and len(t["description"]) > 80
    for a in agents.values():
        assert set(a["toolIds"]) <= set(tools), a["agentId"]                          # unknownIds
    for i in intents.values():
        earlier = set()
        for s in i["planSteps"]:
            assert s["id"] not in earlier
            assert set(s["dependsOn"]) <= earlier, (i["intentId"], s["id"])           # "is not an earlier step"
            assert s["target"] in (agents if s["type"] == "AGENT" else tools), (i["intentId"], s["target"])
            assert all(isinstance(v, str) for v in s["params"].values())
            earlier.add(s["id"])
        if not any(s["type"] == "AGENT" for s in i["planSteps"]):
            assert i["responseTemplateId"]                                             # a plan with no AGENT step
        assert templates[i["safeTemplateId"]]["type"] == "SAFE"
        if i["responseTemplateId"]:
            t = templates[i["responseTemplateId"]]
            assert t["type"] == "RESPONSE"
            steps = {s["id"] for s in i["planSteps"]}
            assert {p.split(".")[0] for p in t["requires"]} <= steps                    # placeholders name steps of the plan
    for t in templates.values():
        for p in t["requires"]:
            for lang in ("en", "hi", "hinglish"):
                assert p in PLACEHOLDER.findall(t["text"][lang]), (t["templateId"], lang, p)
    client, channel = by["clients"][CLIENT_ID], by["client-channels"][f"{CLIENT_ID}.batch"]
    assert set(client["tools"]) == set(tools) and channel["channelId"] == f"{channel['clientId']}.{channel['channel']}"


def test_placeholder_prompts_keep_their_agents_and_intents_out(tmp_path):
    from smart_human.agent.core.assets import Assets
    d = tmp_path / "prompts"
    d.mkdir()
    for role in ("auditor", "writer"):
        (d / f"{role}.md").write_text("---\nstatus: placeholder\nwhy: test\nversion: 0\n---\nPLACEHOLDER\n")
    rows, skipped = plan("gemini-2.5-flash", None, assets=Assets(str(tmp_path)))
    by = rows_by(rows)
    assert "profile_explainer" in by["agents"]
    assert "area_investigator" in by["agents"]                                         # investigator prompt is ready
    assert "finding_auditor" not in by["agents"] and "insight_writer" not in by["agents"]
    assert "insight_user_run" in by["intents"]                                         # option A: tools only
    assert {s["id"] for s in skipped if s["entity"] == "intents"} >= {"insight_audit_finding", "insight_write_message"}


def test_proposed_auditor_and_writer_prompts_are_seeded():
    rows, skipped = plan("gemini-2.5-flash", None)
    by = rows_by(rows)
    assert "finding_auditor" in by["agents"] and "insight_writer" in by["agents"]   # proposed prompts run; send stays blocked


def test_published_spec_has_every_operation():
    spec = load_published_spec()
    assert spec["info"]["version"] == "0.6.1"


def test_with_real_prompts_every_intent_is_written(tmp_path):
    from smart_human.agent.core.assets import Assets
    d = tmp_path / "prompts"
    d.mkdir()
    for role in ("investigator", "auditor", "writer"):
        (d / f"{role}.md").write_text(f"---\nstatus: active\nversion: 1\n---\nYou are the {role} (test text).\n")
    rows, skipped = plan("gemini-2.5-flash", None, assets=Assets(str(tmp_path)))
    by = rows_by(rows)
    assert not skipped and len(by["intents"]) == 16 and len(by["agents"]) == 16
    assert "insight_write_message" in by["intents"]
    run = by["intents"]["insight_user_run"]
    assert [s["target"] for s in run["planSteps"]] == ["insight_context", "insight_investigate_start"]
    required = [s["id"] for s in run["planSteps"] if not s["optional"]]
    assert required == ["s1", "s2"]
    assert by["agents"]["area_investigator"]["instructions"].startswith("You are the investigator")
    assert by["agents"]["area_investigator"]["thinking"] == "medium"
    assert by["agents"]["finding_auditor"]["thinking"] == "medium"
    review = by["intents"]["insight_review"]
    assert review["planSteps"][-1]["target"] == "insight_close"
    audit = by["intents"]["insight_audit_finding"]
    s2 = next(s for s in audit["planSteps"] if s["id"] == "s2")
    s3 = next(s for s in audit["planSteps"] if s["id"] == "s3")
    assert s2["optional"] is True
    assert s2["policy"] == dict(maxToolCalls=40, maxTurns=40, tokenBudget=400000, stepTimeoutMs=180000)
    assert s3["target"] == "insight_audit_settle" and s3["dependsOn"] == ["s1", "s2"]
    assert audit["timeoutSeconds"] == 600


def test_card_adapter_strips_worker_protocol():
    from smart_human.agent.core.assets import Assets
    from smart_human.agent.platform_seed import adapt_cards_prompt
    assets = Assets()
    common, _ = assets.prompt("cards/common")
    body, _ = assets.prompt("cards/investigate_card")
    text = adapt_cards_prompt(common.strip() + "\n\n" + body.strip(), card=True)
    assert '"action": "tools"' not in text and '"action": "final"' not in text
    assert "native function calling" in text
    assert "dossier_timeline" in text and "dossier_calc" in text
    assert "t6_propose_finding" not in text and "cards_submit" in text and "t6_rejected" in text
    assert "Submitted" in text


def test_packaging_prompts_use_finding_ids():
    from smart_human.agent.core.assets import Assets
    from smart_human.agent.platform_seed import adapt_cards_prompt
    assets = Assets()
    common, _ = assets.prompt("cards/common")
    for name in ("cards/support", "cards/group", "cards/repeats", "cards/consolidate", "cards/prioritize"):
        body, _ = assets.prompt(name)
        src = body if name == "cards/support" else common.strip() + "\n\n" + body.strip()
        text = adapt_cards_prompt(src, card=False)
        assert "c###" not in text and "c003" not in text, name
        assert "find:" in text, name
