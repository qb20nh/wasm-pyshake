"""Small programs must do the same after shaking, and in a build that left out what did not run."""

import ast

import pytest
from programs import PROGRAMS
from shaking import outcomes, shaken

from wasm_pyshake.entry import Entry
from wasm_pyshake.small import FULL, SMALL, SmallBuild
from wasm_pyshake.verify import run
from wasm_pyshake.whole import build_whole

# Only the interpreter of a build notices that these put a name together.
MADE_NAMES = {"string method"}


@pytest.mark.parametrize("name", [name for name in PROGRAMS if name not in MADE_NAMES])
def test_program_does_the_same(name):
    source = PROGRAMS[name]
    shown = ast.unparse(shaken(source).modules["app"])
    assert outcomes({"app": shown}, [1]) == outcomes({"app": source}, [1])


@pytest.mark.slow
@pytest.mark.parametrize("exact", [False, True])
def test_programs_do_the_same_in_a_build_that_saw_only_half_of_them(toolchain, tmp_path, exact):
    names = list(PROGRAMS)
    lines = ["import json"]
    for number, name in enumerate(names):
        (tmp_path / f"program_{number}.py").write_text(PROGRAMS[name].replace("app.", f"program_{number}."))
        lines.append(f"import program_{number}")
    lines += [f"ALL = [{', '.join(f'program_{i}.run' for i in range(len(names)))}]", "def run(number):"]
    lines += ["    try: return ascii(ALL[number](1))", "    except Exception as error: return f'{type(error).__name__}: {error}'"]
    (tmp_path / "all_app.py").write_text("\n".join(lines) + "\n")
    small = SmallBuild(toolchain, build_whole(toolchain, Entry("all_app", "run", None, {}), [tmp_path], [], tmp_path / "out"), exact)
    everything = [{"number": i} for i in range(len(names))]
    small.add(everything[::2])
    small.measure()
    small.write(insurance=0)
    source = "\n".join(lines)
    others = {f"program_{i}": (tmp_path / f"program_{i}.py").read_text() for i in range(len(names))}
    wanted = [ast.literal_eval(text) for text in outcomes({"app": source, **others}, list(range(len(names))))]
    found = run(small.folder, small.finished if exact else SMALL, everything, full=FULL).outcomes
    wrong = {name: (outcome.result, right) for name, outcome, right in zip(names, found, wanted, strict=True) if outcome.result != right}
    for name, (result, right) in wrong.items():
        print(f"{name}: {result} instead of {right}")
    assert not wrong
    assert not any(outcome.missing for outcome in found[::2])
