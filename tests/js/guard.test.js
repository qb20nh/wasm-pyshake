import assert from "node:assert/strict";
import { test } from "node:test";
import { freeze, guard, READ, readData, locate, WRITTEN, WRITTEN_AT_START } from "../../src/wasm_pyshake/guard.js";
import { dataNotes, prepareData, restorer } from "../../src/wasm_pyshake/runtime/exact.js";
import { safeReads } from "../../src/wasm_pyshake/checked.js";
import { MissingCode, startInstance } from "../../src/wasm_pyshake/runtime/instance.js";
import { trace } from "../../src/wasm_pyshake/trace.js";
import { assemble, skip } from "./assemble.js";

const TEXT = "abcdefghijklmnopqrstuvwx";
const make = (body) => assemble(`(module (memory (export "memory") 1) (data (i32.const 16) "${TEXT}") (data (i32.const 60) "\\00\\04\\00\\00")
  (func (export "f") (param $x i32) (result i32) ${body}))`);
const start = (bytes) => new WebAssembly.Instance(new WebAssembly.Module(bytes), {}).exports;

const BREAK = 60; // where the program has the address after its data

/** The exact file for these inputs, and a function that runs it. */
const exact = (original, inputs) => {
  const wasm = locate(original, BREAK);
  const traced = start(trace(wasm, 64));
  for (const x of inputs) traced.f(x);
  const notes = new Uint8Array(traced.used.buffer).slice(0, 64).map((note) => [0, WRITTEN, READ][note]);
  notes.fill(READ, BREAK);
  const file = guard(wasm, notes, new Uint8Array(traced.stores.buffer));
  const run = (x) => {
    const module = new WebAssembly.Module(file);
    const { memory, f } = new WebAssembly.Instance(module, {}).exports;
    prepareData(memory, dataNotes(module));
    return f(x);
  };
  return { file, run };
};
const stops = (run) => assert.throws(run, WebAssembly.RuntimeError);

for (const [name, load, size] of [
  ["i32.load", "(i32.load (local.get $x))", 4], ["i32.load8_s", "(i32.load8_s (local.get $x))", 1],
  ["i32.load16_u", "(i32.load16_u (local.get $x))", 2],
  ["i64.load", "(i32.wrap_i64 (i64.shr_u (i64.load (local.get $x)) (i64.const 32)))", 8],
  ["i64.load32_u", "(i32.wrap_i64 (i64.load32_u (local.get $x)))", 4],
  ["f64.load", "(i32.wrap_i64 (i64.reinterpret_f64 (f64.load (local.get $x))))", 8],
  ["f32.load", "(i32.reinterpret_f32 (f32.load (local.get $x)))", 4],
]) {
  test(`${name} gives the same for data that was read, and stops for any other`, { skip }, () => {
    const wasm = make(load);
    const { file, run } = exact(wasm, [20]);
    assert.equal(run(20), start(wasm).f(20));
    for (let x = 16; x < 40 - size; x++) if (x !== 20) stops(() => run(x)); // Even if they overlap.
    assert.equal(readData(file).subarray(0, BREAK).filter((value) => value).length, size);
  });
}

test("the file has no byte that was not read", { skip }, () => {
  const { file } = exact(make("(i32.load8_u offset=2 (local.get $x))"), [16, 21]);
  const data = readData(file);
  assert.deepEqual([...data.keys()].filter((i) => i < BREAK && data[i]), [18, 23]);
});

test("zeros that were read are told from bytes that are missing", { skip }, () => {
  const { run } = exact(make("(i32.load8_u (local.get $x))"), [50]);
  assert.equal(run(50), 0);
  stops(() => run(51));
});

test("memory that is written before it is read works, also where it starts as zero", { skip }, () => {
  const wasm = make(`(if (local.get $x) (then (i32.store8 (i32.const 45) (local.get $x)))) (i32.load8_u (i32.const 45))`);
  const { run } = exact(wasm, [7]);
  assert.equal(run(9), 9);
  // This input reads the byte before anything wrote it: it is zero, not garbage.
  assert.equal(run(0), 0);
});

test("copies check what they copy", { skip }, () => {
  const wasm = make(`(memory.copy (i32.const 2000) (local.get $x) (i32.const 3)) (i32.load8_u (i32.const 2002))`);
  const { run } = exact(wasm, [17]);
  assert.equal(run(17), "d".charCodeAt(0));
  stops(() => run(18));
});

test("memory past the data is not checked", { skip }, () => {
  const { run } = exact(make("(i32.store (i32.const 3000) (local.get $x)) (i32.load (i32.const 3000))"), []);
  assert.equal(run(5), 5);
});

test("a small address with the offset of a table is checked", { skip }, () => {
  const { run } = exact(make("(i32.load8_u offset=20 (local.get $x))"), [1]);
  assert.equal(run(1), "f".charCodeAt(0));
  stops(() => run(2));
});

test("a negative index from an address after the data is checked", { skip }, () => {
  const { run } = exact(make("(i32.load8_u (i32.add (i32.const 100) (local.get $x)))"), [-80]);
  assert.equal(run(-80), "e".charCodeAt(0));
  stops(() => run(-81));
});

test("data that some call writes before it reads it is missing for the others", { skip }, () => {
  const wasm = make(`(if (local.get $x) (then (i32.store8 (i32.const 20) (local.get $x)))) (i32.load8_u (i32.const 20))`);
  const { run } = exact(wasm, [7]);
  stops(() => run(0));
});

test("the program does not notice the shadow, which is after all memory that it can use", { skip }, () => {
  const { file, run } = exact(make("(i32.load (i32.const 60))"), [0]);
  assert.equal(run(0), 1024);
  const notes = dataNotes(new WebAssembly.Module(file));
  assert.ok(notes.limit > 1024 + 1e8);
  assert.ok(notes.start + notes.shift >= notes.limit + notes.parts);
});

test("writing below the data does not change the data", { skip }, () => {
  const wasm = assemble(`(module (memory (export "memory") 1) (data (i32.const 1000) "ab") (data (i32.const 1020) "cdef\\00\\08\\00\\00")
    (func (export "f") (param $x i32) (result i32)
      (i32.store (local.get $x) (i32.const 5))
      (drop (i32.load (i32.const 1024)))
      (i32.load8_u (i32.const 1020))))`);
  const roomy = locate(wasm, 1024);
  const notes = new Uint8Array(1028);
  notes.fill(READ, 1020);
  notes.fill(WRITTEN_AT_START, 0, 200);
  const module = new WebAssembly.Module(guard(roomy, notes));
  const { memory, f } = new WebAssembly.Instance(module, {}).exports;
  const before = dataNotes(module);
  prepareData(memory, before);
  assert.equal(before.zero.length, 0);
  assert.equal(f(4), "c".charCodeAt(0));
});

for (const [name, store] of [
  ["i32.store", "(i32.store (i32.const 20) (local.get $x))"], ["i64.store", "(i64.store offset=4 (i32.const 16) (i64.extend_i32_u (local.get $x)))"],
  ["i32.store8", "(i32.store8 (i32.const 20) (local.get $x)) (i32.store8 (i32.const 21) (i32.const 0)) (i32.store16 (i32.const 22) (i32.const 0))"],
  ["memory.copy", "(i32.store (i32.const 100) (local.get $x)) (memory.copy (i32.const 20) (i32.const 100) (i32.const 4))"],
  ["memory.fill", "(memory.fill (i32.const 20) (local.get $x) (i32.const 4))"],
]) {
  test(`data that is replaced before it is read is not in the file, and does not stop the program: ${name}`, { skip }, () => {
    const wasm = make(`(if (i32.lt_u (local.get $x) (i32.const 50)) (then ${store})) (i32.load (i32.const 20))`);
    const { file, run } = exact(wasm, [7]);
    assert.equal(run(7), start(wasm).f(7));
    assert.equal(run(9), start(wasm).f(9));
    stops(() => run(60)); // Now it would need the value from the file.
    assert.equal(readData(file).subarray(0, BREAK).filter((value) => value).length, 0);
  });
}

test("a frozen program goes on from where it was", { skip }, () => {
  const wasm = assemble(`(module (memory (export "memory") 2) (data (i32.const 16) "ab") (data (i32.const 60) "\\00\\04\\00\\00")
    (func $__wasm_call_ctors (export "ctors") (i32.store8 (i32.const 16) (i32.const 0)))
    (func (export "begin") (i32.store8 (i32.const 17) (i32.const 120)) (i32.store8 (i32.const 90000) (i32.const 7)) (i32.store (i32.const 60) (i32.const 90112)))
    (func (export "f") (param $x i32) (result i32) (i32.load8_u (local.get $x))))`);
  const first = start(wasm);
  first.begin();
  const frozen = locate(freeze(wasm, new Uint8Array(first.memory.buffer).slice(0, 90112)), BREAK);
  const then = start(frozen);
  then.ctors(); // This would set memory up again.
  assert.deepEqual([16, 17, 90000].map(then.f), ["a".charCodeAt(0), 120, 7]);
  assert.ok(then.memory.buffer.byteLength > 1e8); // It never has to ask for more.
});

test("after a call, memory is as before in all places that the program can read", { skip }, () => {
  const wasm = make(`(if (i32.lt_u (local.get $x) (i32.const 50)) (then (i32.store (i32.const 20) (local.get $x)) (i32.store8 (i32.const 17) (i32.const 9))))
    (i32.add (i32.load (i32.const 20)) (i32.load8_u (i32.const 16)))`);
  const { file } = exact(wasm, [7]);
  const module = new WebAssembly.Module(file);
  const { memory, f } = new WebAssembly.Instance(module, {}).exports;
  const notes = dataNotes(module);
  prepareData(memory, notes);
  const bytes = () => new Uint8Array(memory.buffer);
  const saved = bytes().slice(0, 1024);
  const before = bytes().slice(notes.limit);
  const restore = restorer(bytes, saved, notes);
  assert.equal(f(7), 7 + "a".charCodeAt(0));
  bytes()[saved.length + 5] = 1;
  restore(saved.length + 10);
  assert.deepEqual(bytes().slice(1024, 1034), new Uint8Array(10));
  assert.ok(Buffer.from(before).equals(bytes().subarray(notes.limit)));
  stops(() => f(60)); // The value that the first call wrote is gone.
});

test("reads that are certain to be there are not checked, and all others are", { skip }, () => {
  const wasm = assemble(`(module (memory (export "memory") 1) (data (i32.const 16) "abcdefgh") (data (i32.const 60) "\\00\\04\\00\\00")
    (func (export "f") (param $x i32) (param $other i32) (result i32) (local $sum i32)
      (local.set $sum (i32.load8_u offset=1 (local.get $x)))
      (if (local.get $other) (then (local.set $x (local.get $other))) (else (local.set $sum (i32.load8_u offset=1 (local.get $x)))))
      (local.set $sum (i32.add (local.get $sum) (i32.load8_u offset=1 (local.get $x))))
      (loop $again
        (local.set $sum (i32.add (local.get $sum) (i32.load8_u offset=1 (local.get $x))))
        (local.set $x (i32.add (local.get $x) (i32.const 1)))
        (br_if $again (i32.lt_u (local.get $x) (i32.const 18))))
      (i32.add (local.get $sum) (i32.load8_u (i32.const 17)))))`);
  // The second read is certain. The one after the branches and the one in the loop are not.
  assert.equal(safeReads(wasm, 65536, (address) => address === 17).size, 2);
  const roomy = locate(wasm, BREAK);
  const notes = new Uint8Array(64).fill(READ, 17, 19).fill(READ, 60);
  const module = new WebAssembly.Module(guard(roomy, notes));
  const { memory, f } = new WebAssembly.Instance(module, {}).exports;
  prepareData(memory, dataNotes(module));
  assert.equal(f(16, 0), start(wasm).f(16, 0));
  stops(() => f(16, 20));
  stops(() => f(19, 0));
});

test("a call that used memory after the limit needs the full build", { skip }, async () => {
  const wasm = assemble(`(module (memory (export "memory") 1) (data (i32.const 16) "text") (data (i32.const 60) "\\00\\04\\00\\00")
    (func (export "malloc") (param i32) (result i32) (i32.const 2000))
    (func (export "call") (param $x i32) (param $size i32) (result i32)
      (i32.store (i32.const 60) (i32.mul (i32.load8_u (local.get $x)) (i32.const 1000000))) (i32.const 1))
    (func (export "result_data") (result i32) (i32.const 16))
    (func (export "result_size") (result i32) (i32.const 4))
    (func (export "heap_end") (result i32) (i32.load (i32.const 60)))
    (func (export "missing_name") (result i32) (i32.const 0)))`);
  const started = Buffer.concat([wasm, Buffer.from("\x00\x10\x0fpyshake.started", "latin1")]);
  const notes = new Uint8Array(64).fill(READ, 16, 20).fill(READ, 60);
  const module = new WebAssembly.Module(guard(locate(started, BREAK), notes));
  const instance = await startInstance(null, module);
  assert.equal(new TextDecoder().decode(instance.call(Uint8Array.of(100)).bytes), "text");
  assert.throws(() => instance.call(Uint8Array.of(200)), MissingCode);
});
