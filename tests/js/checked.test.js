import assert from "node:assert/strict";
import { test } from "node:test";
import { safeReads } from "../../src/wasm_pyshake/checked.js";
import { assemble, skip } from "./assemble.js";

const STACK = 65536;
/** How many reads in this code are safe without a check. */
const count = (code) =>
  safeReads(assemble(`(module (memory 1) (global $sp (mut i32) (i32.const ${STACK})) (func $call)
    (func (param $x i32) (param $y i32) (local $z i32) ${code}))`), STACK).size;

const read = "(drop (i32.load offset=4 (local.get $x)))";
const inY = "(drop (i32.load offset=4 (local.get $y)))";
for (const [name, code, safe] of [
  ["the same read again", read + read, 1],
  ["a smaller read at the same place", `${read} (drop (i32.load8_u offset=4 (local.get $x)))`, 1],
  ["a larger read at the same place", `(drop (i32.load8_u offset=4 (local.get $x))) ${read}`, 0],
  ["another offset", `${read} (drop (i32.load offset=8 (local.get $x)))`, 0],
  ["after the address changed", `${read} (local.set $x (local.get $y)) ${read}`, 0],
  ["after a call", `${read} (call $call) ${read}`, 1],
  ["what was written through an address that the value changes", `(i32.store offset=4 (local.get $x) (local.tee $x (local.get $y))) ${read}`, 0],
  ["after one branch", `(if (local.get $y) (then ${read}) (else)) ${read}`, 0],
  ["after a block that nothing leaves early", `(block ${read}) ${read}`, 1],
  ["after a block that something leaves early", `(block (br_if 0 (local.get $y)) ${read}) ${read}`, 0],
  ["after a switch", `(block (block (block (br_table 0 1 2 (local.get $y))) ${read}) ${read}) ${read}`, 0],
  ["in a loop that does not change the address", `${read} (loop ${read} (br_if 0 (local.get $y)))`, 1],
  ["in a loop that changes the address", `${read} (loop ${read} (local.set $x (local.get $z)) (br_if 0 (local.get $y)))`, 0],
  ["in a catch", `(try (do (call $call) ${read}) (catch_all ${read}))`, 0],
  ["before a try, in its catch", `${read} (try (do (call $call)) (catch_all ${read}))`, 1],
  ["after a catch that changes the address", `${read} (try (do (call $call)) (catch_all (local.set $x (i32.const 1)))) ${read}`, 0],
  ["the stack pointer itself", `(local.set $z (global.get $sp)) (drop (i32.load (local.get $z)))`, 0],
  ["in its own part of the stack", `(local.set $z (i32.sub (global.get $sp) (i32.const 16))) (drop (i32.load offset=12 (local.get $z))) (drop (i32.load offset=16 (local.get $z)))`, 1],
]) {
  test(`reads without a check: ${name}`, { skip }, () => assert.equal(count(code), safe));
}
