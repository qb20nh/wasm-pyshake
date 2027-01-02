import assert from "node:assert/strict";
import { test } from "node:test";
import { constants, countFunctions, instrument, owners, prune, stops, strip } from "../../src/wasm_pyshake/blocks.js";
import { assemble, skip } from "./assemble.js";

const start = (wasm) => new WebAssembly.Instance(new WebAssembly.Module(wasm), {}).exports;
const measure = (wasm, inputs) => {
  const run = start(instrument(wasm));
  const results = inputs.map((x) => run.f(x));
  return { results, marks: new Uint8Array(run.cov.buffer) };
};

const program = (body, extra = "") => `(module (memory 1) (tag $t (param i32)) ${extra}
  (func $boom (param i32) (throw $t (local.get 0)))
  (func (export "f") (param $x i32) (result i32) (local $n i32) ${body}))`;
const x = "(local.get $x)";
const cases = {
  "if and else": `(if (result i32) ${x} (then (i32.const 10)) (else (i32.const 20)))`,
  "if without else": `(if (i32.gt_s ${x} (i32.const 1)) (then (return (i32.const 7)))) (i32.const 8)`,
  "nested if": `(if (result i32) ${x} (then (if (result i32) (i32.eq ${x} (i32.const 2)) (then (i32.const 5)) (else (i32.const 6)))) (else (i32.const 1)))`,
  loop: `(loop $again (local.set $n (i32.add (local.get $n) (i32.const 3))) (br_if $again (i32.lt_s (local.get $n) ${x}))) (local.get $n)`,
  "branch out of a block": `(block $out (br_if $out (i32.eqz ${x})) (return (i32.const 4))) (i32.const 9)`,
  "table of branches": `(block $c (block $b (block $a (br_table $a $b $c ${x})) (return (i32.const 1))) (return (i32.const 2))) (i32.const 3)`,
  exception: `(try (result i32) (do (if (i32.gt_s ${x} (i32.const 1)) (then (call $boom ${x}))) (i32.const 0)) (catch $t (i32.add (i32.const 100))))`,
  "exception table": `(block $h (result i32) (try_table (catch $t $h) (if (i32.gt_s ${x} (i32.const 1)) (then (call $boom ${x})))) (return (i32.const 0))) (i32.add (i32.const 50))`,
  "block with a value": `(i32.add (block $v (result i32) (drop (br_if $v (i32.const 5) ${x})) (i32.const 6)) (i32.const 1))`,
};

for (const [name, body] of Object.entries(cases)) {
  test(`strip keeps what ran, and stops elsewhere: ${name}`, { skip }, () => {
    const wasm = assemble(program(body));
    const wanted = [0, 1, 2, 3].map((value) => start(wasm).f(value));
    for (const value of [0, 1, 2, 3]) {
      const { results, marks } = measure(wasm, [value]);
      assert.deepEqual(results, [wanted[value]]);
      const small = strip(wasm, marks);
      assert.ok(small.length <= wasm.length);
      assert.equal(start(small).f(value), wanted[value]);
      for (const other of [0, 1, 2, 3]) {
        const run = start(small);
        try {
          assert.equal(run.f(other), wanted[other]); // Right, or not at all.
        } catch (error) {
          assert.ok(error instanceof WebAssembly.RuntimeError, String(error));
        }
      }
    }
  });
}

test("an input that takes a new branch stops", { skip }, () => {
  const wasm = assemble(program(cases["if and else"]));
  const small = strip(wasm, measure(wasm, [1]).marks);
  assert.throws(() => start(small).f(0), WebAssembly.RuntimeError);
});

test("owners name the function of each place", { skip }, () => {
  const wasm = assemble(program(cases["if and else"]));
  assert.deepEqual(owners(wasm), [0, 1, 1, 1, 1]);
});

test("constants include both halves of a long number, and offsets", { skip }, () => {
  const wasm = assemble(
    program(`(i64.store offset=77 (i32.const 0) (i64.const 0x0000123400005678)) (i32.const -4)`),
  );
  for (const value of [77, 0x1234, 0x5678, 0xfffffffc]) assert.ok(constants(wasm).includes(value));
});

test("an instruction that is not known is refused, not skipped", { skip }, () => {
  const wasm = assemble(`(module (type $t (func (result i32))) (memory 1) (func $g (type $t) (i32.const 6))
    (elem declare func $g) (func (export "f") (result i32) (call_ref $t (ref.func $g))))`);
  assert.throws(() => instrument(wasm), /0x14 .* is not supported/);
});

test("code after a call that did not return is left out", { skip }, () => {
  const wasm = assemble(program(`(try (result i32) (do (call $boom ${x}) (i32.const 77)) (catch $t))`));
  const small = strip(wasm, measure(wasm, [5]).marks);
  assert.equal(start(small).f(5), 5);
  assert.ok(small.length < wasm.length && !constants(small).includes(77));
});

test("C++ exceptions can be read, marked and stripped", { skip }, () => {
  const wasm = assemble(`(module (tag $e (param i32)) (memory (export "memory") 1) (func (export "f") (param $x i32) (result i32)
    (try (result i32) (do (if (local.get $x) (then (throw $e (local.get $x)))) (i32.const 1))
      (catch $e (i32.const 5) (i32.add)) (catch_all (i32.const 9)))))`);
  const run = (file) => new WebAssembly.Instance(new WebAssembly.Module(file), {}).exports;
  const marked = run(instrument(wasm));
  assert.equal(marked.f(2), 7);
  assert.equal(marked.f(0), 1);
  const small = strip(wasm, new Uint8Array(marked.cov.buffer).slice(0, owners(wasm).length));
  assert.equal(run(small).f(2), 7);
});

test("functions that only stop leave the table and the file", { skip }, () => {
  const wasm = assemble(`(module (type $t (func (result i32))) (table 9 funcref) (memory 1)
    (func $gone (result i32) (local i64) (unreachable))
    (func $one (result i32) (i32.const 1))
    (func $also (param i32) (unreachable))
    (func $two (result i32) (call $one) (i32.const 1) (i32.add))
    (elem (i32.const 1) $gone $one $gone $gone $two $also $one $known)
    (func $known (export "known") (unreachable))
    (func (export "at") (param i32) (result i32) (call_indirect (type $t) (local.get 0)))
    (func (export "direct") (param i32) (result i32) (if (local.get 0) (then (call $also (i32.const 5)))) (call $two)))`);
  const before = new WebAssembly.Instance(new WebAssembly.Module(wasm)).exports;
  const small = prune(wasm);
  const after = new WebAssembly.Instance(new WebAssembly.Module(small)).exports;
  const attempt = (call) => {
    try {
      return call();
    } catch (error) {
      assert.ok(error instanceof WebAssembly.RuntimeError);
      return "stops";
    }
  };
  for (let i = 0; i < 10; i++) assert.equal(attempt(() => after.at(i)), attempt(() => before.at(i)));
  for (const i of [0, 1]) assert.equal(attempt(() => after.direct(i)), attempt(() => before.direct(i)));
  assert.throws(() => after.known(), WebAssembly.RuntimeError);
  assert.deepEqual(stops(wasm), { functions: 2, slots: 5, of: 8 });
  assert.deepEqual(stops(small), { functions: 0, slots: 0, of: 3 });
  assert.equal(countFunctions(small), countFunctions(wasm) - 2);
});
