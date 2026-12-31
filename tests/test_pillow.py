"""Needs SPACE_SHOOTER_SRC, the ``src`` folder of gh-space-shooter."""

import os
import sys
from pathlib import Path

import pytest

from wasm_pyshake.entry import load_entry
from wasm_pyshake.recipes.pillow import RECIPE
from wasm_pyshake.small import SmallBuild
from wasm_pyshake.verify import NEVER, expected
from wasm_pyshake.wasm import function_names, imported_functions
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


def test_the_browser_can_encode_webp(toolchain, shooter):
    from compare import alike

    entry, whole = shooter
    make = sys.modules["shooter_app"].make_graph
    inputs = [{"data": make(*graph), "strategy": "column", "format": "webp", "seed": 1} for graph in [(1, 0, 0, 2), (5, 3, 0, 1)]]
    (whole.folder / "browser").touch()
    try:
        small = SmallBuild(toolchain, whole)
        small.add(inputs)
        for actual, item in zip(small.measure(), inputs, strict=True):
            assert actual.error is None
            assert alike(actual.result, expected(entry, item).result)
        # The encoder in the build did not run, so it is not in the small one.
        ran = {small.owners[i] for i, call in enumerate(small.first) if call != NEVER}
        wasm = (whole.folder / "whole.wasm").read_bytes()
        names, imported = function_names(wasm), imported_functions(wasm)
        assert not any(names[owner + imported].startswith("VP8") for owner in ran if owner + imported in names)
    finally:
        (whole.folder / "browser").unlink()
