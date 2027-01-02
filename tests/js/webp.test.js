import assert from "node:assert/strict";
import { test } from "node:test";
import { Waiting } from "../../src/wasm_pyshake/runtime/instance.js";
import { createPython } from "../../src/wasm_pyshake/runtime/python.js";
import { animate, changes, webpSession } from "../../src/wasm_pyshake/runtime/webp.js";

const text = (value) => new TextEncoder().encode(value);
/** A file with one image, whose picture is these bytes. */
const still = (...bytes) => Uint8Array.from([
  ...text("RIFF"), 0, 0, 0, 0, ...text("WEBP"), ...text("ICCP"), 1, 0, 0, 0, 9, 0,
  ...text("VP8L"), bytes.length, 0, 0, 0, ...bytes, ...(bytes.length % 2 ? [0] : []),
]);

test("an animation has the picture, time and size of each frame", () => {
  const file = animate([still(1, 2, 3), still(4, 5)], {
    width: 300, height: 2, loop: 3, background: 0xff112233,
    frames: [{ x: 0, y: 0, width: 300, height: 2, duration: 40, blend: false }, { x: 4, y: 0, width: 9, height: 2, duration: 1000, blend: true }],
  });
  const view = new DataView(file.buffer);
  assert.equal(view.getUint32(4, true), file.length - 8);
  const chunks = [];
  for (let at = 12; at < file.length; ) {
    const size = view.getUint32(at + 4, true);
    chunks.push([String.fromCharCode(...file.slice(at, at + 4)), [...file.slice(at + 8, at + 8 + size)]]);
    at += 8 + size + (size % 2);
  }
  assert.deepEqual(chunks[0], ["VP8X", [0x12, 0, 0, 0, 43, 1, 0, 1, 0, 0]]);
  assert.deepEqual(chunks[1], ["ANIM", [0x33, 0x22, 0x11, 0xff, 3, 0]]);
  assert.deepEqual(chunks[2], ["ANMF", [0, 0, 0, 0, 0, 0, 43, 1, 0, 1, 0, 0, 40, 0, 0, 2, ...text("VP8L"), 3, 0, 0, 0, 1, 2, 3, 0]]);
  assert.deepEqual(chunks[3], ["ANMF", [2, 0, 0, 0, 0, 0, 8, 0, 0, 1, 0, 0, 1000 & 255, 1000 >> 8, 0, 0, ...text("VP8L"), 2, 0, 0, 0, 4, 5]]);
});

/** Runs ``program`` as often as it takes, as python.js does. */
const run = async (session, memory, program) => {
  for (let tries = 1; ; tries++) {
    session.begin(() => memory.buffer);
    try {
      return [program(session.imports), tries];
    } catch (error) {
      if (!(error instanceof Waiting)) throw error;
      await error.promise;
    }
  }
};

test("a call runs again until the browser has made every file", async () => {
  const memory = new Uint8Array(400);
  const encoder = {
    encode: async (pictures, quality) => pictures.map((p) => (quality < 1 ? still(1, 2, 3, 4, 5, 6) : still(p.pixels[0]))),
  };
  const [sizes, tries] = await run(webpSession(encoder), memory, (c) => [7, 8].map((colour) => {
    assert.equal(c.webp_start(1, 1), 1);
    memory.fill(colour, 0, 4);
    c.webp_frame(0, 0, 80);
    const size = c.webp_finish(0, 0, 0, 1);
    c.webp_take(10);
    assert.equal(memory[10 + size - 2], colour); // The smaller kind of file was chosen.
    return size;
  }));
  assert.equal(tries, 3); // For both files, and to the end.
  assert.equal(sizes[0], still(7).length);
});

test("frames that are the same become one longer frame", async () => {
  const memory = new Uint8Array(400);
  const encoder = { encode: async (pictures) => pictures.map((p) => still(p.pixels[0])) };
  const [file] = await run(webpSession(encoder), memory, (c) => {
    c.webp_start(1, 1);
    for (const [time, colour] of [[0, 1], [10, 1], [20, 2]]) {
      memory.fill(colour, 0, 4);
      c.webp_frame(0, time, 100);
    }
    const size = c.webp_finish(30, 0, 0, 0);
    c.webp_take(0);
    return size;
  });
  assert.equal(file, animate([still(1), still(2)], { width: 1, height: 1, frames: [{}, {}], loop: 0, background: 0 }).length);
});

test("a browser without an encoder says so", async () => {
  const session = webpSession({}, false);
  assert.deepEqual(await run(session, new Uint8Array(1), (c) => c.webp_start(1, 1)), [0, 1]);
});

test("a frame only has what changed, and the rest is transparent", () => {
  const W = 6, H = 3;
  const plain = () => new Uint32Array(W * H).fill(0xff112233);
  const before = plain(), after = plain();
  after[1 * W + 3] = after[2 * W + 4] = 0xff000001;
  const found = changes(new Uint8ClampedArray(after.buffer), new Uint8ClampedArray(before.buffer), W, H);
  // Places in the file are even numbers.
  assert.deepEqual([found.x, found.y, found.width, found.height, found.blend], [2, 0, 3, 3, true]);
  assert.deepEqual([...new Uint32Array(found.pixels.buffer)], [0, 0, 0, 0, 0xff000001, 0, 0, 0, 0xff000001]);
});

test("a frame that becomes see-through is stored as it is", () => {
  const before = new Uint32Array([0xff000001, 0xff000002]), after = new Uint32Array([0xff000001, 0x80000002]);
  const found = changes(new Uint8ClampedArray(after.buffer), new Uint8ClampedArray(before.buffer), 2, 1);
  assert.deepEqual([found.x, found.width, found.blend, ...new Uint32Array(found.pixels.buffer)], [0, 2, false, ...after]);
});

test("images from the start of the program are not those of a call", async () => {
  const session = webpSession({ encode: async (pictures) => pictures.map((p) => still(p.pixels[0])) });
  // A frozen stand-in for the interpreter, which saves one image at the start, and one in the call.
  const memory = new Uint8Array(1 << 16);
  const empty = new WebAssembly.Module(Uint8Array.of(0, 0x61, 0x73, 0x6d, 1, 0, 0, 0));
  const createModule = async ({ instantiateWasm, services }) => {
    await new Promise((done) => instantiateWasm({}, done));
    const save = (colour) => {
      services.webp_start(1, 1);
      memory.fill(colour, 0, 4);
      services.webp_frame(0, 0, 100);
      const size = services.webp_finish(0, 0, 0, 1);
      if (size < 0) throw new WebAssembly.RuntimeError("unreachable");
      services.webp_take(2000);
      return size;
    };
    let size;
    return {
      HEAPU8: memory, _malloc: () => 1000, _missing_name: () => 500, _heap_end: () => 4000,
      _start_python: () => (save(11), 0), _call: () => ((size = save(22)), 1),
      _result_data: () => 2000, _result_size: () => size,
    };
  };
  const python = createPython({ createModule, small: async () => ({ wasm: empty, app: new Uint8Array(1) }), session: async () => session });
  for (let i = 0; i < 2; i++) assert.deepEqual((await python.callRaw(new Uint8Array(1))).bytes, still(22));
});
