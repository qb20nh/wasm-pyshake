"""Needs SPACE_SHOOTER_SRC, the ``src`` folder of gh-space-shooter."""

import os
import sys
from pathlib import Path

import pytest

from wasm_pyshake.entry import load_entry
from wasm_pyshake.recipes.pillow import RECIPE
from wasm_pyshake.verify import expected, run
from wasm_pyshake.whole import build_whole

pytestmark = pytest.mark.slow
EXAMPLE = Path(__file__).parent.parent / "examples" / "space_shooter"


@pytest.fixture(scope="module")
def shooter(toolchain, tmp_path_factory):
    source = os.environ.get("SPACE_SHOOTER_SRC")
    if not source:
        pytest.skip("SPACE_SHOOTER_SRC is not set")
    paths = [EXAMPLE, Path(source)]
    entry = load_entry("shooter_app:render", paths)
    out = tmp_path_factory.mktemp("shooter")
    build_whole(toolchain, entry, paths, [RECIPE], out)
    return entry, out


@pytest.mark.parametrize("app", ["app.bin", "full.bin"])
@pytest.mark.parametrize("format", ["svg", "gif", "webp"])
def test_space_shooter_matches_python(shooter, format, app):
    from compare import same

    entry, out = shooter
    make = sys.modules["shooter_app"].make_graph
    inputs = [
        {"data": make(*graph), "strategy": strategy, "format": format, "seed": graph[-1]}
        for graph, strategy in [((52, 4, 0, 1), "random"), ((1, 0, 0, 2), "row"), ((30, 2, 0.8, 2**32 - 1), "column")]
    ]
    for actual, item in zip(run(out, ("whole.wasm", app), inputs).outcomes, inputs, strict=True):
        wanted = expected(entry, item)
        assert (actual.error, wanted.error) == (None, None)
        assert same(actual.result, wanted.result)
