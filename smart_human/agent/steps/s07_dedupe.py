"""Step 7 · Package. Cards mode: support, group, consolidate, repeats. Sessions mode keeps the stub."""
from smart_human.agent.steps import stubs
from smart_human.agent.steps.s_cards_package import dispatch, package


def run(ctx):
    return dispatch(ctx, package, stubs.dedupe)
