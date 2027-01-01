// The fallback logic, with a stand-in for the interpreter.
import assert from "node:assert/strict";
import { test } from "node:test";
import { createPython, MissingCode, PythonError } from "../../src/wasm_pyshake/runtime/python.js";

// A file that is only good for being told apart. The stand-in below knows it.
const empty = new WebAssembly.Module(Uint8Array.of(0, 0x61, 0x73, 0x6d, 1, 0, 0, 0));
const program = (behaviour) => async ({ instantiateWasm }) => {
  const memory = new Uint8Array(1 << 16);
  let outcome;
  let app = null;
  let next = 1000;
  await new Promise((done) => instantiateWasm({}, done));
  return {
    HEAPU8: memory,
    _malloc: (size) => (next += size) - size,
    _missing_name: () => 500,
    _heap_end: () => 4000,
    _start_python: (at) => ((app = memory[at]), 0),
    _call(at, size) {
      memory[600]++;
      outcome = behaviour(app, new TextDecoder().decode(memory.slice(at, at + size)), memory);
      memory.set(new TextEncoder().encode(outcome), 2000);
      return outcome.startsWith("\n") ? 2 : 1;
    },
    _result_data: () => 2000,
    _result_size: () => new TextEncoder().encode(outcome).length,
  };
};
const build = (id, log = []) => async () => {
  log.push(id);
  return { wasm: empty, app: Uint8Array.of(id) };
};
const trap = () => {
  throw new WebAssembly.RuntimeError("unreachable");
};
const text = (value) => new TextEncoder().encode(value);
const ask = async (python, value) => {
  const { bytes, full } = await python.callRaw(text(value));
  return [new TextDecoder().decode(bytes), full];
};

test("loads the full build only when code is missing, and then stays with it", async () => {
  const log = [];
  const createModule = program((app, data) => (app === 1 && data === "rare" ? trap() : `${data}!`));
  const python = createPython({ createModule, small: build(1, log), full: build(2, log) });
  assert.deepEqual(await ask(python, "a"), ["a!", false]);
  assert.deepEqual(log, [1]);
  assert.deepEqual(await ask(python, "rare"), ["rare!", true]);
  assert.deepEqual(await ask(python, "b"), ["b!", true]);
  assert.deepEqual(log, [1, 2]);
});

test("a failed download of the full build is reported and retried", async () => {
  let tries = 0;
  const createModule = program((app) => (app === 1 ? trap() : "fine"));
  const full = async () => {
    if (!tries++) throw new Error("offline");
    return build(2)();
  };
  const python = createPython({ createModule, small: build(1), full });
  await assert.rejects(ask(python, "x"), /Could not load the full build: offline/);
  assert.deepEqual(await ask(python, "x"), ["fine", true]);
});

test("an exception from Python is not a reason for the full build", async () => {
  const log = [];
  const createModule = program(() => "\nKeyError\n'a'\n\nb");
  const python = createPython({ createModule, small: build(1, log), full: build(2, log) });
  await assert.rejects(ask(python, "x"), (error) => {
    assert.ok(error instanceof PythonError);
    assert.deepEqual([error.name, error.message], ["KeyError", "'a'\n\nb"]);
    return true;
  });
  assert.deepEqual(log, [1]);
});

test("without a full build, the error says so and the next call works", async () => {
  const createModule = program((app, data) => (data === "rare" ? trap() : data));
  const python = createPython({ createModule, small: build(1) });
  await assert.rejects(ask(python, "rare"), MissingCode);
  assert.deepEqual(await ask(python, "a"), ["a", false]);
});

test("each call starts from the same memory, also when calls overlap", async () => {
  const createModule = program((app, data, memory) => `${data}${memory[600]}`);
  const python = createPython({ createModule, small: build(1) });
  const results = await Promise.all(["a", "b", "c"].map((value) => ask(python, value)));
  assert.deepEqual(results.map(([value]) => value), ["a1", "b1", "c1"]);
});

test("text comes back as Python had it", async () => {
  const shown = async (...bytes) => {
    const createModule = async (options) => {
      const module = await program(() => "x")(options);
      return { ...module, _call: () => (module.HEAPU8.set(bytes, 2000), 1), _result_size: () => bytes.length };
    };
    return createPython({ createModule, small: build(1) }).call({});
  };
  assert.equal(await shown(0xef, 0xbb, 0xbf, 0x61), "\ufeffa");
  assert.equal(await shown(0x61, 0xed, 0xa0, 0x80, 0xed, 0x95, 0x9c, 0xed, 0xbf, 0xbf), "a\ud800한\udfff");
});
