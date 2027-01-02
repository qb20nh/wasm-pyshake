import assert from "node:assert/strict";
import { test } from "node:test";
import { MissingCode, startInstance } from "../../src/wasm_pyshake/runtime/instance.js";

const empty = new WebAssembly.Module(Uint8Array.of(0, 0x61, 0x73, 0x6d, 1, 0, 0, 0));
// Stands for the program: anything in it can turn out to be left out.
const program = (changes) => async () => ({
  HEAPU8: new Uint8Array(1000), _malloc: () => 8, _missing_name: () => 0, _heap_end: () => 100,
  _start_python: () => 0, _call: () => 1, _result_data: () => 16, _result_size: () => 4, ...changes,
});
const stop = () => {
  throw new WebAssembly.RuntimeError("unreachable");
};

for (const [name, changes, calls] of [
  ["computes the result", { _call: stop }, 1], ["gives the result", { _result_data: stop }, 1], ["tells its size", { _result_size: stop }, 1],
]) {
  test(`code that is missing where the program ${name} needs the full build`, async () => {
    const instance = await startInstance(program(changes), empty, new Uint8Array(1));
    for (let i = 1; i < calls; i++) instance.call(new Uint8Array(1));
    assert.throws(() => instance.call(new Uint8Array(1)), MissingCode);
  });
}

test("code that is missing where a call cleans up after the one before needs the full build", async () => {
  let left = 2; // This is asked twice before the second call.
  const instance = await startInstance(program({ _heap_end: () => (left-- > 1 ? 100 : stop()) }), empty, new Uint8Array(1));
  instance.call(new Uint8Array(1));
  assert.throws(() => instance.call(new Uint8Array(1)), MissingCode);
});
