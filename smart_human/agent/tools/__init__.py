"""Tools T1–T6, the runtime tools and the platform tools (tools/insight.py), behind one registry (tools/base.py). Each tool
package has register(reg)."""
from smart_human.agent.tools.base import ToolRegistry, ToolSpec


def build_registry():
    from smart_human.agent.tools import cards_platform, cards_stage, insight, runtime, t1_raw, t2_profile, t3_calc, t4_reference, t5_howto, t6_propose, t7_dossier
    reg = ToolRegistry()
    for mod in (t1_raw, t2_profile, t3_calc, t4_reference, t5_howto, t6_propose, t7_dossier, cards_stage, cards_platform, runtime, insight):
        mod.register(reg)
    from smart_human.agent.tools.descriptions import apply
    apply(reg)
    return reg


__all__ = ["ToolRegistry", "ToolSpec", "build_registry"]
