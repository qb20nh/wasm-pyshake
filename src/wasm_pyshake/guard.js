// Makes a file that has only the data that a program read, and that notices when
// the program reads anything else.
//
//   node guard.js <in> <out> <used> <break>
//
// ``used`` has a note for each byte of data, as node.js writes them. ``break`` is the
// address of the variable with the first address that the program has not used. That
// is moved up, to make room for a shadow: a byte for each byte of data, which is not
// zero if that one is missing.
//
// In the new file, a byte that was read has its value xor KEY, and any other one is
// zero, so it takes no room. exact.js runs before the program: it finds the missing
// bytes that way, marks them in the shadow, and restores the values of the others.
// Every instruction that reads memory then looks at the shadow first, and stops if a
// byte is missing. The section ``pyshake`` has what exact.js must know.
//
// JavaScript can read missing data without a stop. It only does so to print messages
// and to open files, of which there are none.
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { addFunctions, countFunctions, leb, LOADS, mapInstructions, mapSections, Reader, signed } from "./blocks.js";

const I32 = 0x7f, I64 = 0x7e, F32 = 0x7d, F64 = 0x7c;
// Notes of node.js: a byte that was written before it was read, always or in some calls.
export const WRITTEN_AT_START = 1, WRITTEN = 2, READ = 3;
const resultOf = (code) => (code === 0x29 || code >= 0x30 ? I64 : { 0x2a: F32, 0x2b: F64 }[code] ?? I32);
// The instruction that reads as many bytes from the shadow, and whether as an i64.
const SHADOW_LOAD = { 1: [0x2d, 0], 2: [0x2f, 0], 4: [0x28, 0], 8: [0x29, 1] };

/** The data of a file as one piece of memory, from address zero. */
export function readData(wasm) {
  const pieces = [];
  mapSections(wasm, (id, body) => {
    if (id !== 11) return;
    const reader = new Reader(body);
    for (let count = reader.unsigned(); count--; ) {
      if (reader.unsigned() !== 0 || body[reader.position++] !== 0x41) throw new Error("Expected data with a fixed address");
      const address = Number(reader.signed());
      reader.position++;
      const size = reader.unsigned();
      pieces.push([address, body.subarray(reader.position, (reader.position += size))]);
    }
  });
  const memory = new Uint8Array(Math.max(...pieces.map(([address, data]) => address + data.length)));
  for (const [address, data] of pieces) memory.set(data, address);
  return memory;
}

/** Ranges as numbers: how far to go on, and how long the range is. */
const ranges = (length, inside) => {
  const result = [];
  let last = 0;
  for (let i = 0; i < length; i++) {
    if (!inside(i)) continue;
    const start = i;
    while (i < length && inside(i)) i++;
    result.push(start - last, i - start);
    last = i;
  }
  return result;
};

// The longest that one instruction reads. The shadow has room for that at both ends.
const EDGE = 8;

export function guard(wasm, used, breakAt) {
  const memory = new Uint8Array(Math.max(used.length, readData(wasm).length));
  memory.set(readData(wasm));
  if (memory.length > used.length) throw new Error("There are not enough notes for this data");
  const start = Math.max(0, memory.findIndex((value) => value) - EDGE) & ~7;
  const size = ((memory.length - start + 15) & ~7) + EDGE;
  const words = new DataView(memory.buffer);
  const first = words.getUint32(breakAt, true);
  // The shadow of the byte at an address is this much after it.
  const shift = first - start;
  words.setUint32(breakAt, first + size + EDGE, true);
  if (first % 8 || first < memory.length) throw new Error("The program does not start where it should");
  if (used[breakAt] !== READ) throw new Error("The program did not look where its memory starts");

  // A byte whose value is KEY would look as if it was missing. Take the rarest value.
  const seen = new Array(256).fill(0);
  memory.forEach((value, i) => used[i] === READ && seen[value]++);
  const key = seen.indexOf(Math.min(...seen.slice(1)), 1);
  const data = memory.map((value, i) => (used[i] === READ ? value ^ key : 0));
  // These are not in the data, but they are not missing either.
  const alsoKey = ranges(memory.length, (i) => used[i] === READ && memory[i] === key);
  const zero = ranges(memory.length, (i) => used[i] === WRITTEN_AT_START || (used[i] === WRITTEN && !memory[i]));

  const functions = countFunctions(wasm);
  const added = [];
  const made = new Map();
  const get = [0x20, 0];
  // The address, or the end of the shadow if it is outside the data. This has no
  // branch, so all of it runs, and nothing in it depends on guesses of the processor.
  const place = (address, local) => [
    ...address, 0x41, ...signed(start), 0x6b, 0x22, local, // address - start
    0x41, ...signed(size), // the end
    0x20, local, 0x41, ...signed(size), 0x49, 0x1b, // select, if below the end
  ];
  const checked = (code, offset) => {
    const name = `${code} ${offset}`;
    if (!made.has(name)) {
      made.set(name, functions + added.length);
      const [load, wide] = SHADOW_LOAD[LOADS[code]];
      const address = offset ? [...get, 0x41, ...signed(offset), 0x6a] : get;
      added.push({ parameters: [I32], results: [resultOf(code)], locals: [[1, I32]], body: [
        ...place(address, 1), load, 0, ...leb(first),
        ...(wide ? [0x50, 0x45] : []), // is it not zero?
        0x04, 0x40, 0x00, 0x0b,
        ...get, code, 0, ...leb(offset),
      ] });
    }
    return made.get(name);
  };
  let copy;
  const change = (code, reader, at) => {
    if (code in LOADS) {
      const inner = new Reader(reader.bytes, at + 1);
      inner.unsigned();
      return { instead: Buffer.from([0x10, ...leb(checked(code, inner.unsigned()))]) };
    }
    if (code === 0xfc && reader.bytes[at + 1] === 10) {
      copy ??= functions + added.push({ parameters: [I32, I32, I32], results: [], locals: [[2, I32]], body: [
        0x02, 0x40,
        0x20, 1, 0x41, ...signed(start + size), 0x4f, 0x0d, 0, // the source is after the data
        0x03, 0x40,
        0x20, 3, 0x20, 2, 0x4f, 0x0d, 1, // all bytes checked
        ...place([0x20, 1, 0x20, 3, 0x6a], 4), 0x2d, 0, ...leb(first), 0x04, 0x40, 0x00, 0x0b,
        0x20, 3, 0x41, 1, 0x6a, 0x21, 3, 0x0c, 0, 0x0b, 0x0b,
        0x20, 0, 0x20, 1, 0x20, 2, 0xfc, 10, 0, 0,
      ] }) - 1;
      return { instead: Buffer.from([0x10, ...leb(copy)]) };
    }
    return null;
  };
  const guarded = addFunctions(mapSections(wasm, (id, body) => (id === 10 ? mapInstructions(body, change) : body)), added);
  const { count, body: segments } = writeData(data);
  const notes = Buffer.from(JSON.stringify({ start, end: memory.length, size: size + EDGE, shift, key, alsoKey, zero }));
  const section = Buffer.concat([Buffer.of(7), Buffer.from("pyshake"), notes]);
  return Buffer.concat([
    mapSections(guarded, (id, body) => (id === 11 ? segments : id === 12 ? leb(count) : body)),
    Buffer.of(0), leb(section.length), section,
  ]);
}

/** A data section for this memory, without its zeros. */
export function writeData(memory) {
  const parts = [];
  let count = 0;
  for (let i = 0; i < memory.length; i++) {
    if (!memory[i]) continue;
    const start = i;
    while (i < memory.length && memory[i]) i++;
    parts.push(Buffer.from([0, 0x41, ...signed(start), 0x0b, ...leb(i - start)]), memory.subarray(start, i));
    count++;
  }
  return { count, body: Buffer.concat([leb(count), ...parts]) };
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [input, output, used, breakAt] = process.argv.slice(2);
  writeFileSync(output, guard(readFileSync(input), readFileSync(used), Number(breakAt)));
}
