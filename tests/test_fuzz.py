import sys
from pathlib import Path
from textwrap import dedent

import pytest
from hypothesis import strategies as st

from wasm_pyshake.entry import load_entry
from wasm_pyshake.fuzz import Coverage, Explorer
from wasm_pyshake.inputs import Sampler, encode


@pytest.fixture
def program(tmp_path, request):
    """Writes an app to its own module, and gives its entry."""

    def make(source):
        name = f"fuzzed_{abs(hash(request.node.nodeid))}"
        (tmp_path / f"{name}.py").write_text(
            "from hypothesis import strategies as st\nfrom wasm_pyshake import entry\n" + dedent(source)
        )
        sys.modules.pop(name, None)
        return load_entry(f"{name}:run", [tmp_path])

    return make


STEPS = """
@entry(a=st.integers(0, 60), b=st.integers(0, 60), c=st.integers(0, 60))
def run(a, b, c):
    if a == 13:
        if b == 47:
            if c == 5:
                return "deep"
    return "x"
"""


def test_explore_uses_what_it_found_to_go_deeper(program):
    # One in 226,981 inputs gets there by chance.
    explorer = Explorer(program(STEPS), seed=1)
    found = explorer.explore(seconds=20, stop=lambda kwargs: kwargs == {"a": 13, "b": 47, "c": 5})
    assert {"a": 13, "b": 47, "c": 5} in [case.kwargs for case in found]


def test_explore_gives_only_inputs_with_something_new(program):
    explorer = Explorer(program("""
        @entry(a=st.integers())
        def run(a): return "a" if a > 0 else "b"
    """), seed=1)
    assert len(explorer.explore(seconds=0.5)) == 2
    assert explorer.explore(seconds=0.2) == []


def test_varied_inputs_have_the_edges_of_a_range():
    from wasm_pyshake.entry import Entry

    strategies = {"n": st.integers(0, 2**32 - 1), "s": st.text()}
    values = Sampler(Entry("m", "f", lambda **_: None, strategies)).varied(300)
    numbers = {value["n"] for value in values}
    assert {0, 2**32 - 1} <= numbers and any(2**15 <= n < 2**30 for n in numbers)
    assert "" in {value["s"] for value in values}


def test_kept_inputs_from_outside_are_varied_too(program):
    explorer = Explorer(program(STEPS), seed=1)
    case = explorer.draw()
    explorer.keep(case)
    assert case in explorer.pool


def test_unreached_branches_are_listed(program):
    entry = program("""
        @entry(a=st.integers(0, 5))
        def run(a):
            if a > 100:
                return "never"
            return "x"
    """)
    explorer = Explorer(entry, seed=1)
    explorer.explore(seconds=0.3)
    assert explorer.coverage.unreached() == [f"{entry.module}:7"]


def test_coverage_ignores_the_standard_library(program):
    entry = program("""
        import textwrap
        @entry(a=st.integers(0, 5))
        def run(a): return textwrap.shorten("a b", 10) if a else ""
    """)
    coverage = Coverage([Path(entry.function.__code__.co_filename).parent])
    with coverage:
        entry.function(a=1)
    assert {place[0] for place in coverage.seen} == {entry.function.__code__.co_filename}


def test_explore_survives_exceptions(program):
    explorer = Explorer(program("""
        @entry(a=st.integers())
        def run(a):
            if a > 5: raise ValueError(a)
            return ""
    """), seed=1)
    assert len(explorer.explore(seconds=0.5)) == 2
    assert encode(explorer.draw().kwargs)
