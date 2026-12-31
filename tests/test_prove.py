import pytest

from wasm_pyshake.blocks import instrument, owners, strip
from wasm_pyshake.prove import prove

pytestmark = pytest.mark.slow

PROGRAM = """(module (memory 1)
  (func (export "f") (param $x i32) (result i32)
    (if (result i32) (local.get $x)
      (then (i32.add (local.get $x) (i32.const 77)))
      (else (i32.const 20)))))"""


@pytest.fixture
def files(toolchain, tmp_path):
    (tmp_path / "a.wat").write_text(PROGRAM)
    toolchain.run("wasm-as", tmp_path / "a.wat", "-o", tmp_path / "a.wasm", log="wasm-as")
    places = len(owners(tmp_path / "a.wasm"))
    marks = bytearray([1] * places)
    marks[2] = 0  # the second arm
    strip(tmp_path / "a.wasm", bytes(marks), tmp_path / "b.wasm")
    assert (tmp_path / "b.wasm").read_bytes() != (tmp_path / "a.wasm").read_bytes()
    return tmp_path / "a.wasm", tmp_path / "b.wasm"


def test_stripped_blocks_are_proven_to_only_stop(toolchain, files):
    prove(toolchain, *files)


def test_any_other_change_is_rejected(toolchain, files):
    original, stripped = files
    # i32.const 77 becomes 78: still a valid file.
    changed = stripped.read_bytes().replace(b"\x41\xcd\x00", b"\x41\xce\x00")
    assert changed != stripped.read_bytes()
    stripped.write_bytes(changed)
    with pytest.raises(SystemExit, match="different result"):
        prove(toolchain, original, stripped)


def test_instrumented_file_is_not_mistaken_for_the_original(toolchain, files, tmp_path):
    instrument(files[0], tmp_path / "c.wasm")
    with pytest.raises(SystemExit):
        prove(toolchain, files[0], tmp_path / "c.wasm")
