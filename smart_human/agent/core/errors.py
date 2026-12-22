"""Errors. Tools never raise into the agent loop: they return tool_error(...) (00_SYSTEM §6). Steps raise StepError for an
expected stop (recorded, the run continues where the specs allow) and HardFail when the run cannot go on (W2-01 §6)."""


def tool_error(error, reason, **extra):
    return dict(error=error, reason=reason, **extra)


def is_error(result):
    return isinstance(result, dict) and "error" in result and "reason" in result


class ToolError(Exception):
    """Raised inside a tool handler; the registry turns it into {error, reason}."""

    def __init__(self, error, reason, **extra):
        super().__init__(f"{error}: {reason}")
        self.payload = tool_error(error, reason, **extra)


class StepError(Exception):
    """A step stops on purpose; the message is the reason. The run continues."""


class HardFail(Exception):
    """The run cannot continue (raw data unreadable, user lock lost)."""


class NotConfigured(Exception):
    """A backend or provider that is a placeholder until its settings or files are given."""
