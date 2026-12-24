"""Step 12 · Ordering. Cards mode prioritizes and routes send|note; nothing is dropped."""
from smart_human.agent.steps import stubs
from smart_human.agent.steps.s_cards_package import dispatch, ordering


def run(ctx):
    return dispatch(ctx, ordering, stubs.ordering)
