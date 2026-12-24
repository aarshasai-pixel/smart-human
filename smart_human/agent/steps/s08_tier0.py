"""Step 8 · Tier 0. Cards mode re-runs the exact T6 checks; a fail is held, not deleted."""
from smart_human.agent.steps import stubs
from smart_human.agent.steps.s_cards_package import dispatch, tier0


def run(ctx):
    return dispatch(ctx, tier0, stubs.tier0)
