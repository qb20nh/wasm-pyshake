// Makes a file that has only the data that a program read, and that notices when
// the program reads anything else.
//
//   node guard.js <in> <out> <used> <shadow>
//
// ``used`` has a note for each byte of data, from trace.js. ``shadow`` is an address
// from which the runtime reserves as much memory as there is data.
//
// In the new file, a byte that was read has its value xor KEY, and any other one is
// zero, so it takes no room. exact.js runs before the program: it finds the missing
// bytes that way, marks them in the shadow, and restores the values of the others.
// Every instruction that reads memory then looks at the shadow first, and stops if a
// byte is missing. The section ``pyshake`` has what exact.js must know.
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { addFunctions, countFunctions, leb, LOADS, mapInstructions, mapSections, Reader, signed } from "./blocks.js";

const I32 = 0x7f, I64 = 0x7e, F32 = 0x7d, F64 = 0x7c;
const READ = 2, WRITTEN = 1;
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

export function guard(wasm, used, shadow) {
  const end = used.length;
  const memory = new Uint8Array(end);
  memory.set(readData(wasm).subarray(0, end));
  // A byte whose value is KEY would look as if it was missing. Take the rarest value.
  const seen = new Array(256).fill(0);
  for (let i = 0; i < end; i++) if (used[i] === READ) seen[memory[i]]++;
  const key = seen.indexOf(Math.min(...seen.slice(1)), 1);
  const data = memory.map((value, i) => (used[i] === READ ? value ^ key : 0));
  // These are not in the data, but they are not missing either.
  const alsoKey = ranges(end, (i) => used[i] === READ && memory[i] === key);
  const zero = ranges(end, (i) => used[i] === WRITTEN);
  let lost = 0;
  for (let i = 0; i < end; i++) if (used[i] === WRITTEN && memory[i]) lost++;
  if (lost) throw new Error(`${lost} bytes are written before they are read, but not zero`);

  const first = countFunctions(wasm);
  const added = [];
  const made = new Map();
  const get = [0x20, 0];
  const checked = (code, offset) => {
    const name = `${code} ${offset}`;
    if (!made.has(name)) {
      made.set(name, first + added.length);
      const [load, wide] = SHADOW_LOAD[LOADS[code]];
      added.push({ parameters: [I32], results: [resultOf(code)], locals: [], body: [
        ...get, 0x41, ...signed(end), 0x49, 0x04, 0x40, // if the address can be in the data
        ...get, load, 0, ...leb(shadow + offset),
        ...(wide ? [0x50, 0x45] : []), // is it not zero?
        0x04, 0x40, 0x00, 0x0b, 0x0b,
        ...get, code, 0, ...leb(offset),
      ] });
    }
    return made.get(name);
  };
  let copy;
  const change = (code, reader, start) => {
    if (code in LOADS) {
      const inner = new Reader(reader.bytes, start + 1);
      inner.unsigned();
      return { instead: Buffer.from([0x10, ...leb(checked(code, inner.unsigned()))]) };
    }
    if (code === 0xfc && reader.bytes[start + 1] === 10) {
      copy ??= first + added.push({ parameters: [I32, I32, I32], results: [], locals: [[1, I32]], body: [
        0x20, 1, 0x41, ...signed(end), 0x49, 0x04, 0x40, // if the source can be in the data
        0x02, 0x40, 0x03, 0x40,
        0x20, 3, 0x20, 2, 0x4f, 0x0d, 1, // all bytes checked
        0x20, 1, 0x20, 3, 0x6a, 0x2d, 0, ...leb(shadow), 0x04, 0x40, 0x00, 0x0b,
        0x20, 3, 0x41, 1, 0x6a, 0x21, 3, 0x0c, 0, 0x0b, 0x0b, 0x0b,
        0x20, 0, 0x20, 1, 0x20, 2, 0xfc, 10, 0, 0,
      ] }) - 1;
      return { instead: Buffer.from([0x10, ...leb(copy)]) };
    }
    return null;
  };
  const guarded = addFunctions(mapSections(wasm, (id, body) => (id === 10 ? mapInstructions(body, change) : body)), added);
  const { count, body: segments } = writeData(data);
  const notes = Buffer.from(JSON.stringify({ end, shadow, key, alsoKey, zero }));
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
  const [input, output, used, shadow] = process.argv.slice(2);
  writeFileSync(output, guard(readFileSync(input), readFileSync(used), Number(shadow)));
}
