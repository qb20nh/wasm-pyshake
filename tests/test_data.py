"""Links small C programs, and leaves out the data that nothing refers to."""

import json
import struct
import subprocess

import pytest

from wasm_pyshake.blocks import constants
from wasm_pyshake.data import Layout, clear_freed, strip_data
from wasm_pyshake.toolchain import COMMON

pytestmark = pytest.mark.slow

SOURCE = """
#include <emscripten.h>
#include <stdint.h>
typedef struct { const char *name; const int *next; } entry;
static const int chain[] = {41, 42, 43};
static const entry entries[] = {{"first-name", chain}, {"second-name", chain + 2}};
static const int before[] = {5, 6, 7};
const char packed_a[] = "packed-one", packed_b[] = "packed-two";
const char lost[] = "nobody-asks";
static const char *const lost_table[] = {"lost-string", "other-lost"};
int32_t filled[4] = {1, 2, 3, 4};
volatile const char *pair[2];

EMSCRIPTEN_KEEPALIVE int from_table(int i) { return entries[i].name[0] * 1000 + *entries[i].next; }
EMSCRIPTEN_KEEPALIVE int from_before(int i) { return before[i - 1]; }
EMSCRIPTEN_KEEPALIVE int from_pair(int i) {
    pair[0] = packed_a; pair[1] = packed_b;
    return pair[i][7];
}
EMSCRIPTEN_KEEPALIVE int from_literal(int i) { return "literal-text"[i]; }
EMSCRIPTEN_KEEPALIVE int from_filled(int i) { return filled[i]++; }
#ifdef EVERYTHING
EMSCRIPTEN_KEEPALIVE int from_lost(int i) { return lost[i] + lost_table[i][0]; }
#endif
"""
CALL = """
const { default: create } = await import(process.argv[1]);
const m = await create();
const results = {};
for (const [name, n] of [["from_table", 2], ["from_before", 4], ["from_pair", 2], ["from_literal", 12], ["from_filled", 4]])
  results[name] = Array.from({ length: n }, (_, i) => m["_" + name](i)).slice(name === "from_before" ? 1 : 0);
console.log(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def program(toolchain, tmp_path_factory):
    folder = tmp_path_factory.mktemp("data")
    (folder / "a.c").write_text(SOURCE)
    toolchain.run(
        "emcc", "-O3", *COMMON, folder / "a.c", "-DEVERYTHING", "-o", folder / "a.mjs",
        "-Wl,--emit-relocs", f"-Wl,-Map={folder / 'a.map'}", "-sEXPORT_ES6", "-sMODULARIZE", log="data",
    )  # fmt: skip
    return folder


def results(folder):
    command = ["node", "--input-type=module", "-e", CALL, folder / "a.mjs"]
    return json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)


def test_drops_only_what_the_code_cannot_reach(program):
    whole = (program / "a.wasm").read_bytes()
    layout = Layout(whole, (program / "a.map").read_text())
    numbers = constants(program / "a.wasm")
    before = results(program)
    texts = [b"nobody-asks", b"lost-string", b"other-lost"]
    assert all(text in strip_data(whole, layout, numbers) for text in texts)
    # As if every block that uses these had been left out.
    lost = {address for address, names in layout.targets().items() if names & {"lost", "lost_table"}}
    assert lost
    small = strip_data(whole, layout, set(numbers) - lost)
    assert not any(text in small for text in texts)
    for text in (b"first-name", b"second-name", b"packed-one", b"packed-two", b"literal-text"):
        assert text in small
    (program / "a.wasm").write_bytes(small)
    try:
        assert results(program) == before
    finally:
        (program / "a.wasm").write_bytes(whole)


def test_drops_the_linkers_notes(program):
    whole = (program / "a.wasm").read_bytes()
    small = strip_data(whole, Layout(whole, (program / "a.map").read_text()), constants(program / "a.wasm"))
    assert b"reloc.CODE" in whole and b"reloc.CODE" not in small and b"linking" not in small


def test_what_freed_memory_had_is_cleared():
    def block(size, used, content):
        head = struct.pack("<II", 0, size | (2 if used else 0) | 1)
        return head + content.ljust(size - 8, b"\xaa")

    memory = bytearray(64) + block(48, True, b"one") + block(64, False, b"links") + block(40, True, b"two") + bytes(100)
    before = bytes(memory)
    clear_freed(memory, 64)
    assert memory[:112] == before[:112] and memory[176:] == before[176:]
    assert memory[112:144] == before[112:144]  # The allocator keeps its lists of free blocks there.
    assert memory[144:176] == bytes(32)
