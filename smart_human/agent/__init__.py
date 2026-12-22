"""The insight agent (docs/agent-v1): reads a user's profile and raw data, finds what is worth telling them, checks every
claim, and renders messages. Specs: docs/agent-v1/00_SYSTEM_v1.md, T1–T6, W2_01, W2_02; build plan: docs/agent-v1/BUILD_PLAN.md.

    python -m smart_human.agent.run --user TEST01 --source facts_v1:<run folder> --llm mock

Layout: model/ (shared objects, IDs), core/ (trace, stores, lock, masking, assets, numbers), sources/ (data adapters),
tools/ (T1–T6 + runtime tools, one registry), llm/ (providers, agent loop, roles), steps/ (the run's steps), orchestrator.py.
"""
