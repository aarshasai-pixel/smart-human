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
    "Return findings only through t6_propose_finding, and end the area with record_coverage.")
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
                      "t5_propose", "t6_propose_finding", "record_coverage", "insight_finish"]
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
    ]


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
    def agent(aid, instructions, tool_ids, thinking):
        return dict(agentId=aid, instructions=instructions, modelId=model, toolIds=tool_ids, webSearch=False, thinking=thinking,
                    maxOutputTokens=None)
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
        rows.append(agent(aid, assets.prompt(role)[0].strip() + suffix, tool_ids, thinking))
    return rows, skipped


def step(sid, kind, target, depends=(), optional=True, policy=None, **params):
    row = dict(id=sid, type=kind, target=target, dependsOn=list(depends), optional=optional, params=params)
    if policy:
        row["policy"] = policy
    return row


def ctx_param():
    return {"body.context_id": "{inputs.context_id}"}


def intents(groups, have_agents=None):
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
    for i in intents(groups, have_agents):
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
