"""Step 0 · Start (00_SYSTEM §3, §7). The orchestrator has taken the user lock and created the Run; this step records
the limits and the placeholders known so far, and checks every asset file loads and passes its schema check."""

from smart_human.agent.core.assets import AREAS

ASSETS = (AREAS, "area_rules_v1.json", "area_rules_sources_v1.json", "label_crosswalk_v1.json", "howto_v1.json",
          "profile_warnings_v1.json", "profile_keys_v1.json", "domains_v1.json", "institution_keys_v1.jsonl",
          "limits.toml", "limits_local.toml", "roles.toml", "current_state_rules.json", "person_rules.json")
PROMPTS = ("investigator", "auditor", "writer", "verify_support", "t4_lookup")


def run(ctx):
    for a in ASSETS:
        ctx.assets.json(a)
    for p in PROMPTS:
        ctx.assets.prompt(p)
    ctx.assets._mark("institution_website_domains", "institution website domains not in the directory")
    lim = ctx.assets.json("limits.toml")
    ctx.run.limits = {k: v for k, v in lim.items() if not k.startswith("_")}
    ctx.trace.event(tool="step:start", placeholders=[p["file"] for p in ctx.assets.placeholders], source=ctx.run.source,
                    llm=getattr(ctx.llm, "name", None) if ctx.llm else None)
    return dict(status="done", note=f"{len(ctx.assets.placeholders)} placeholder file(s) in use", placeholders=len(ctx.assets.placeholders))
