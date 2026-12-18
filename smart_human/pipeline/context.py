"""What a pipeline node is given. A node is a module in smart_human.pipeline.nodes with one entry point:

    def run(ctx: NodeContext) -> None

It runs with the user's scratch folder as its working directory (see storage/workspace.py), reads earlier nodes'
files from ctx.user_dir / ctx.run_dir, writes its own under ctx.run_dir, and prints a one-line summary last (that
line is saved as the stage's `last` in batch_runs). It fails by raising: NodeError for an expected stop (the message
becomes the stage's error), any other exception for a bug.
"""
from dataclasses import asdict, dataclass

USERS_ROOT = "data/smart-human/users"
RUNS_ROOT = "runs/smart-human/v2"
LIBRARY_DIRS = ("data/smart-human/registry", "data/smart-human/templates")


class NodeError(Exception):
    """A node stops on purpose (missing tool, bad input); the message is the reason."""


@dataclass(frozen=True)
class NodeContext:
    user_id: str
    as_of: str              # the profile's date, YYYY-MM-DD
    received: str           # when the data was received (N1), YYYY-MM-DD
    llm: bool = False       # run the paid LLM steps
    max_usd: float = 5.0    # LLM budget per node run
    model: str = "gemini-3.1-flash-lite"

    @property
    def user_dir(self):
        return f"{USERS_ROOT}/{self.user_id}"

    @property
    def run_dir(self):
        return f"{RUNS_ROOT}/{self.user_id}"

    @property
    def users_root(self):
        return USERS_ROOT

    def as_dict(self):
        return asdict(self)
