import subprocess
import sys
from pathlib import Path

from wasm_pyshake import blocks
from wasm_pyshake.blocks import insure

OWNERS = [0, 0, 1, 1, 1, 2, 2]


def test_insure_keeps_functions_that_changed_late_whole():
    early, marks = bytes([1, 0, 1, 0, 0, 0, 0]), bytes([1, 0, 1, 1, 0, 0, 0])
    assert insure(OWNERS, early, marks, limit=0) == bytes([1, 0, 1, 1, 1, 0, 0])


def test_insure_keeps_functions_with_few_missing_blocks_whole():
    marks = bytes([1, 0, 1, 0, 0, 0, 0])
    assert insure(OWNERS, marks, marks, limit=1) == bytes([1, 1, 1, 0, 0, 0, 0])


def test_insure_never_adds_functions_that_did_not_run():
    assert insure(OWNERS, bytes(7), bytes(7)) == bytes(7)


def test_insure_keeps_some_functions_always():
    assert insure(OWNERS, bytes(7), bytes(7), always={2}) == bytes([0, 0, 0, 0, 0, 1, 1])


def test_scripts_run_when_the_package_is_behind_a_link(tmp_path):
    # Node compares the real path of a script with the one that it got.
    (tmp_path / "wasm_pyshake").symlink_to(Path(blocks.__file__).parent)
    code = "from wasm_pyshake.blocks import SCRIPT; print(SCRIPT)"
    shown = subprocess.run([sys.executable, "-c", code], env={"PYTHONPATH": str(tmp_path)}, capture_output=True, text=True, check=True)
    assert shown.stdout.strip() == str(Path(blocks.__file__).resolve().with_name("blocks.js"))
