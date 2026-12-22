"""Step plumbing: a Step entry, and the stub every not-yet-built step uses."""
from dataclasses import dataclass, field


@dataclass
class Step:
    n: int
    name: str
    module: str                    # smart_human.agent.steps.<module>
    kind: str = "code"             # code | llm
    modes: tuple = ("deep",)
    built: bool = True
    needs: tuple = field(default_factory=tuple)   # spec / input still missing (for the run record)

    @property
    def key(self):
        return f"s{self.n:02d}_{self.name}"


def not_built(ctx, step, why):
    """A stub's run: say so in the trace and the run record; change nothing."""
    ctx.trace.event(tool=f"step:{step}", note="not built", why=why)
    return dict(status="not_built", note=why)
