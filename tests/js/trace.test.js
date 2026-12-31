import assert from "node:assert/strict";
import { test } from "node:test";
import { trace } from "../../src/wasm_pyshake/trace.js";
import { assemble, skip } from "./assemble.js";

const run = (body, calls = [[0]]) => {
  const wasm = assemble(`(module (memory 1) (data (i32.const 16) "abcdefghijklmnop")
    (func (export "f") (param $x i32) (result i32) ${body}))`);
  const start = (bytes) => new WebAssembly.Instance(new WebAssembly.Module(bytes), {}).exports;
  const plain = start(wasm), traced = start(trace(wasm, 48));
  for (const [x] of calls) assert.equal(traced.f(x), plain.f(x));
  const used = new Uint8Array(traced.used.buffer);
  const places = (note) => [...used.keys()].filter((i) => used[i] === note);
  return { read: places(2), wrote: places(1) };
};

test("notes each byte that is read, at any width and offset", { skip }, () => {
  assert.deepEqual(run("(i32.load offset=4 (i32.const 16))").read, [20, 21, 22, 23]);
  assert.deepEqual(run("(i32.load8_u (i32.add (i32.const 16) (local.get $x)))", [[1], [5]]).read, [17, 21]);
  assert.deepEqual(run("(i32.wrap_i64 (i64.load16_u offset=1 (i32.const 16)))").read, [17, 18]);
});

test("a byte that is written first does not need its value", { skip }, () => {
  const { read, wrote } = run("(i32.store8 (i32.const 17) (i32.const 1)) (i32.load16_u (i32.const 16))");
  assert.deepEqual([read, wrote], [[16], [17]]);
});

test("copies read their source, and fills write", { skip }, () => {
  const copied = run("(memory.copy (i32.const 24) (i32.const 16) (i32.const 3)) (i32.load8_u (i32.const 24))");
  assert.deepEqual(copied, { read: [16, 17, 18], wrote: [24, 25, 26] });
  assert.deepEqual(run("(memory.fill (i32.const 30) (i32.const 9) (i32.const 2)) (i32.const 1)").wrote, [30, 31]);
  assert.deepEqual(run("(memory.copy (i32.const 24) (i32.const 16) (local.get $x)) (i32.const 1)").read, []);
});

test("memory past the data is left alone", { skip }, () => {
  assert.deepEqual(run("(i32.store (i32.const 46) (i32.const 7)) (i32.load (i32.const 46))"), { read: [], wrote: [46, 47] });
});

test("numbers of functions stay right when there are imports", { skip }, () => {
  const wasm = assemble(`(module (import "a" "b" (func $b (param i32) (result i32))) (memory 1) (data (i32.const 16) "ab")
    (func (export "f") (result i32) (call $b (i32.load8_u (i32.const 17)))))`);
  const module = new WebAssembly.Module(trace(wasm, 18));
  const { f, used } = new WebAssembly.Instance(module, { a: { b: (x) => x + 1 } }).exports;
  assert.equal(f(), 99);
  assert.deepEqual([...new Uint8Array(used.buffer).slice(16, 18)], [0, 2]);
});
