"""Shared fixtures: the made-up user TEST01 (tests/agent/fixtures/make_test_user.py) and a RunContext after the code steps.
No real user data is used anywhere in these tests."""
import os
import shutil

import pytest

from smart_human.agent.context import AgentConfig
from smart_human.agent.llm.mock import MockProvider
from smart_human.agent.orchestrator import make_context, run_step
from smart_human.agent.steps import registry
from tests.agent.fixtures.make_test_user import EXPECTED, make

HERE = os.path.dirname(os.path.abspath(__file__))
TEST_ASSETS = os.path.join(HERE, "fixtures", "assets")


@pytest.fixture(scope="session")
def test01(tmp_path_factory):
    d = tmp_path_factory.mktemp("TEST01")
    make(str(d))
    return str(d)


@pytest.fixture(scope="session")
def expected():
    return EXPECTED


def config(tmp, **kw):
    base = dict(runs=str(tmp / "runs"), shared=str(tmp / "shared"), memory=str(tmp / "memory"), work=str(tmp / "work"),
                llm="mock", assets_dir="")
    base.update(kw)
    return AgentConfig(**base)


def build_ctx(tmp, folder, steps=(0, 1, 2, 3), script=None, user="TEST01", **kw):
    cfg = config(tmp, **kw)
    ctx = make_context(user, f"facts_v1:{folder}", cfg, llm=MockProvider(script or {}))
    for n in steps:
        run_step(ctx, registry.by_ref(n))
    return ctx


@pytest.fixture
def ctx(tmp_path, test01):
    return build_ctx(tmp_path, test01)


@pytest.fixture
def make_ctx(tmp_path, test01):
    def f(**kw):
        return build_ctx(tmp_path, kw.pop("folder", test01), **kw)
    return f


@pytest.fixture
def copy_user(tmp_path, test01):
    """A copy of TEST01 to break on purpose (no bureau, no profile...)."""
    def f(name="variant"):
        d = tmp_path / name
        shutil.copytree(test01, d)
        return str(d)
    return f


def call(ctx, _tool, _role="investigator", **args):
    roles = ctx.assets.json("roles.toml")
    return ctx.tools.call(ctx, _tool, args, role=_role, allowed=roles[_role]["tools"] if _role else None)


def ids_of(ctx, **filters):
    r = call(ctx, "t1_search", limit=200, **filters)
    return [i["id"] for i in r["items"]]
