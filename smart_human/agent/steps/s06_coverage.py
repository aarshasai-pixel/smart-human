"""Step 6 · Coverage. Cards mode fills gaps; sessions mode keeps the stub."""
from smart_human.agent.steps import stubs
from smart_human.agent.steps.s_cards_package import coverage, dispatch


def run(ctx):
    return dispatch(ctx, coverage, stubs.coverage)
