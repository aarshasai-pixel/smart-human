"""Register the insight agent in agent-platform: tools, agents, templates, intents, client (PLATFORM_BUILD_SPEC.md §5-§6,
§9; NEXT_STEPS.md O4-O5).

    python -m smart_human.agent.platform_seed --dry-run                       print every body, write nothing
    python -m smart_human.agent.platform_seed --api https://<af-api> --model gemini-3.1-flash-lite

What it writes, in reference order (POST, or PUT when the row exists, so it can run again after an edit):
  templates  insight_safe (SAFE), insight_probe_done, insight_run_done, insight_send_done (RESPONSE)
  tools      the operations of @arthvit/smart-human-client, flags from the spec's x-agent-platform
  agents     profile_explainer (instructions here); area_investigator, coverage_fill, finding_auditor, insight_writer
             (instructions from prompts/*.md)
  intents    insight_probe (tools only), insight_profile_summary, insight_area_deep, insight_audit_finding,
             insight_write_message, insight_user_run, insight_review, insight_send
  client     smart-human-insights with every tool, and its channel smart-human-insights.batch
An agent whose prompt is still a placeholder is NOT written, nor any intent that uses it: a model with no instructions
must not run on the platform. Those rows appear in the output as skipped.

Safety: the tools are registered from the published package's spec (clients/js/openapi.json), and every operation the
code would register must be in it. A URL with "prod" in it is refused unless --prod.
"""
import argparse
import json
import os
import sys

from smart_human.agent.core.assets import Assets
from smart_human.agent.service.routes import ROUTES

PACKAGE = "@arthvit/smart-human-client"
CLIENT_ID = "smart-human-insights"
CHANNEL = "batch"
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PUBLISHED_SPEC = os.path.join(REPO, "clients", "js", "openapi.json")

PROFILE_EXPLAINER = (
    "You explain to a reviewer what one user's financial profile says right now. Call t2_profile_page first: it returns "
    "the rendered profile page. Then read exact values with t2_fact, and what changed with t2_changes. Cite profile values "
    "as fact: IDs from t2_fact; when the run has only the page (no structured profile), cite page lines as page:<key>#L<n>. State only what the tool results say, with "
    "their as-of dates; every number you write must come from a tool result. A section marked not_built is not modelled "
    "(say so; it does not mean there is nothing). Do not give advice and do not guess. Answer in short plain sentences: "
    "what is known, how fresh it is, and what is missing.")

INVESTIGATOR_SCOPE = (
    "\n\nOn this platform: your step params name one area (area) for ad-hoc deep work. Start with insight_area_brief "
    "for it and work only on that area. Cite profile values as fact: IDs from t2_fact; on a page-only run, cite "
    "profile lines as page:<key>#L<n> from t2_profile_page(section). Read items in full with t1_get before you judge them. "
    "This is a backend workflow with no user-facing answer: never finish with prose. Reserve enough calls for a terminal "
    "tool action. For each supported issue, call t6_propose_finding; when the area has no supported issue, call "
    "record_coverage. Return findings only through t6_propose_finding, and end the area with record_coverage.")
COVERAGE_SCOPE = (
    "\n\nOn this platform: the insight_coverage result you are shown lists the areas that are missing or weak. Work only on "
    "those, and end each with record_coverage.")
AUDITOR_SCOPE = (
    "\n\nOn this platform: your step params name one finding_id. Read it with get_finding, audit that finding on its own "
    "with the cited records, and call submit_verdict exactly once. Keep 2 tool calls in reserve for submit_verdict. "
    "If a check is unfinished, hold with evidence_conflict. Never end on a text answer. Never ask for the investigator transcript.")
WRITER_SCOPE = (
    "\n\nOn this platform: your step params name one finding_id. Read it with get_finding and call submit_message once "
    "for that finding.")

INVESTIGATOR_TOOLS = ["insight_area_brief", "insight_investigator_brief", "t1_facets", "t1_search", "t1_get", "t1_count",
                      "t1_timeline", "t2_outline", "t2_section", "t2_fact", "t2_changes", "t2_memory", "t2_current_state",
                      "t2_profile_page", "t3_calc", "t3_calc_list", "t3_get", "t4_lookup", "t4_get_ref", "t5_find", "t5_get",
                      "t5_propose", "t6_propose_finding", "get_finding", "record_coverage", "insight_finish"]
PROFILE_TOOLS = ["t2_profile_page", "t2_section", "t2_fact", "t2_changes", "t2_current_state"]


class SeedError(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------- rows
def text(en, hi, hinglish):
    return dict(en=en, hi=hi, hinglish=hinglish)


def templates():
    def response(tid, requires, t):
        return dict(templateId=tid, type="RESPONSE", requires=requires, text=t, buttonLabels=None)
    return [
        dict(templateId="insight_safe", type="SAFE", requires=[], buttonLabels=None,
             text=text("The insight run could not finish. It is recorded for review.",
                       "इनसाइट रन पूरा नहीं हो सका। इसे समीक्षा के लिए दर्ज कर लिया गया है।",
                       "Insight run poora nahi ho saka. Ise review ke liye record kar liya gaya hai.")),
        response("insight_probe_done", ["s1.data.context_id", "s1.data.data_cutoff", "s5.data.needed", "s5.data.covered"],
                 text("Context {s1.data.context_id} is reachable: cut-off {s1.data.data_cutoff}, {s5.data.needed} areas with data, "
                      "{s5.data.covered} covered.",
                      "संदर्भ {s1.data.context_id} उपलब्ध है: कट-ऑफ़ {s1.data.data_cutoff}, डेटा वाले क्षेत्र {s5.data.needed}, "
                      "कवर किए गए {s5.data.covered}।",
                      "Context {s1.data.context_id} reachable hai: cut-off {s1.data.data_cutoff}, data wale areas {s5.data.needed}, "
                      "covered {s5.data.covered}.")),
        response("insight_investigation_queued", ["s2.data.context_id", "s2.data.job"],
                 text("Investigation for {s2.data.context_id} is {s2.data.job}.",
                      "जाँच {s2.data.context_id} {s2.data.job} है।",
                      "Investigation {s2.data.context_id} {s2.data.job} hai.")),
        response("insight_run_done", ["s_close.data.context_id", "s_close.data.findings_ready", "s_close.data.held",
                                      "s_close.data.didnt_finish"],
                 text("Insight run {s_close.data.context_id} is closed: {s_close.data.findings_ready} findings ready for review, "
                      "{s_close.data.held} held, {s_close.data.didnt_finish} items on the did-not-finish list.",
                      "इनसाइट रन {s_close.data.context_id} बंद हुआ: समीक्षा के लिए तैयार निष्कर्ष {s_close.data.findings_ready}, "
                      "रोके गए {s_close.data.held}, अधूरी सूची में {s_close.data.didnt_finish}।",
                      "Insight run {s_close.data.context_id} close ho gaya: review ke liye ready findings {s_close.data.findings_ready}, "
                      "held {s_close.data.held}, did-not-finish list mein {s_close.data.didnt_finish}.")),
        response("insight_send_done", ["s1.data.status", "s1.data.sent"],
                 text("Send step: {s1.data.status}, {s1.data.sent} messages sent.",
                      "भेजने का चरण: {s1.data.status}, भेजे गए संदेश {s1.data.sent}।",
                      "Send step: {s1.data.status}, bheje gaye messages {s1.data.sent}.")),
        response("insight_cards_queued", ["s2.data.facts", "s_build.data.cards"],
                 text("Cards run for {s2.data.facts} facts: {s_build.data.cards} cards queued.",
                      "कार्ड रन: {s2.data.facts} तथ्य पढ़े, {s_build.data.cards} कार्ड कतार में।",
                      "Cards run: {s2.data.facts} facts padhe, {s_build.data.cards} cards queue mein.")),
    ]


SUBMIT_LINE = ("Submit that object as `result` through `cards_submit`, written as one JSON string that starts with {, "
               "with the stage and part from the loaded input. Do not answer in prose.")
SUBMITTED_LINE = ("After cards_submit answers ok, finish with the single word Submitted. "
                  "Write no numbers, dates or advice in that final text.")
COMMON_RETURN = "Return one JSON object only, exactly in the shape asked for."
CARD_TOOL_MAP = (
    ('"tool": "timeline"', '"tool": "dossier_timeline"'),
    ('"tool": "ledger"', '"tool": "dossier_ledger"'),
    ('"tool": "calc"', '"tool": "dossier_calc"'),
    ('"tool": "reference"', '"tool": "dossier_reference"'),
    ('"tool": "facts"', '"tool": "dossier_facts"'),
    ("use timeline, ledger or facts", "use dossier_timeline, dossier_ledger or dossier_facts"),
    ("price the move with calc", "price the move with dossier_calc"),
    ("avoided (calc)", "avoided (dossier_calc)"),
    ("records with calc", "records with dossier_calc"),
    ("from facts, calc or a public value", "from dossier_facts, dossier_calc or a public value"),
    ("over ids with the calc tool", "over ids with dossier_calc"),
    ("the timeline shows", "dossier_timeline shows"),
    ("the account's timeline and", "dossier_timeline of the account and"),
    ("- facts {", "- dossier_facts {"),
    ("- timeline {", "- dossier_timeline {"),
    ("- ledger {", "- dossier_ledger {"),
    ("- calc {", "- dossier_calc {"),
    ("- reference {", "- dossier_reference {"),
    ("- your final answer: code checks a yes or uncertain candidate and stores it as the finding; a rejected card "
     "comes back with the problem list",
     "- cards_submit: hand in the final card answer; code checks a yes or uncertain candidate and stores it as the "
     "finding, or records why for a no; t6_rejected lists the problems to fix before you submit again"),
)
CARD_PROTOCOL = (
    "Each turn return either\n"
    '{"reasoning": "...", "action": "tools", "calls": [{"tool": "timeline", "args": {"item": "..."}}, '
    '{"tool": "calc", "args": {"formula": "..."}}]}\n'
    "or, when done,\n"
    '{"reasoning": "...", "action": "final", "answer": "yes|no|uncertain", "confidence": "high|medium|low",\n'
    ' "own_questions": [{"type": "money|protection", "q": "your question", "answer": "what the tools showed, with ids"}],\n'
    ' "candidate": {candidate insight (shape above) when the answer is yes or uncertain, else null},\n'
    ' "question": "the one missing piece only the person can give, or null", '
    '"why_no": "for no: which fact met the kill condition"}'
)
CARD_PLATFORM_PROTOCOL = (
    "Call tools with native function calling, using the names listed above. You may call several tools in one turn.\n"
    "cards_submit is the only way to finish a card. When the investigation is done, submit this object as result "
    "through cards_submit, written as one JSON string, with the part shown in your loaded input (the card id). "
    "For yes or uncertain, code checks the candidate and stores it as the finding; if the answer is t6_rejected, "
    "fix the listed problems and submit again. Keep at least 2 tool calls for cards_submit:\n"
    '{"reasoning": "...", "answer": "yes|no|uncertain", "confidence": "high|medium|low",\n'
    ' "own_questions": [{"type": "money|protection", "q": "your question", "answer": "what the tools showed, with ids"}],\n'
    ' "candidate": {candidate insight (shape above) when the answer is yes or uncertain, else null},\n'
    ' "question": "the one missing piece only the person can give, or null", '
    '"why_no": "for no: which fact met the kill condition"}'
)


def adapt_cards_prompt(text, card=False):
    """Worker prompt -> platform instructions. Fails if a rewritten line has changed."""
    if COMMON_RETURN not in text and "Return:" not in text and "return either" not in text:
        raise SeedError("cards prompt is missing the Return line the adapter rewrites")
    out = text.replace(COMMON_RETURN, SUBMIT_LINE)
    if "Return:" in out:
        out = out.replace("Return:", SUBMIT_LINE + "\nThe object shape:", 1)
    if card:
        if CARD_PROTOCOL not in out:
            raise SeedError("investigate_card prompt is missing the tools/final protocol the adapter rewrites")
        out = out.replace(CARD_PROTOCOL, CARD_PLATFORM_PROTOCOL)
        for src, dst in CARD_TOOL_MAP:
            out = out.replace(src, dst)
        if '"action": "tools"' in out or '"action": "final"' in out:
            raise SeedError("investigate_card adapter left the worker tools/final protocol in the platform prompt")
        out += ("\n\nOn this platform call the tools by those names. When the investigation is done, submit the final "
                "object as result through cards_submit with stage card and the part from the loaded input.")
    if SUBMITTED_LINE not in out:
        out = out.rstrip() + "\n\n" + SUBMITTED_LINE
    return out


def tools(spec):
    from smart_human.agent.tools.descriptions import load
    descriptions = load()
    out = []
    for path, item in spec["paths"].items():
        op = item["post"]
        x = op["x-agent-platform"]
        text = descriptions.get(x["toolId"])
        if not text:
            raise SeedError(f"no tool description for {x['toolId']} in tool_descriptions_v1.json")
        out.append(dict(toolId=x["toolId"], source=dict(package=PACKAGE, apiVersion="v1", operationId=op["operationId"]),
                        description=text, requiresApproval=False, approvalTemplateId=None, timeoutMs=x["timeoutMs"],
                        cacheable=x["cacheable"], sideEffect=x["sideEffect"]))
    return out


def agents(assets, model):
    """-> (rows, skipped): an agent whose prompt is a placeholder is skipped."""
    audit_cap = int((assets.json("investigator_cards_v1.json").get("platform_max_output_tokens") or {}).get("audit") or 0) or None

    def agent(aid, instructions, tool_ids, thinking, cap=None):
        return dict(agentId=aid, instructions=instructions, modelId=model, toolIds=tool_ids, webSearch=False, thinking=thinking,
                    maxOutputTokens=cap)
    rows, skipped = [agent("profile_explainer", PROFILE_EXPLAINER, PROFILE_TOOLS, None)], []
    roles = assets.json("roles.toml")
    for aid, role, suffix, tool_ids, thinking in (
            ("area_investigator", "investigator", INVESTIGATOR_SCOPE, INVESTIGATOR_TOOLS, "medium"),
            ("coverage_fill", "investigator", COVERAGE_SCOPE, INVESTIGATOR_TOOLS, "medium"),
            ("finding_auditor", "auditor", AUDITOR_SCOPE, list(roles["auditor"]["tools"]), "medium"),
            ("insight_writer", "writer", WRITER_SCOPE, list(roles["writer"]["tools"]), "low")):
        if assets.prompt_is_placeholder(role):
            skipped.append(dict(entity="agents", id=aid, why=f"prompts/{role}.md is a placeholder"))
            continue
        rows.append(agent(aid, assets.prompt(role)[0].strip() + suffix, tool_ids, thinking,
                          audit_cap if role == "auditor" else None))
    cards_rows, cards_skipped = cards_agents(assets, model)
    return rows + cards_rows, skipped + cards_skipped


def cards_agents(assets, model):
    lim = assets.json("investigator_cards_v1.json")
    roles = assets.json("roles.toml")
    budgets = lim.get("platform_max_output_tokens") or {}
    rows, skipped = [], []
    specs = (
        ("cards_understand", "cards/understand", "cards_stage", False, "stage"),
        ("cards_sweep", "cards/sweep", "cards_stage", False, "stage"),
        ("cards_explore", "cards/explore", "cards_stage", False, "stage"),
        ("cards_specialist", "cards/hunch_deep", "cards_stage", False, "stage"),
        ("card_investigator", "cards/investigate_card", "card", True, "card"),
        ("cards_gap", "cards/gap", "cards_stage", False, "stage"),
        ("finding_support", "cards/support", "finding_support", False, "support"),
        ("cards_group", "cards/group", "cards_stage", False, "stage"),
        ("cards_repeats", "cards/repeats", "cards_stage", False, "stage"),
        ("cards_consolidate", "cards/consolidate", "cards_stage", False, "stage"),
        ("cards_prioritize", "cards/prioritize", "cards_stage", False, "stage"),
    )
    common_missing = assets.prompt_is_placeholder("cards/common")
    for aid, prompt, role, card, kind in specs:
        if common_missing or assets.prompt_is_placeholder(prompt):
            skipped.append(dict(entity="agents", id=aid, why=f"prompts/{prompt}.md is a placeholder"))
            continue
        common, _ = assets.prompt("cards/common")
        body, _ = assets.prompt(prompt)
        text = adapt_cards_prompt((common.strip() + "\n\n" + body.strip()) if role != "finding_support" else body.strip(),
                                  card=card)
        tool_ids = list((roles.get(role) or {}).get("tools") or [])
        rows.append(dict(agentId=aid, instructions=text, modelId=model, toolIds=tool_ids, webSearch=False,
                         thinking="low" if kind == "support" else "medium",
                         maxOutputTokens=int(budgets.get(kind) or 8000)))
    return rows, skipped


def step(sid, kind, target, depends=(), optional=True, policy=None, **params):
    row = dict(id=sid, type=kind, target=target, dependsOn=list(depends), optional=optional, params=params)
    if policy:
        row["policy"] = policy
    return row


def ctx_param():
    return {"body.context_id": "{inputs.context_id}"}


def intents(groups, have_agents=None, assets=None):
    have_agents = set(have_agents or ())
    def intent(iid, description, plan, response=None, timeout=600):
        return dict(intentId=iid, description=description, timeoutSeconds=timeout, planSteps=plan, responseTemplateId=response,
                    complianceTemplateId=None, safeTemplateId="insight_safe")
    user_run = [step("s1", "TOOL", "insight_context", optional=False, **ctx_param()),
                step("s2", "TOOL", "insight_investigate_start", ["s1"], optional=False, **ctx_param())]
    # Template plans have no loops: auditor and writer run as one intent per finding (H14). Review only closes.
    review = [step("s_close", "TOOL", "insight_close", optional=False, **ctx_param())]
    return [
        intent("insight_probe", "Wiring check of the smart-human insight tools for one prepared context; no model involved",
               [step("s1", "TOOL", "insight_context", optional=False, **ctx_param()),
                step("s2", "TOOL", "insight_load_profile", ["s1"], optional=False, **ctx_param()),
                step("s3", "TOOL", "t1_facets", ["s1"], optional=False, **ctx_param(), **{"body.by": "source"}),
                step("s4", "TOOL", "insight_area_brief", ["s1"], optional=False, **ctx_param(), **{"body.group": "cross"}),
                step("s5", "TOOL", "insight_coverage", ["s1", "s2", "s3", "s4"], optional=False, **ctx_param())],
               "insight_probe_done", 120),
        intent("insight_profile_summary", "What one user's profile says now, for a reviewer, from a prepared insight context",
               [step("s1", "TOOL", "insight_context", optional=False, **ctx_param()),
                step("s2", "TOOL", "t2_profile_page", ["s1"], optional=False, **ctx_param()),
                step("s3", "AGENT", "profile_explainer", ["s1", "s2"], optional=False)], None, 300),
        intent("insight_area_deep", "Investigate one area of a prepared insight context again",
               [step("s1", "TOOL", "insight_context", optional=False, **ctx_param()),
                step("s2", "AGENT", "area_investigator", ["s1"], optional=False, area="{inputs.area}",
                     policy=dict(maxToolCalls=40, maxTurns=40, tokenBudget=400000, stepTimeoutMs=180000),
                     **{"body._step": "area_investigator"})], None, 600),
        intent("insight_audit_finding", "Audit one finding of a prepared insight context",
               [step("s1", "TOOL", "get_finding", optional=False, **ctx_param(), **{"body.finding_id": "{inputs.finding_id}"}),
                step("s2", "AGENT", "finding_auditor", ["s1"], optional=True, finding_id="{inputs.finding_id}",
                     policy=dict(maxToolCalls=40, maxTurns=40, tokenBudget=400000, stepTimeoutMs=180000),
                     **{"body._step": "finding_auditor"}),
                step("s3", "TOOL", "insight_audit_settle", ["s1", "s2"], optional=False, **ctx_param(),
                     **{"body.finding_id": "{inputs.finding_id}"})], None, 600),
        intent("insight_write_message", "Write the message for one passed finding of a prepared insight context",
               [step("s1", "TOOL", "get_finding", optional=False, **ctx_param(), **{"body.finding_id": "{inputs.finding_id}"}),
                step("s2", "AGENT", "insight_writer", ["s1"], optional=False, finding_id="{inputs.finding_id}",
                     **{"body._step": "insight_writer"})], None, 300),
        intent("insight_user_run", "Start the insight run for one user: read the context, then queue the investigator (sessions by default, cards when the worker is switched)",
               user_run, "insight_investigation_queued", 120),
        intent("insight_review", "After the investigator and per-finding audits: close the run for review",
               review, "insight_run_done", 600),
        # The messages are written beforehand, one insight_write_message request per approved finding (no loops in a plan).
        intent("insight_send", "After human review and one insight_write_message per approved finding: send the written messages",
               [step("s1", "TOOL", "insight_send", optional=False, **ctx_param())], "insight_send_done", 600),
    ] + cards_intents(assets)


def _cards_policy(kind, lim):
    budget = (lim.get("platform_token_budget") or {}).get(kind) or 200000
    if kind == "card":
        turns = int(lim.get("card_max_turns") or 8) + int(lim.get("card_uncertain_turns") or 2)
        calls = int(lim.get("card_tool_calls") or 12)
        timeout = 240000
    elif kind == "support":
        turns, calls, timeout = 3, 2, 120000
    elif kind == "sweep":
        turns, calls, timeout = 4, 3, 150000
    elif kind == "specialist":
        turns, calls, timeout = 4, 3, 210000
    elif kind == "prioritize":
        turns, calls, timeout = 3, 3, 180000
    else:
        turns, calls, timeout = 3, 3, 120000
    return dict(maxTurns=turns, maxToolCalls=calls, tokenBudget=int(budget), stepTimeoutMs=timeout)


STAGE_OF_AGENT = dict(cards_understand="understand", cards_sweep="sweep", cards_explore="explore",
                      cards_specialist="specialist", card_investigator="card", cards_gap="gap",
                      finding_support="support", cards_group="group", cards_repeats="repeats",
                      cards_consolidate="consolidate", cards_prioritize="prioritize")


def with_reply_handins(steps):
    """After every cards stage agent, a TOOL step hands the agent's final reply to cards_submit; it stores the
    answer only when the agent did not call cards_submit itself (a model that answers in text instead of calling
    the tool no longer stalls the chain). Steps that followed the agent also wait for its hand-in."""
    out, handin = [], {}
    for s in steps:
        out.append(s)
        stage = STAGE_OF_AGENT.get(s["target"]) if s["type"] == "AGENT" else None
        if not stage:
            continue
        hid = f"{s['id']}h"
        params = dict(ctx_param(), **{"body.stage": stage, "body.result": "{steps.%s.output}" % s["id"],
                                      "body.from_reply": "true"})
        if s["params"].get("part"):
            params["body.part"] = s["params"]["part"]
        out.append(step(hid, "TOOL", "cards_submit", [s["id"]], optional=True, **params))
        handin[s["id"]] = hid
    for s in out:
        if s["type"] == "TOOL" and s["target"] == "cards_submit" and s["id"].endswith("h"):
            continue
        extra = [handin[d] for d in s["dependsOn"] if d in handin and handin[d] not in s["dependsOn"]]
        s["dependsOn"] = s["dependsOn"] + extra
    return out


def cards_intents(assets=None):
    from smart_human.agent.core.assets import Assets
    assets = assets or Assets()
    try:
        lim = assets.json("investigator_cards_v1.json")
        catalogue = (assets.json("catalogue.json") or {}).get("entries") or []
        lenses = (assets.json("lenses.json") or {}).get("lenses") or []
    except Exception:
        return []
    timeout = int(lim.get("stage_deadline_seconds") or 900)
    size = int(lim.get("sweep_batch_size") or 10)
    n_batches = (len(catalogue) + size - 1) // size if catalogue else 0
    groups = list(lim.get("specialist_groups") or [])

    def intent(iid, description, plan, response=None):
        return dict(intentId=iid, description=description, timeoutSeconds=timeout, planSteps=plan,
                    responseTemplateId=response, complianceTemplateId=None, safeTemplateId="insight_safe")

    run = [step("s1", "TOOL", "insight_context", optional=False, **ctx_param()),
           step("s2", "TOOL", "insight_dossier_build", ["s1"], optional=False, **ctx_param()),
           step("s3", "TOOL", "cards_input", ["s2"], optional=False, **ctx_param(), **{"body.stage": "understand"}),
           step("s4", "AGENT", "cards_understand", ["s3"], optional=False,
                policy=_cards_policy("stage", lim), **{"body._step": "cards_understand"})]
    sweep_agents, explore_agents = [], []
    for i in range(n_batches):
        part = f"b{i + 1}"
        inn, ag = f"sw{i + 1}i", f"sw{i + 1}a"
        run.append(step(inn, "TOOL", "cards_input", ["s4"], optional=False, **ctx_param(),
                        **{"body.stage": "sweep", "body.part": part}))
        run.append(step(ag, "AGENT", "cards_sweep", [inn], optional=False, stage="sweep", part=part,
                        policy=_cards_policy("sweep", lim), **{"body._step": "cards_sweep"}))
        sweep_agents.append(ag)
    for i, lens in enumerate(lenses):
        inn, ag = f"ln{i + 1}i", f"ln{i + 1}a"
        run.append(step(inn, "TOOL", "cards_input", ["s4"], optional=False, **ctx_param(),
                        **{"body.stage": "explore", "body.part": lens["id"]}))
        run.append(step(ag, "AGENT", "cards_explore", [inn], optional=False, stage="explore", part=lens["id"],
                        policy=_cards_policy("stage", lim), **{"body._step": "cards_explore"}))
        explore_agents.append(ag)
    spec_deps = sweep_agents + explore_agents or ["s4"]
    spec_agents = []
    for i, gid in enumerate(groups):
        inn, ag = f"sp{i + 1}i", f"sp{i + 1}a"
        run.append(step(inn, "TOOL", "cards_input", spec_deps, optional=False, **ctx_param(),
                        **{"body.stage": "specialist", "body.part": gid}))
        run.append(step(ag, "AGENT", "cards_specialist", [inn], optional=False, stage="specialist", part=gid,
                        policy=_cards_policy("specialist", lim), **{"body._step": "cards_specialist"}))
        spec_agents.append(ag)
    run.append(step("s_build", "TOOL", "insight_cards_build", spec_agents or spec_deps, optional=False, **ctx_param(),
                    **{"body.round": "first"}))

    def fan(stage, agent, kind, settle_stage, input_keys):
        params_in = dict(ctx_param(), **{"body.stage": stage})
        params_settle = dict(ctx_param(), **{"body.stage": settle_stage})
        for src, dst in input_keys:
            params_in[dst] = src
            params_settle["body.item"] = src if dst.endswith("part") or dst.endswith("item") else params_settle.get("body.item")
        return params_in, params_settle

    card = [step("s1", "TOOL", "cards_input", optional=False, **ctx_param(),
                 **{"body.stage": "card", "body.part": "{inputs.card_id}"}),
            step("s2", "AGENT", "card_investigator", ["s1"], optional=True, stage="card", part="{inputs.card_id}",
                 policy=_cards_policy("card", lim), **{"body._step": "card_investigator"}),
            step("s3", "TOOL", "insight_settle", ["s1", "s2"], optional=False, **ctx_param(),
                 **{"body.stage": "card", "body.item": "{inputs.card_id}"})]
    gap = [step("s1", "TOOL", "cards_input", optional=False, **ctx_param(), **{"body.stage": "gap"}),
           step("s2", "AGENT", "cards_gap", ["s1"], optional=True,
                policy=_cards_policy("stage", lim), **{"body._step": "cards_gap"}),
           step("s3", "TOOL", "insight_cards_build", ["s1", "s2"], optional=False, **ctx_param(),
                **{"body.round": "gap"})]
    support = [step("s1", "TOOL", "cards_input", optional=False, **ctx_param(),
                    **{"body.stage": "support", "body.part": "{inputs.batch}"}),
               step("s2", "AGENT", "finding_support", ["s1"], optional=True, stage="support", part="{inputs.batch}",
                    policy=_cards_policy("support", lim), **{"body._step": "finding_support"}),
               step("s3", "TOOL", "insight_settle", ["s1", "s2"], optional=False, **ctx_param(),
                    **{"body.stage": "support", "body.item": "{inputs.batch}"})]
    group = [step("s1", "TOOL", "cards_input", optional=False, **ctx_param(), **{"body.stage": "group"}),
             step("s2", "AGENT", "cards_group", ["s1"], optional=True,
                  policy=_cards_policy("stage", lim), **{"body._step": "cards_group"}),
             step("s3", "TOOL", "insight_stories_build", ["s1", "s2"], optional=False, **ctx_param(),
                  **{"body.pass": "group"})]
    repeats = [step("s1", "TOOL", "cards_input", optional=False, **ctx_param(), **{"body.stage": "repeats"}),
               step("s2", "AGENT", "cards_repeats", ["s1"], optional=True,
                    policy=_cards_policy("stage", lim), **{"body._step": "cards_repeats"}),
               step("s3", "TOOL", "insight_stories_build", ["s1", "s2"], optional=False, **ctx_param(),
                    **{"body.pass": "repeats"})]
    consolidate = [step("s1", "TOOL", "cards_input", optional=False, **ctx_param(),
                        **{"body.stage": "consolidate", "body.part": "{inputs.story}"}),
                   step("s2", "AGENT", "cards_consolidate", ["s1"], optional=True, stage="consolidate",
                        part="{inputs.story}",
                        policy=_cards_policy("stage", lim), **{"body._step": "cards_consolidate"}),
                   step("s3", "TOOL", "insight_consolidate_check", ["s1", "s2"], optional=False, **ctx_param(),
                        **{"body.story": "{inputs.story}"}),
                   step("s4", "TOOL", "insight_settle", ["s1", "s2", "s3"], optional=False, **ctx_param(),
                        **{"body.stage": "consolidate_{inputs.pass}", "body.item": "{inputs.story}"})]
    prioritize = [step("s1", "TOOL", "insight_tier0", optional=False, **ctx_param()),
                  step("s2", "TOOL", "cards_input", ["s1"], optional=False, **ctx_param(), **{"body.stage": "prioritize"}),
                  step("s3", "AGENT", "cards_prioritize", ["s2"], optional=True,
                       policy=_cards_policy("prioritize", lim), **{"body._step": "cards_prioritize"}),
                  step("s4", "TOOL", "insight_order", ["s2", "s3"], optional=False, **ctx_param()),
                  step("s5", "TOOL", "insight_audit_queue", ["s4"], optional=False, **ctx_param())]
    run, card, gap, support, group, repeats, consolidate, prioritize = (
        with_reply_handins(p) for p in (run, card, gap, support, group, repeats, consolidate, prioritize))
    return [
        intent("insight_cards_run", "Start a platform cards run: dossier, breadth, specialists, then queue cards",
               run, "insight_cards_queued"),
        intent("insight_card", "Investigate one cards-engine card", card, None),
        intent("insight_cards_gap", "Gap pass after the first card round", gap, None),
        intent("insight_support_batch", "Support-check one batch of open findings", support, None),
        intent("insight_group", "Group open findings into stories", group, None),
        intent("insight_repeats", "Regroup remaining findings after consolidation", repeats, None),
        intent("insight_consolidate", "Consolidate one story", consolidate, None),
        intent("insight_prioritize", "Tier0, order, and queue audits", prioritize, None),
    ]


def client(tool_ids, response_topic):
    return (dict(clientId=CLIENT_ID, responseTopic=response_topic, tools=sorted(tool_ids)),
            dict(channelId=f"{CLIENT_ID}.{CHANNEL}", clientId=CLIENT_ID, channel=CHANNEL, tools=None))


def plan(model, response_topic, assets=None, spec=None):
    """Everything the seed writes: [(entity, id_field, row)], plus what it skips."""
    assets = assets or Assets()
    spec = spec or load_published_spec()
    from smart_human.agent.core.assets import AREAS
    groups = []
    for a in assets.json(AREAS).get("areas") or []:
        g = a.get("group")
        if g and g not in groups:
            groups.append(g)
    agent_rows, skipped = agents(assets, model)
    have_agents = {a["agentId"] for a in agent_rows}
    intent_rows = []
    for i in intents(groups, have_agents, assets):
        missing = sorted({s["target"] for s in i["planSteps"] if s["type"] == "AGENT"} - have_agents)
        if missing:
            skipped.append(dict(entity="intents", id=i["intentId"], why=f"needs agent(s) not written: {', '.join(missing)}"))
        else:
            intent_rows.append(i)
    tool_rows = tools(spec)
    c, ch = client([t["toolId"] for t in tool_rows], response_topic)
    rows = ([("templates", "templateId", t) for t in templates()] + [("tools", "toolId", t) for t in tool_rows]
            + [("agents", "agentId", a) for a in agent_rows] + [("intents", "intentId", i) for i in intent_rows]
            + [("clients", "clientId", c), ("client-channels", "channelId", ch)])
    return rows, skipped


def load_published_spec(path=PUBLISHED_SPEC):
    """The spec of the published package; every operation the code registers must be in it."""
    with open(path, encoding="utf-8") as fh:
        spec = json.load(fh)
    ops = {op["operationId"] for item in spec["paths"].values() for op in item.values()}
    missing = [r.operation_id for r in ROUTES if r.operation_id not in ops]
    if missing:
        raise SeedError(f"operations not in the published spec {path}: {', '.join(missing)}; publish a new package version first")
    return spec


# ---------------------------------------------------------------------------------------------------------- writing
class Api:
    def __init__(self, base, token=None):
        import requests
        self.base, self.http = base.rstrip("/"), requests.Session()
        self.http.headers.update({"content-type": "application/json", "gs-user-id": "smart-human-seed"})
        if token:
            self.http.headers["authorization"] = f"Bearer {token}"

    def call(self, method, path, body=None):
        r = self.http.request(method, f"{self.base}/v1/config/{path}", data=None if body is None else json.dumps(body), timeout=30)
        return r.status_code, r.text

    def upsert(self, entity, rid, row):
        status, txt = self.call("POST", entity, row)
        if status == 409:
            status, txt = self.call("PUT", f"{entity}/{rid}", row)
        if status >= 300:
            raise SeedError(f"{entity}/{rid}: HTTP {status} {txt[:500]}")
        return status


def main(argv=None):
    ap = argparse.ArgumentParser(description="Register the insight agent's tools, agents, templates, intents and client in agent-platform.")
    ap.add_argument("--api", help="agent-platform API base URL (staging)")
    ap.add_argument("--model", default="gemini-3.1-flash-lite", help="modelId every agent uses; must exist in the platform")
    ap.add_argument("--response-topic", default=None, help="Kafka topic for the client's responses (none: HTTP only)")
    ap.add_argument("--token", default=os.environ.get("AF_TOKEN"), help="bearer token, if the config API needs one (or AF_TOKEN)")
    ap.add_argument("--dry-run", action="store_true", help="print the bodies, write nothing")
    ap.add_argument("--prod", action="store_true", help="allow a URL that looks like production")
    a = ap.parse_args(argv)
    try:
        rows, skipped = plan(a.model, a.response_topic)
    except SeedError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    if a.dry_run or not a.api:
        print(json.dumps(dict(write=[dict(entity=e, id=r[k], body=r) for e, k, r in rows], skipped=skipped), indent=1, ensure_ascii=False))
        if not a.api and not a.dry_run:
            print("no --api given: printed only", file=sys.stderr)
        return 0
    if "prod" in a.api.lower() and not a.prod:
        print("refused: the URL looks like production; pass --prod if that is meant", file=sys.stderr)
        return 2
    api = Api(a.api, a.token)
    status, txt = api.call("GET", f"models/{a.model}")
    if status != 200:
        print(f"refused: model {a.model} not found in the platform (HTTP {status}): {txt[:200]}", file=sys.stderr)
        return 2
    try:
        for entity, k, row in rows:
            api.upsert(entity, row[k], row)
            print(f"seeded {entity}/{row[k]}")
    except SeedError as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 1
    for s in skipped:
        print(f"skipped {s['entity']}/{s['id']}: {s['why']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
