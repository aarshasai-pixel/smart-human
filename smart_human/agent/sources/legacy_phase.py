"""Adapter for the older pipeline's outputs (runs/smart-human/auto/<user>/phase0–3, profile_v1.json).
D1 (21 Dec 2026) chose facts_v1: v1 reads this repo's pipeline output (n9/profile_v1.1.md and .json, n3–n9).
This file stays so open_source still names the kind; it is not built."""
from smart_human.agent.core.errors import NotConfigured
from smart_human.agent.sources.base import DataSource


class LegacyPhase(DataSource):
    name = "legacy_phase"

    def __init__(self, folder, user_id):
        raise NotConfigured("legacy_phase adapter not built (phase0–3 outputs); use facts_v1")
