// Makes a WebAssembly file note which bytes of its data the program really uses.
//
//   node trace.js <in> <out> <end of the data>
//
// The notes are in a second memory named ``used``, with a byte for each address
// below the end: 0 if nothing touched it, 1 if it was written before it was read,
// and 2 if the program read the value that the file gave it.
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { addFunctions, append, countFunctions, leb, LOADS, mapInstructions, mapSections, Reader, signed } from "./blocks.js";

const I32 = 0x7f, I64 = 0x7e, F32 = 0x7d, F64 = 0x7c;
// Bytes written, and the type of the value, by instruction.
const STORES = { 0x36: [4, I32], 0x37: [8, I64], 0x38: [4, F32], 0x39: [8, F64], 0x3a: [1, I32], 0x3b: [2, I32], 0x3c: [1, I64], 0x3d: [2, I64], 0x3e: [4, I64] };

const constant = (value) => [0x41, ...signed(value)];
const get = (index) => [0x20, index];
const set = (index) => [0x21, index];

/** Mark ``size`` bytes at ``address + offset``, all i32 parameters, unless noted already. */
const marker = (note, limit, returns) => ({
  parameters: [I32, I32, I32],
  results: returns ? [I32] : [],
  locals: [[1, I32]],
  body: [
    ...get(0), ...get(1), 0x6a, ...set(3),
    0x02, 0x40, 0x03, 0x40, // block, loop
    ...get(2), 0x45, 0x0d, 1, // no bytes left
    ...get(3), ...constant(limit), 0x4f, 0x0d, 1, // past the data
    ...get(3), 0x2d, 0x40, 1, 0, 0x45, 0x04, 0x40, // if nothing is noted
    ...get(3), ...constant(note), 0x3a, 0x40, 1, 0, 0x0b,
    ...get(3), ...constant(1), 0x6a, ...set(3),
    ...get(2), ...constant(1), 0x6b, ...set(2),
    0x0c, 0, 0x0b, 0x0b,
    ...(returns ? get(0) : []),
  ],
});

export function trace(wasm, limit) {
  const functions = countFunctions(wasm);
  const READ = functions, WROTE = functions + 1, COPY = functions + 2, FILL = functions + 3;
  const call = (index) => [0x10, ...leb(index)];
  const added = [
    marker(2, limit, true),
    marker(1, limit, false),
    { parameters: [I32, I32, I32], results: [], locals: [], body: [
      ...get(1), ...constant(0), ...get(2), ...call(READ), 0x1a,
      ...get(0), ...constant(0), ...get(2), ...call(WROTE),
      ...get(0), ...get(1), ...get(2), 0xfc, 10, 0, 0,
    ] },
    { parameters: [I32, I32, I32], results: [], locals: [], body: [
      ...get(0), ...constant(0), ...get(2), ...call(WROTE), ...get(0), ...get(1), ...get(2), 0xfc, 11, 0,
    ] },
  ];
  const storeAt = {};
  for (const [code, [size, type]] of Object.entries(STORES)) {
    storeAt[code] = functions + added.length;
    added.push({ parameters: [I32, type, I32], results: [], locals: [], body: [
      ...get(0), ...get(2), ...constant(size), ...call(WROTE),
      ...get(0), ...get(2), 0x6a, ...get(1), Number(code), 0, 0,
    ] });
  }
  const change = (code, reader, start) => {
    if (code in LOADS) {
      const inner = new Reader(reader.bytes);
      inner.position = start + 1;
      inner.unsigned();
      return { before: Buffer.from([...constant(inner.unsigned()), ...constant(LOADS[code]), ...call(READ)]) };
    }
    if (code in STORES) {
      const inner = new Reader(reader.bytes);
      inner.position = start + 1;
      inner.unsigned();
      return { instead: Buffer.from([...constant(inner.unsigned()), ...call(storeAt[code])]) };
    }
    if (code === 0xfc && reader.bytes[start + 1] === 10) return { instead: Buffer.from(call(COPY)) };
    if (code === 0xfc && reader.bytes[start + 1] === 11) return { instead: Buffer.from(call(FILL)) };
    return null;
  };
  const changed = mapSections(wasm, (id, body) => {
    if (id === 5) return append(body, [[0, ...leb(Math.ceil(limit / 65536) || 1)]]);
    if (id === 7) return append(body, [[4, ...Buffer.from("used"), 2, 1]]);
    return id === 10 ? mapInstructions(body, change) : body;
  });
  return addFunctions(changed, added);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [input, output, limit] = process.argv.slice(2);
  writeFileSync(output, trace(readFileSync(input), Number(limit)));
}
