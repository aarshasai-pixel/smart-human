"""Steps 6–14: not built in this round (their specs are not written). Each is a stub with its place in the run fixed:
it records "not built" and changes nothing. The outbox stub also refuses to send while any placeholder is in use."""
from smart_human.agent.steps.base import not_built


def coverage(ctx):
    return not_built(ctx, "coverage", "coverage check spec not written (W2-02 §10 contract; record_coverage stores coverage.jsonl)")


def dedupe(ctx):
    return not_built(ctx, "dedupe", "dedupe spec not written")


def tier0(ctx):
    return not_built(ctx, "tier0", "Tier 0 spec not written")


def safety(ctx):
    return not_built(ctx, "safety", "safety and consistency spec not written")


def review(ctx):
    return not_built(ctx, "review", "human review spec not written")


def ordering(ctx):
    return not_built(ctx, "ordering", "ordering spec not written")


def outbox(ctx):
    ph = [p["file"] for p in ctx.assets.placeholders]
    ph += [p["file"] for p in (ctx.run.placeholders or []) if p["file"] not in ph]
    if ph:
        ctx.trace.event(tool="step:outbox", note="blocked: placeholders in use", placeholders=ph)
        return dict(status="blocked", note=f"nothing sent: {len(ph)} placeholder file(s) in use", placeholders=ph)
    return not_built(ctx, "outbox", "outbox spec not written; nothing is sent")
