// Makes a file that has only the data that a program read, and that notices when
// the program reads anything else.
//
//   node guard.js freeze <in> <out> <break> <memory> <runtime.mjs>
//   node guard.js guard <in> <out> <used>
//
// First, ``freeze`` puts the memory that the program has after it started into the file.
// All calls begin from there, so what only the start needed is not used any more: its
// code, the Python code in app.bin, and all objects that no call looks at.
//
// Then it makes room for a shadow: a byte for each byte of data, which is
// not zero if that one is missing. ``break`` is the address of the variable with the
// first address that the program has not used, which this moves up. All measurements
// must be done after that: other addresses can make a program take other paths.
//
// ``used`` has a note for each byte of data, as node.js writes them. After those comes
// a byte for each instruction that writes memory: whether it replaces data that nobody
// read. That data is missing in the new file. So these instructions also note in the
// shadow that there is something now.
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
import { addFunctions, countBodies, countFunctions, findFunction, leb, LOADS, mapInstructions, mapSections, measureFunctions, Reader, replaceBody, signed } from "./blocks.js";
import { safeReads } from "./checked.js";
import { unpack } from "./runtime/exact.js";
import { isCopy, isFill, STORES } from "./trace.js";

const I32 = 0x7f, I64 = 0x7e, F32 = 0x7d, F64 = 0x7c;
// Notes of node.js: a byte that was written before it was read, always or in some calls.
export const WRITTEN_AT_START = 1, WRITTEN = 2, READ = 3;
const resultOf = (code) => (code === 0x29 || code >= 0x30 ? I64 : { 0x2a: F32, 0x2b: F64 }[code] ?? I32);
// The instruction that reads as many bytes from the shadow, and whether as an i64.
const SHADOW_LOAD = { 1: [0x2d, 0], 2: [0x2f, 0], 4: [0x28, 0], 8: [0x29, 1] };

function eachPiece(body, visit) {
  const reader = new Reader(body);
  for (let count = reader.unsigned(); count--; ) {
    if (reader.unsigned() !== 0 || body[reader.position++] !== 0x41) throw new Error("Expected data with a fixed address");
    const address = Number(reader.signed());
    reader.position++;
    const size = reader.unsigned();
    visit(address, body.subarray(reader.position, (reader.position += size)));
  }
}

/** The data of a file as one piece of memory, from address zero. */
export function readData(wasm) {
  const [packed] = WebAssembly.Module.customSections(new WebAssembly.Module(wasm), PACKED);
  if (packed) {
    const memory = new Uint8Array(1 << 28);
    return memory.slice(0, unpack(new Uint8Array(packed), memory));
  }
  const pieces = [];
  mapSections(wasm, (id, body) => {
    if (id === 11) eachPiece(body, (address, data) => pieces.push([address, data]));
  });
  const memory = new Uint8Array(Math.max(...pieces.map(([address, data]) => address + data.length)));
  for (const [address, data] of pieces) memory.set(data, address);
  return memory;
}

/** Ranges as numbers: how far to go on, and how long the range is. */
const ranges = (length, inside, wanted = () => true) => {
  const result = [];
  let last = 0;
  for (let i = 0; i < length; i++) {
    if (!inside(i)) continue;
    const start = i;
    let needed = false;
    for (; i < length && inside(i); i++) needed ||= wanted(i);
    if (!needed) continue;
    result.push(start - last, i - start);
    last = i;
  }
  return result;
};

// The longest that one instruction reads. The shadow has room for that at both ends.
const EDGE = 8;
// After the shadow comes a byte for so many bytes of it (a power of two). It is set when
// that part of the shadow changes, so that few of them have to be restored after a call.
const CHANGE = 12;

const ROOM = "pyshake.room", PACKED = "pyshake.data";
const PAGE = 65536;

const custom = (name, value) => section(name, Buffer.from(JSON.stringify(value)));
const section = (name, content) => {
  const body = Buffer.concat([leb(name.length), Buffer.from(name), content]);
  return Buffer.concat([Buffer.of(0), leb(body.length), body]);
};
const isRoom = (id, body) => id === 0 && body.subarray(1, 1 + body[0]).toString() === ROOM;

const STARTED = "pyshake.started";
/** So many pieces of data can be in one file. */
const MOST = 100_000;

const inFewPieces = (memory) => {
  let data, gap = 4;
  do data = writeData(memory, (gap *= 2));
  while (data.count >= MOST);
  return data;
};

/** The section for memory, with another size to start with. */
const withPages = (body, change) => {
  const reader = new Reader(body);
  const [count, flags, least] = [reader.unsigned(), body[reader.position++], reader.unsigned()];
  if (count !== 1) throw new Error("Expected one memory");
  return Buffer.concat([Buffer.of(1, flags), leb(change(least)), body.subarray(reader.position)]);
};

/** The file with this memory, and without the code that sets memory up. */
export function freeze(wasm, memory, glue) {
  const start = findFunction(wasm, "__wasm_call_ctors");
  const data = inFewPieces(memory);
  const imported = countFunctions(wasm) - countBodies(wasm);
  const frozen = mapSections(wasm, (id, body) => {
    if (id === 5) return withPages(body, (least) => Math.max(least, Math.ceil(memory.length / PAGE)));
    // Notes of the linker. They would be wrong now.
    if (id === 0 && /^(linking|reloc\.|\.debug)/.test(body.subarray(1, 1 + body[0]))) return null;
    if (id === 10) return replaceBody(body, start - imported, Buffer.of(0, 0x0b));
    if (id === 2 && glue) return renamed(body, importNames(glue));
    if (id === 7 && glue) return renamed(body, exportNames(glue), CALLED);
    return id === 11 ? data.body : id === 12 ? leb(data.count) : body;
  });
  return Buffer.concat([frozen, custom(STARTED, {})]);
}

// All that frozen.js and instance.js call.
const CALLED = ["memory", "malloc", "call", "result_data", "result_size", "heap_end", "missing_name"];
// runtime.mjs has the short names that Emscripten gave to everything.
const importNames = (glue) =>
  new Map([...glue.match(/wasmImports=\{([^}]*)\}/)[1].matchAll(/([\w$]+):_(\w+)/g)].map(([, short, name]) => [short, name]));
const exportNames = (glue) =>
  new Map([
    ...[...glue.matchAll(/Module\["_(\w+)"\]=wasmExports\["([\w$]+)"\]/g)].map(([, name, short]) => [short, name]),
    [glue.match(/wasmMemory=wasmExports\["([\w$]+)"\]/)[1], "memory"],
  ]);

/** An import or export section with other names, and only ``wanted`` ones. */
function renamed(body, names, wanted) {
  const reader = new Reader(body);
  const text = () => {
    const size = reader.unsigned();
    return body.subarray(reader.position, (reader.position += size)).toString();
  };
  const write = (value) => Buffer.concat([leb(value.length), Buffer.from(value)]);
  const kept = [];
  for (let count = reader.unsigned(); count--; ) {
    const module = wanted ? Buffer.alloc(0) : write(text());
    const short = text();
    const start = reader.position++;
    if (!wanted && body[start] === 4) reader.position++; // a tag
    reader.skip();
    const name = names.get(short);
    if (wanted ? wanted.includes(name) : true) kept.push(Buffer.concat([module, write(name ?? short), body.subarray(start, reader.position)]));
  }
  if (wanted && kept.length !== wanted.length) throw new Error("runtime.mjs does not have all names");
  return Buffer.concat([leb(kept.length), ...kept]);
}

/** Move what the program uses while it runs up, to make room for a shadow of its data. */
export function reserve(wasm, breakAt) {
  const memory = readData(wasm);
  const start = Math.max(0, memory.findIndex((value) => value) - EDGE) & ~7;
  const size = ((memory.length - start + 7) & ~7) + EDGE;
  const first = new DataView(memory.buffer).getUint32(breakAt, true);
  if (first % 8 || first < memory.length) throw new Error("The program does not start where it should");
  // Whole pages, so that all addresses change as little as possible.
  const pages = Math.ceil((size + EDGE + (size >> CHANGE) + 1) / PAGE);
  new DataView(memory.buffer).setUint32(breakAt, first + pages * PAGE, true);
  const data = inFewPieces(memory);
  const result = mapSections(wasm, (id, body) => {
    if (id === 5) return withPages(body, (least) => least + pages);
    return id === 11 ? data.body : id === 12 ? leb(data.count) : body;
  });
  return Buffer.concat([result, custom(ROOM, { start, size, first })]);
}

export function guard(wasm, used, stores = used.subarray(readData(wasm).length)) {
  let room;
  mapSections(wasm, (id, body) => {
    if (isRoom(id, body)) room = JSON.parse(body.subarray(1 + body[0]));
  });
  const { start, size, first } = room;
  const memory = readData(wasm);
  if (memory.length > used.length) throw new Error("There are not enough notes for this data");
  // The shadow of the byte at an address is this much after it.
  const shift = first - start;

  // A byte whose value is KEY would look as if it was missing. Take the rarest value.
  const seen = new Array(256).fill(0);
  memory.forEach((value, i) => used[i] === READ && seen[value]++);
  const key = seen.indexOf(Math.min(...seen.slice(1)), 1);
  const data = memory.map((value, i) => (used[i] === READ ? value ^ key : 0));
  // These are not in the data, but they are not missing either.
  const alsoKey = ranges(memory.length, (i) => used[i] === READ && memory[i] === key);
  // There are notes about the stack too, which is before the data.
  const written = (i) => used[i] === WRITTEN_AT_START || (used[i] === WRITTEN && !memory[i]);
  // Any byte that is zero can be in these too, which joins many short ranges.
  const zero = ranges(memory.length, (i) => i >= start && (written(i) || (!memory[i] && used[i] !== READ)), written);

  // ``start`` is a little before the data.
  const there = (i) => i < start || used[i] === READ || (i < memory.length && written(i));
  const present = (address, size) => address + size <= memory.length && [...Array(size).keys()].every((i) => there(address + i));
  const safe = safeReads(wasm, Math.ceil((start + EDGE) / PAGE) * PAGE, present);
  const sizes = measureFunctions(wasm);
  const functions = countFunctions(wasm);
  const added = [];
  const made = new Map();
  const get = [0x20, 0];
  // The address, or the end of the shadow if it is outside the data. This has no
  // branch, so all of it runs, and nothing in it depends on guesses of the processor.
  const place = (address, local) => [
    ...address, 0x41, ...signed(start), 0x6b, 0x22, ...leb(local), // address - start
    0x41, ...signed(size), // the end
    0x20, ...leb(local), 0x41, ...signed(size), 0x49, 0x1b, // select, if below the end
  ];
  const once = (name, make) => {
    if (!made.has(name)) made.set(name, functions + added.push(make()) - 1);
    return made.get(name);
  };
  const changes = first + size + EDGE;
  const changed = (local) => [0x20, local, 0x41, CHANGE, 0x76, 0x41, 1, 0x3a, 0, ...leb(changes)];
  const clears = (code, offset) =>
    once(`clear ${code} ${offset}`, () => {
      const [size, type] = STORES[code];
      const [zero, clear] = { 1: [0x41, 0x3a], 2: [0x41, 0x3b], 4: [0x41, 0x36], 8: [0x42, 0x37] }[size];
      const address = offset ? [...get, 0x41, ...signed(offset), 0x6a] : get;
      return { parameters: [I32, type], results: [], locals: [[1, I32]], body: [
        ...get, 0x20, 1, code, 0, ...leb(offset), ...place(address, 2), 0x22, 2, zero, 0, clear, 0, ...leb(first),
        ...changed(2),
      ] };
    });
  // The same for any number of bytes, given an address and a size.
  const clearAll = () =>
    once("clear", () => ({ parameters: [I32, I32], results: [], locals: [[2, I32]], body: [
      0x02, 0x40, 0x03, 0x40,
      0x20, 2, 0x20, 1, 0x4f, 0x0d, 1, // all bytes done
      ...place([0x20, 0, 0x20, 2, 0x6a], 3), 0x22, 3, 0x41, 0, 0x3a, 0, ...leb(first), ...changed(3),
      0x20, 2, 0x41, 1, 0x6a, 0x21, 2, 0x0c, 0, 0x0b, 0x0b,
    ] }));
  const thenClear = (name, inner) =>
    once(name, () => ({ parameters: [I32, I32, I32], results: [], locals: [], body: [
      0x20, 0, 0x20, 1, 0x20, 2, ...inner, 0x20, 0, 0x20, 2, 0x10, ...leb(clearAll()),
    ] }));
  let copy;
  let store = 0;
  const change = (code, reader, at, index) => {
    if (code in LOADS) {
      if (safe.has(at)) return null;
      const inner = new Reader(reader.bytes, at + 1);
      inner.unsigned();
      const offset = inner.unsigned();
      // This is not a call, as that would cost as much as the check itself.
      const own = sizes[index].locals;
      const [load, wide] = SHADOW_LOAD[LOADS[code]];
      return { instead: Buffer.from([
        ...place([0x22, ...leb(own), ...(offset ? [0x41, ...signed(offset), 0x6a] : [])], own + 1), load, 0, ...leb(first),
        ...(wide ? [0x50, 0x45] : []), 0x04, 0x40, 0x00, 0x0b, 0x20, ...leb(own), code, 0, ...leb(offset),
      ]) };
    }
    if (code in STORES) {
      if (!stores[store++]) return null;
      const inner = new Reader(reader.bytes, at + 1);
      inner.unsigned();
      return { instead: Buffer.from([0x10, ...leb(clears(code, inner.unsigned()))]) };
    }
    if (isFill(code, reader, at)) {
      return stores[store++] ? { instead: Buffer.from([0x10, ...leb(thenClear("fill", [0xfc, 11, 0]))]) } : null;
    }
    if (isCopy(code, reader, at)) {
      copy ??= functions + added.push({ parameters: [I32, I32, I32], results: [], locals: [[2, I32]], body: [
        0x02, 0x40,
        0x20, 1, 0x41, ...signed(start + size), 0x4f, 0x0d, 0, // the source is after the data
        0x03, 0x40,
        0x20, 3, 0x20, 2, 0x4f, 0x0d, 1, // all bytes checked
        ...place([0x20, 1, 0x20, 3, 0x6a], 4), 0x2d, 0, ...leb(first), 0x04, 0x40, 0x00, 0x0b,
        0x20, 3, 0x41, 1, 0x6a, 0x21, 3, 0x0c, 0, 0x0b, 0x0b,
        0x20, 0, 0x20, 1, 0x20, 2, 0xfc, 10, 0, 0,
      ] }) - 1;
      const index = stores[store++] ? thenClear("copy", [0x10, ...leb(copy)]) : copy;
      return { instead: Buffer.from([0x10, ...leb(index)]) };
    }
    return null;
  };
  const guarded = addFunctions(mapSections(wasm, (id, body) => (id === 10 ? mapInstructions(body, change, () => 2) : body)), added);
  return Buffer.concat([
    mapSections(guarded, (id, body) => (isRoom(id, body) || id === 11 || id === 12 ? null : body)),
    section(PACKED, pack(data)),
    custom("pyshake", { start, end: memory.length, shift, key, alsoKey, zero, first, changes, parts: (size >> CHANGE) + 1, change: 1 << CHANGE }),
  ]);
}

/**
 * All bytes that are not zero in one piece, after the numbers that tell their places. The
 * usual form has five bytes or more for each place, which do not compress well.
 */
function pack(memory) {
  const gaps = [], lengths = [], bytes = [];
  let last = 0;
  for (let i = 0; i < memory.length; i++) {
    if (!memory[i]) continue;
    const start = i;
    while (i < memory.length && memory[i]) i++;
    gaps.push(leb(start - last));
    lengths.push(leb(i - start));
    bytes.push(memory.subarray(start, i));
    last = i;
  }
  return Buffer.concat([leb(gaps.length), ...gaps, ...lengths, ...bytes]);
}

/** A data section for this memory, without so many zeros in a row, or more. */
export function writeData(memory, gap = 1) {
  const parts = [];
  let count = 0;
  for (let i = 0; i < memory.length; i++) {
    if (!memory[i]) continue;
    const start = i;
    for (let zeros = 0; i < memory.length && zeros < gap; i++) zeros = memory[i] ? 0 : zeros + 1;
    while (!memory[i - 1]) i--;
    parts.push(Buffer.from([0, 0x41, ...signed(start), 0x0b, ...leb(i - start)]), memory.subarray(start, i));
    count++;
  }
  return { count, body: Buffer.concat([leb(count), ...parts]) };
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [mode, input, output, last, memory, glue] = process.argv.slice(2);
  const wasm = readFileSync(input);
  writeFileSync(output, mode === "freeze" ? reserve(freeze(wasm, readFileSync(memory), readFileSync(glue, "utf8")), Number(last)) : guard(wasm, readFileSync(last)));
}
