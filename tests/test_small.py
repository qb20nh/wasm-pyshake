"""Builds a program with paths that only some inputs take."""

import json
import random
import re

import pytest

from wasm_pyshake import blocks
from wasm_pyshake.entry import Entry
from wasm_pyshake.small import FULL, SMALL, SmallBuild
from wasm_pyshake.verify import expected, run
from wasm_pyshake.whole import build_whole

pytestmark = pytest.mark.slow

SOURCE = '''
import functools
import gc
import importlib
import math
import enum
import sys
import types
from shapes import circle

count = 0
cache = {}


class Node:
    pass


class Shape:
    area = "area"

    def name(self):
        return "shape"

    def side(self):
        return "side"


class Colour(enum.Enum):
    RED = 1
    BLUE = 2

    def label(self):
        return self.name.lower()


def described():
    "What it does"


def wrapper():
    "About the wrapper"


wrapper.__wrapped__ = described


def handler_a(x):
    return "a" * x


def handler_b(x):
    return "b" * x


def run(way, x):
    global count
    count += 1
    match way:
        case "submodule":
            return circle.NAME
        case "plain":
            return str(x + 1)
        case "branch":
            return "big" if x > 1000 else "small"
        case "c":
            return repr(math.lgamma(x + 0.5))
        case "getattr":
            return getattr(importlib.import_module(__name__), "hand" + "ler_b")(x)
        case "swallowed":
            try:
                found = getattr(importlib.import_module(__name__), "hand" + "ler_b")
            except AttributeError:
                return "lost"
            return found(x)
        case "hasattr":
            return str(hasattr(importlib.import_module(__name__), "hand" + "ler_b"))
        case "import":
            return str(importlib.import_module("other" + "_mod").VALUE)
        case "module":
            try:
                return sys.modules["sha" + "pes"].unused()
            except AttributeError:
                return "lost"
        case "methods":
            shape = Shape()
            return [shape.area, shape.name(), str(shape), shape.side][x and 1]
        case "function name":
            return handler_a.__name__
        case "set attribute":
            try:
                handler_a.note = "kept"
            except AttributeError:
                return "lost"
            return handler_a.note
        case "same":
            return str(Shape.name is Shape.side)
        case "is function":
            return str(isinstance(handler_a, types.FunctionType))
        case "enum":
            return ",".join(item.name for item in Colour) if x else Colour.RED.label()
        case "count":
            return str(count)
        case "loops":
            for _ in range(x):
                node = Node()
                node.self, node.data = node, bytearray(1 << 20)
            return "done"
        case "collect":
            node = Node()
            node.self = node
            del node
            return str(gc.collect() > 0)
        case "look":
            return handler_a.__code__.co_name + str(callable(handler_b)) + handler_b.__qualname__
        case "docstring":
            return str(described.__doc__)
        case "copied docstring":
            return str(functools.wraps(described)(lambda: 1).__doc__)
        case "bound":
            return type(Shape().side).__name__ + type(Shape.side).__name__
        case "own docstring":
            return str(wrapper.__doc__)
        case "docstring in an object":
            holder = functools.wraps(described)(types.SimpleNamespace())
            return holder.__doc__
        case "upper":
            return "straße".upper() + "x" * x
'''


@pytest.fixture(scope="module")
def built(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("small")
    (folder / "paths_app.py").write_text(SOURCE)
    (folder / "other_mod.py").write_text("VALUE = 5\n")
    (folder / "shapes").mkdir()
    (folder / "shapes" / "__init__.py").write_text("def ring(): return circle\ndef unused(): return 'found'\n")
    # The name "circle" is also that of a function that is left out.
    (folder / "shapes" / "circle.py").write_text("NAME = 'round'\ndef circle(): pass\n")
    out = folder / "out"
    whole = build_whole(toolchain, Entry("paths_app", "run", None, {}), [folder], [], out)
    small = SmallBuild(toolchain, whole)
    small.add([call("submodule", 0), call("plain", 1), call("plain", 2), call("branch", 5), call("count", 0), call("loops", 2)])
    small.measure()
    small.write(insurance=0)
    return out


def call(way, x):
    return {"way": way, "x": x}


def outcome(built, *calls, full=FULL):
    return run(built, SMALL, list(calls), full=full, jobs=1).outcomes


def test_measured_inputs_need_only_the_small_build(built):
    calls = [call("plain", 1), call("branch", 5), call("submodule", 0)]
    found = outcome(built, *calls)
    assert [(item.result, item.missing) for item in found] == [
        ("2", None), ("small", None), ("round", None)
    ]  # fmt: skip


@pytest.mark.parametrize("way, x, result", [
    ("branch", 5000, "big"), ("c", 2, "0.2846828704729196"), ("getattr", 2, "bb"), ("swallowed", 2, "bb"),
    ("hasattr", 0, "True"), ("import", 0, "5"), ("collect", 0, "True"), ("upper", 1, "STRASSEx"),
    ("plain", 10**30, str(10**30 + 1)), ("module", 0, "found"),
    ("methods", 1, "shape"), ("function name", 0, "handler_a"), ("same", 0, "False"),
    ("set attribute", 0, "kept"), ("docstring", 0, "What it does"), ("look", 0, "handler_aTruehandler_b"), ("copied docstring", 0, "What it does"),
    ("docstring in an object", 0, "What it does"), ("own docstring", 0, "About the wrapper"), ("bound", 0, "methodfunction"),
    ("is function", 0, "True"), ("enum", 1, "RED,BLUE"), ("enum", 0, "red"),
])  # fmt: skip
def test_missing_code_reruns_with_the_full_build(built, way, x, result):
    (found,) = outcome(built, call(way, x))
    assert found.result == result
    assert found.missing


def test_without_a_full_build_the_error_names_what_is_missing(built):
    # Learned from "small", not from the whole build: so nothing is known yet.
    one, two = outcome(built, call("branch", 5000), call("plain", 1), full=None)
    assert "MissingCode" in one.error
    assert two.result == "2"


def test_strip_mode_names_what_is_missing(toolchain, built, tmp_path_factory):
    out = tmp_path_factory.mktemp("strip")
    whole = build_whole(toolchain, Entry("paths_app", "run", None, {}), [built.parent], [], out)
    small = SmallBuild(toolchain, whole)
    # "hasattr" runs the check for names that were left out, but finds the name.
    small.add([call("plain", 1), call("hasattr", 0), call("getattr", 1)])
    small.measure()
    small.write(insurance=0, mode="strip")
    names = json.loads((out / "names.json").read_text())
    assert "_PyEval_EvalFrameDefault" in names.values()
    assert not (out / "full.wasm").exists()
    one, two = outcome(out, call("upper", 1), call("c", 2), full=None)
    assert re.search(r"left out a part of the C function \w+", one.error)
    assert "left out" in two.error


def test_calls_do_not_see_each_other(built):
    assert [item.result for item in outcome(built, *[call("count", 0)] * 3)] == ["1", "1", "1"]


def test_loops_of_references_do_not_pile_up(built):
    # Each call leaves 50 MB behind, and there are 2 GB at most.
    calls = [call("loops", 50)] * 60
    assert {(item.result, item.error) for item in outcome(built, *calls)} == {("done", None)}


def test_the_small_build_has_no_collector_and_is_much_smaller(built):
    small, full = ((built / name).stat().st_size for name in ("runtime.wasm", "full.wasm"))
    assert small < full / 4
    assert b"reloc.CODE" not in (built / "full.wasm").read_bytes()


def test_learning_an_input_makes_the_small_build_enough(toolchain, built, tmp_path_factory):
    folder = built.parent
    whole = build_whole(
        toolchain, Entry("paths_app", "run", None, {}), [folder], [], tmp_path_factory.mktemp("again")
    )
    small = SmallBuild(toolchain, whole)
    ways = ["getattr", "swallowed", "hasattr", "import", "c", "collect", "docstring", "copied docstring", "own docstring", "bound"]
    small.add([call("plain", 1), *(call(way, 2) for way in ways)])
    small.measure()
    small.write(insurance=0)
    found = outcome(whole.folder, *(call(way, 2) for way in ways))
    assert [item.missing for item in found] == [None] * len(ways)
    assert [item.result for item in found] == ["bb", "bb", "True", "5", "0.2846828704729196", "True", "What it does", "What it does", "About the wrapper", "methodfunction"]


@pytest.fixture(scope="module")
def exact(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("exact")
    (folder / "paths_app.py").write_text(SOURCE)
    (folder / "other_mod.py").write_text("VALUE = 5\n")
    (folder / "shapes").mkdir()
    (folder / "shapes" / "__init__.py").write_text("def unused(): return 'found'\n")
    (folder / "shapes" / "circle.py").write_text("NAME = 'round'\n")
    whole = build_whole(toolchain, Entry("paths_app", "run", None, {}), [folder], [], folder / "out")
    small = SmallBuild(toolchain, whole, exact=True)
    small.add([call("plain", 1), call("c", 3), call("enum", 1), call("loops", 2)])
    small.measure()
    small.write()
    return small


def test_an_exact_build_has_no_unused_code_and_data(exact):
    found = exact.audit()
    assert (found.unused_blocks, found.unused_data, found.missing, found.unused_table, found.stops) == (0,) * 5
    assert found.blocks > 1000 and found.data > 1000


def test_an_exact_build_has_nothing_that_only_the_start_needs(exact):
    everything, left = (len(blocks.owners(exact.folder / name)) for name in ("started.wasm", "runtime.wasm"))
    assert left < everything / 10
    assert exact.finished == ("runtime.wasm", None)
    small = (exact.folder / "runtime.wasm").stat().st_size
    assert small < (exact.folder / "app.bin").stat().st_size * 3


def test_an_exact_build_gives_right_results_for_measured_inputs(exact):
    entry = {}
    exec(SOURCE.replace("from shapes import circle", ""), entry)
    for kwargs, found in zip(exact.inputs, exact.run(exact.inputs, full=False), strict=True):
        assert found.result == entry["run"](**kwargs)


@pytest.mark.parametrize("way, x, result", [
    ("upper", 1, "STRASSEx"), ("getattr", 2, "bb"), ("c", 1000, "5908.674175848678"), ("submodule", 0, "round"),
])
def test_an_exact_build_reruns_with_the_full_one_for_other_inputs(exact, way, x, result):
    (found,) = exact.run([call(way, x)], full=True)
    assert found.result == result


def test_an_exact_build_can_look_for_names_that_no_measured_input_had(toolchain, tmp_path):
    # Python keeps the last lookups in a table, where a name can be anywhere.
    (tmp_path / "names_app.py").write_text("""
class Thing:
    def __getattr__(self, name):
        return name[:4]
def run(x):
    return getattr(Thing(), f"name_{x}")
""")
    whole = build_whole(toolchain, Entry("names_app", "run", None, {}), [tmp_path], [], tmp_path / "out")
    small = SmallBuild(toolchain, whole, exact=True)
    numbers = random.Random(1).sample(range(1000, 10_000), 1200)
    small.add([{"x": x} for x in numbers[:1000]])
    small.measure()
    small.write()
    found = small.run([{"x": x} for x in numbers[1000:]], full=True)
    assert {outcome.result for outcome in found} == {"name"}
    assert sum(outcome.missing is not None for outcome in found) < 10
    audit = small.audit()
    assert (audit.unused_blocks, audit.unused_data) == (0, 0)


def test_an_exact_build_has_enough_memory_for_all_measured_inputs(toolchain, tmp_path):
    (tmp_path / "large_app.py").write_text("def run(x): return bytearray(x) and 'made'")
    whole = build_whole(toolchain, Entry("large_app", "run", None, {}), [tmp_path], [], tmp_path / "out")
    small = SmallBuild(toolchain, whole, exact=True)
    small.add([{"x": 1 << 20}, {"x": 140 << 20}])
    small.measure()
    small.write()
    (found,) = small.run([{"x": 130 << 20}], full=False)
    assert (found.result, found.missing) == ("made", None)


def test_functions_that_are_only_looked_at_are_found_at_once(toolchain, built, tmp_path_factory):
    whole = build_whole(toolchain, Entry("paths_app", "run", None, {}), [built.parent], [], tmp_path_factory.mktemp("look"))
    small = SmallBuild(toolchain, whole)
    small.add([call("look", 1)])
    learned = []
    learn = small._learn
    small._learn = lambda outcomes: (learned.extend(o.missing for o in outcomes if o.missing), learn(outcomes))
    (found,) = small.measure()
    assert found.result == "handler_aTruehandler_b"
    assert not [what for what in learned if "handler" in what]


STAR = """
import tools
from tools import *
WAYS = {
    "getattr": lambda name: getattr(tools, name)(),
    "eval": lambda name: eval(name, globals())(),
    "item": lambda name: tools.SPACE[name](),
    "get": lambda name: tools.SPACE.get(name, str)(),
    "in": lambda name: str(name in tools.SPACE),
    "many": lambda name: [tools.SPACE[n] for n in ["apple"] * 50 + [name]][-1](),
}
def run(way, name): return apple() + WAYS[way](name)
"""


def test_import_star_goes_on_without_names_that_nothing_uses(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("star")
    (folder / "tools.py").write_text("def apple(): return 'a'\ndef berry(): return 'b'\n__all__ = 'apple berry'.split()\nSPACE = vars()\n")
    (folder / "star_app.py").write_text(STAR)
    whole = build_whole(toolchain, Entry("star_app", "run", None, {}), [folder], [], folder / "out")
    small = SmallBuild(toolchain, whole)
    ways = ["getattr", "eval", "item", "get", "in", "many"]
    small.add([{"way": way, "name": "apple"} for way in ways])
    assert [item.result for item in small.measure()] == ["aa", "aa", "aa", "aa", "aTrue", "aa"]
    # Nothing used the other name that is there, so it is gone. Whatever asks for it is told so.
    assert "berry" in small.shaken.removed
    small.write(insurance=0)
    found = small.run([{"way": way, "name": "berry"} for way in ways], full=True)
    assert [(item.result, bool(item.missing)) for item in found] == [
        ("aTrue" if way == "in" else "ab", True) for way in ways
    ]


def test_import_star_does_not_skip_what_replaces_something_else(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("replace")
    (folder / "tools.py").write_text("def cherry(): return 'right'\ndef sum(x): return 'right'\n__all__ = 'cherry sum'.split()\n")
    (folder / "replace_app.py").write_text(
        "def cherry(): return 'wrong'\nfrom tools import *\ndef run(x): return f'{cherry()} {sum([x])}'\n"
    )
    whole = build_whole(toolchain, Entry("replace_app", "run", None, {}), [folder], [], folder / "out")
    small = SmallBuild(toolchain, whole)
    small.add([{"x": 1}])
    assert [item.result for item in small.measure()] == ["right right"]


@pytest.mark.parametrize("source, warm", [
    ("seen = []\ndef run(x):\n    seen.append(x)\n    return str(len(seen))\n", False),
    ("import functools, re\n@functools.cache\ndef slow(x): return re.sub('b+', 'c', 'abba' * x)\ndef run(x): return slow(x)\n", True),
    # Each call asks for another name, and later ones are for something that was left out.
    ("import sys\nclass later_4: pass\ncount = 0\ndef run(x):\n    global count\n    count += 1\n"
     "    return str(getattr(sys.modules[__name__], f'later_{count}', count))\n", False),
])  # fmt: skip
def test_an_exact_build_warms_up_unless_the_program_remembers_its_calls(toolchain, tmp_path_factory, source, warm):
    folder = tmp_path_factory.mktemp("warm")
    (folder / "warm_app.py").write_text(source)
    entry = Entry("warm_app", "run", None, {})
    small = SmallBuild(toolchain, build_whole(toolchain, entry, [folder], [], folder / "out"), exact=True)
    small.add([{"x": x} for x in (1, 2, 3)])
    small.measure()
    small.write()
    assert bool(small.warm) == warm
    assert [o.result for o in small.run([{"x": 2}] * 3, full=False)] == (["acaaca"] * 3 if warm else ["1"] * 3)
    assert small.audit().unused_data == 0


@pytest.mark.parametrize("catches", [False, True])
def test_constants_are_joined_also_in_programs_that_catch_exceptions(toolchain, tmp_path, catches):
    read = "(i32.load8_u (i32.add (i32.shl (local.get $x) (i32.const 2)) (i32.const 400)))"
    if catches:
        read = f"(try (result i32) (do (call $other) {read}) (catch_all (i32.const 7)))"
    (tmp_path / "in.wat").write_text(
        '(module (import "a" "b" (func $other)) (memory (export "memory") 1)'
        f' (func (export "f") (param $x i32) (result i32) {read}))'
    )
    small = object.__new__(SmallBuild)
    small.toolchain, small.folder = toolchain, tmp_path
    small._make_smallest("in.wat", "out.wasm")
    toolchain.run("wasm-dis", "--all-features", tmp_path / "out.wasm", "-o", tmp_path / "out.wat", log="wasm-dis")
    assert "offset=400" in (tmp_path / "out.wat").read_text()
