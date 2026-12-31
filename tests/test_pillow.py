"""Needs SPACE_SHOOTER_SRC, the ``src`` folder of gh-space-shooter."""

import os
import sys
from pathlib import Path

import pytest

from wasm_pyshake.entry import load_entry
from wasm_pyshake.recipes.pillow import RECIPE
from wasm_pyshake.small import SmallBuild
from wasm_pyshake.verify import expected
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
    return entry, build_whole(toolchain, entry, paths, [RECIPE], out)


def test_space_shooter_matches_python(toolchain, shooter):
    from compare import same

    entry, whole = shooter
    make = sys.modules["shooter_app"].make_graph
    graphs = [((52, 4, 0, 1), "random"), ((1, 0, 0, 2), "row"), ((30, 2, 0.8, 2**32 - 1), "column")]
    inputs = [
        {"data": make(*graph), "strategy": strategy, "format": format, "seed": graph[-1]}
        for format in ("svg", "gif", "webp")
        for graph, strategy in graphs
    ]
    small = SmallBuild(toolchain, whole)
    small.add(inputs)
    for outcomes in (small.run_whole(inputs), small.measure()):
        for actual, item in zip(outcomes, inputs, strict=True):
            wanted = expected(entry, item)
            assert (actual.error, wanted.error) == (None, None)
            assert same(actual.result, wanted.result)
