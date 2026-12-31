// Needs wasm-as from Binaryen: set WASM_AS, or WASM_PYSHAKE_WORK.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { constants, instrument, owners, strip } from "../../src/wasm_pyshake/blocks.js";

const work = process.env.WASM_PYSHAKE_WORK;
const sdk = work && readdirSync(work).find((name) => /^emsdk-[\d.]+$/.test(name));
const assembler = process.env.WASM_AS ?? (sdk && join(work, sdk, "upstream/bin/wasm-as"));
const skip = assembler ? false : "wasm-as is not available";
const folder = mkdtempSync(join(tmpdir(), "blocks-"));

const assemble = (text) => {
  writeFileSync(join(folder, "a.wat"), text);
  execFileSync(assembler, ["--all-features", join(folder, "a.wat"), "-o", join(folder, "a.wasm")]);
  return readFileSync(join(folder, "a.wasm"));
};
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
