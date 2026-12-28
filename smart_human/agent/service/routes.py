"""The route table: every tool the platform may call (PLATFORM_BUILD_SPEC.md §3 and §4).

One row per tool: registry tool name (= the platform toolId), OpenAPI operationId, POST path, and the platform flags
(sideEffect, cacheable, timeoutMs). The HTTP app, the OpenAPI generator (api_spec.py) and the platform seed read this
table, so a tool cannot be served, described and registered three different ways.
Every operation is POST with a JSON body (the tool's parameters plus an optional context_id) and answers 200.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    tool: str
    operation_id: str
    path: str
    side_effect: bool = False
    cacheable: bool = True
    timeout_ms: int = 10000
    group: str = ""          # OpenAPI tag
    plan_only: bool = False  # a code step: plan TOOL steps call it, no agent gets it


def _r(tool, op, path, group, side_effect=False, cacheable=True, timeout_ms=10000, plan_only=False):
    return Route(tool, op, f"/v1/insight/{path}", side_effect, cacheable, timeout_ms, group, plan_only)


ROUTES = (
    _r("insight_context", "insightContext", "context/get", "context", cacheable=False),
    _r("insight_load_profile", "insightLoadProfile", "profile/load", "context", timeout_ms=15000),
    _r("insight_area_brief", "insightAreaBrief", "areas/brief", "context", cacheable=False, timeout_ms=15000),
    _r("insight_investigator_brief", "insightInvestigatorBrief", "investigator/brief", "context", cacheable=False, timeout_ms=15000),
    _r("insight_finish", "insightFinish", "investigator/finish", "findings", side_effect=True, cacheable=False, timeout_ms=15000),
    _r("insight_investigate_start", "insightInvestigateStart", "investigator/start", "steps", side_effect=True, cacheable=False,
       timeout_ms=15000, plan_only=True),
    # T1 raw data
    _r("t1_facets", "t1Facets", "raw/facets", "raw"),
    _r("t1_search", "t1Search", "raw/search", "raw"),
    _r("t1_get", "t1Get", "raw/get", "raw"),
    _r("t1_count", "t1Count", "raw/count", "raw", cacheable=False),
    _r("t1_timeline", "t1Timeline", "raw/timeline", "raw"),
    # T2 profile
    _r("t2_outline", "t2Outline", "profile/outline", "profile"),
    _r("t2_section", "t2Section", "profile/section", "profile"),
    _r("t2_fact", "t2Fact", "profile/fact", "profile"),
    _r("t2_changes", "t2Changes", "profile/changes", "profile"),
    _r("t2_memory", "t2Memory", "profile/memory", "profile"),
    _r("t2_current_state", "t2CurrentState", "profile/current-state", "profile"),
    _r("t2_profile_page", "t2ProfilePage", "profile/page", "profile"),
    _r("dossier_facts", "dossierFacts", "dossier/facts", "profile", timeout_ms=5000),
    _r("dossier_timeline", "dossierTimeline", "dossier/timeline", "profile", timeout_ms=5000),
    _r("dossier_ledger", "dossierLedger", "dossier/ledger", "profile", timeout_ms=5000),
    _r("dossier_calc", "dossierCalc", "dossier/calc", "calc", timeout_ms=5000),
    _r("dossier_reference", "dossierReference", "dossier/reference", "reference", timeout_ms=5000),
    _r("cards_input", "cardsInput", "cards/input", "steps", cacheable=False, timeout_ms=15000, plan_only=True),
    _r("cards_submit", "cardsSubmit", "cards/submit", "findings", side_effect=True, cacheable=False, timeout_ms=30000),
    # T3 calculator
    _r("t3_calc", "t3Calc", "calc/run", "calc", cacheable=False),
    _r("t3_calc_list", "t3CalcList", "calc/list", "calc", timeout_ms=5000),
    _r("t3_get", "t3Get", "calc/get", "calc", timeout_ms=5000),
    # T4 reference
    _r("t4_lookup", "t4Lookup", "reference/lookup", "reference", side_effect=True, cacheable=False, timeout_ms=60000),
    _r("t4_get_ref", "t4GetRef", "reference/get", "reference", timeout_ms=5000),
    # T5 how-to
    _r("t5_find", "t5Find", "howto/find", "howto", timeout_ms=5000),
    _r("t5_get", "t5Get", "howto/get", "howto", timeout_ms=5000),
    _r("t5_propose", "t5Propose", "howto/propose", "howto", side_effect=True, cacheable=False),
    # T6 and the runtime tools
    _r("t6_propose_finding", "t6ProposeFinding", "findings/propose", "findings", side_effect=True, cacheable=False, timeout_ms=30000),
    _r("record_coverage", "recordCoverage", "coverage/record", "findings", side_effect=True, cacheable=False, timeout_ms=5000),
    _r("get_finding", "getFinding", "findings/get", "findings", cacheable=False, timeout_ms=5000),
    _r("list_findings", "listFindings", "findings/list", "findings", cacheable=False, timeout_ms=5000),
    _r("submit_verdict", "submitVerdict", "findings/verdict", "findings", side_effect=True, cacheable=False, timeout_ms=5000),
    _r("submit_message", "submitMessage", "messages/submit", "findings", side_effect=True, cacheable=False, timeout_ms=5000),
    # code steps
    _r("insight_coverage", "insightCoverage", "steps/coverage", "steps", side_effect=True, cacheable=False, timeout_ms=30000, plan_only=True),
    _r("insight_dedupe_tier0", "insightDedupeTier0", "steps/dedupe", "steps", side_effect=True, cacheable=False, timeout_ms=60000, plan_only=True),
    _r("insight_safety_order", "insightSafetyOrder", "steps/safety", "steps", side_effect=True, cacheable=False, timeout_ms=60000, plan_only=True),
    _r("insight_audit_settle", "insightAuditSettle", "steps/audit-settle", "steps", side_effect=True, cacheable=False,
       timeout_ms=15000, plan_only=True),
    _r("insight_close", "insightClose", "steps/close", "steps", side_effect=True, cacheable=False, timeout_ms=30000, plan_only=True),
    _r("insight_send", "insightSend", "steps/send", "steps", side_effect=True, cacheable=False, timeout_ms=30000, plan_only=True),
    _r("insight_dossier_build", "insightDossierBuild", "steps/dossier", "steps", side_effect=True, cacheable=False,
       timeout_ms=60000, plan_only=True),
    _r("insight_cards_build", "insightCardsBuild", "steps/cards-build", "steps", side_effect=True, cacheable=False,
       timeout_ms=60000, plan_only=True),
    _r("insight_settle", "insightSettle", "steps/settle", "steps", side_effect=True, cacheable=False,
       timeout_ms=15000, plan_only=True),
    _r("insight_stories_build", "insightStoriesBuild", "steps/stories", "steps", side_effect=True, cacheable=False,
       timeout_ms=30000, plan_only=True),
    _r("insight_consolidate_check", "insightConsolidateCheck", "steps/consolidate-check", "steps", side_effect=True,
       cacheable=False, timeout_ms=30000, plan_only=True),
    _r("insight_tier0", "insightTier0", "steps/tier0", "steps", side_effect=True, cacheable=False,
       timeout_ms=60000, plan_only=True),
    _r("insight_order", "insightOrder", "steps/order", "steps", side_effect=True, cacheable=False,
       timeout_ms=30000, plan_only=True),
    _r("insight_audit_queue", "insightAuditQueue", "steps/audit-queue", "steps", side_effect=True, cacheable=False,
       timeout_ms=30000, plan_only=True),
)

BY_PATH = {r.path: r for r in ROUTES}
BY_TOOL = {r.tool: r for r in ROUTES}
