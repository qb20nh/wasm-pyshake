"""The same use of files has to end in the same way in the usual Python and in a build."""

import os
from pathlib import Path

import file_program
import pytest

from wasm_pyshake.entry import Entry
from wasm_pyshake.verify import run
from wasm_pyshake.whole import build_whole

pytestmark = pytest.mark.slow


def test_files_are_like_those_of_the_usual_python(toolchain, tmp_path):
    before = os.umask(0o022)
    try:
        expected = eval(file_program.run(1))
    finally:
        os.umask(before)
    (tmp_path / "app").mkdir()
    (tmp_path / "app/file_program.py").write_bytes(Path(file_program.__file__).read_bytes())
    build_whole(toolchain, Entry("file_program", "run", None, {}), [tmp_path / "app"], [], tmp_path / "out")
    for outcome in run(tmp_path / "out", ("whole.wasm", "full.bin"), [{"x": 1}] * 2, jobs=1).outcomes:
        assert outcome.error is None, outcome.trace
        found = dict(zip(file_program.STEPS, zip(eval(outcome.result), expected)))
        assert {step: pair for step, pair in found.items() if pair[0] != pair[1]} == {}
