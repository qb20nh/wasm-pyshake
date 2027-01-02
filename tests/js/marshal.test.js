import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { test } from "node:test";
import { encode } from "../../src/wasm_pyshake/runtime/marshal.js";

const python = (expression) =>
  execFileSync("uv", ["run", "-q", "python", "-c", `import marshal; print(marshal.dumps(${expression}, 2).hex())`], {
    encoding: "utf8",
  }).trim();

const same = (value, expression) =>
  assert.equal(Buffer.from(encode(value)).toString("hex"), python(expression));

test("encodes like marshal.dumps version 2", () => {
  same(
    { a: [null, true, false, 0, -1, 2147483647, -2147483648, 2147483648, 2 ** 40, -(2 ** 40), 1.5, 1e300] },
    '{"a": [None, True, False, 0, -1, 2147483647, -2147483648, 2147483648, 2**40, -2**40, 1.5, 1e300]}',
  );
  same({ s: ["", "a", "한글", "😀"], e: {}, l: [] }, '{"s": ["", "a", "한글", "😀"], "e": {}, "l": []}');
  same({ b: new Uint8Array([0, 255]), n: 10n ** 30n }, '{"b": bytes([0, 255]), "n": 10**30}');
  same({ x: [NaN, Infinity, -0] }, '{"x": [float("nan"), float("inf"), -0.0]}');
});

test("keeps lone surrogates", () => {
  same({ s: "\ud800x" }, '{"s": "\\ud800x"}');
});

test("names the place of a value it cannot send", () => {
  assert.throws(() => encode({ a: [1, undefined] }), /a\[1\].*undefined/);
  assert.throws(() => encode({ a: { b: () => 1 } }), /a\.b.*function/);
  assert.throws(() => encode({ a: new Date() }), /a.*Date/);
});
