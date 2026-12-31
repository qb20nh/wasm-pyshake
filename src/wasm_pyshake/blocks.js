// Works on the blocks of code in a WebAssembly file.
//
//   node blocks.js instrument <in> <out>          makes a file that marks blocks that run
//   node blocks.js strip <in> <marks> <out>       leaves out the blocks without a mark
//   node blocks.js owners <in> <out>              writes the function of each block, as JSON
//   node blocks.js constants <in> <out>           writes the numbers in the code, as JSON
//
// A place gets a number wherever running code can come from elsewhere: at the
// start of a function, a loop, and each arm of an ``if`` or ``try``, after the end
// of a block, and after a branch that may not be taken. If a place never ran,
// nothing from there to the end of the enclosing block did.
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const CODE = 10;
const MEMORY = 5;
const EXPORT = 7;
const PAGE = 65536;

const leb = (value) => {
  const bytes = [];
  do {
    const low = value % 128;
    value = Math.floor(value / 128);
    bytes.push(value ? low | 128 : low);
  } while (value);
  return Buffer.from(bytes);
};

class Reader {
  constructor(bytes) {
    this.bytes = bytes;
    this.position = 0;
    this.numbers = null; // a Set, when someone wants the constants
  }

  unsigned() {
    let result = 0;
    let scale = 1;
    let byte;
    do {
      byte = this.bytes[this.position++];
      result += (byte & 127) * scale;
      scale *= 128;
    } while (byte & 128);
    return result;
  }

  signed() {
    let result = 0n;
    let shift = 0n;
    let byte;
    do {
      byte = this.bytes[this.position++];
      result |= BigInt(byte & 127) << shift;
      shift += 7n;
    } while (byte & 128);
    return byte & 64 ? result - (1n << shift) : result;
  }

  skip(count = 1) {
    while (count--) while (this.bytes[this.position++] & 128);
  }

  /** Move past one instruction, and return its first byte. */
  instruction() {
    const start = this.position;
    const code = this.bytes[this.position++];
    switch (code) {
      case 0x02: case 0x03: case 0x04: case 0x06: // block, loop, if, try
      case 0x07: case 0x08: case 0x09: case 0x18: // catch, throw, rethrow, delegate
      case 0x0c: case 0x0d: case 0x10: case 0x12: case 0xd2: case 0xd0:
      case 0x20: case 0x21: case 0x22: case 0x23: case 0x24: case 0x25: case 0x26: case 0x3f: case 0x40:
        this.skip();
        break;
      case 0x11: case 0x13:
        this.skip(2);
        break;
      case 0x0e: // br_table
        this.skip(this.unsigned() + 1);
        break;
      case 0x1c:
        this.skip(this.unsigned());
        break;
      case 0x1f: // try_table
        this.skip();
        for (let count = this.unsigned(); count--; ) this.skip(this.bytes[this.position++] < 2 ? 2 : 1);
        break;
      case 0x41: case 0x42:
        if (this.numbers) {
          const value = this.signed();
          this.numbers.add(Number(value & 0xffffffffn));
          // Two addresses can be stored at once.
          if (code === 0x42) this.numbers.add(Number((value >> 32n) & 0xffffffffn));
        } else this.skip();
        break;
      case 0xd1: // ref.is_null
        break;
      case 0x43:
        this.position += 4;
        break;
      case 0x44:
        this.position += 8;
        break;
      case 0xfc: {
        const kind = this.unsigned();
        if ([8, 10, 12, 14].includes(kind)) this.skip(2);
        else if (kind > 7) this.skip();
        break;
      }
      default:
        if (code >= 0x28 && code <= 0x3e) {
          const flags = this.unsigned();
          if (flags & 64) this.skip();
          const offset = this.unsigned();
          this.numbers?.add(offset);
        } else if (code > 0xc4 || (code > 0x1f && code < 0x28)) {
          throw new Error(`Instruction 0x${code.toString(16)} at ${start} is not supported`);
        }
    }
    return code;
  }
}

/** Calls ``edit(id, body)`` for each section, and puts the results together. */
function mapSections(wasm, edit) {
  const reader = new Reader(wasm);
  const parts = [wasm.subarray(0, 8)];
  reader.position = 8;
  while (reader.position < wasm.length) {
    const id = wasm[reader.position++];
    const size = reader.unsigned();
    const start = reader.position;
    reader.position += size;
    const body = edit(id, wasm.subarray(start, start + size));
    if (body) parts.push(Buffer.of(id), leb(body.length), body);
  }
  return Buffer.concat(parts);
}

/**
 * Visits every place in every function. ``visit(place, function)`` returns bytes
 * to put there, null, or DEAD if nothing after it in the block can run.
 */
const DEAD = Symbol();
function mapPlaces(code, visit, numbers = null) {
  const reader = new Reader(code);
  reader.numbers = numbers;
  const count = reader.unsigned();
  const functions = [leb(count)];
  let place = 0;
  for (let index = 0; index < count; index++) {
    const size = reader.unsigned();
    const end = reader.position + size;
    const kept = [];
    let from = reader.position;
    for (let locals = reader.unsigned(); locals--; ) reader.skip(2);
    let depth = 0;
    let dead = -1; // the depth of the block whose rest is left out
    const flush = () => {
      if (dead < 0) kept.push(code.subarray(from, reader.position));
      from = reader.position;
    };
    const arrive = () => {
      const action = visit(place++, index);
      if (dead >= 0 || !action) return;
      flush();
      if (action === DEAD) {
        kept.push(Buffer.of(0)); // unreachable
        dead = depth;
      } else kept.push(action);
    };
    arrive();
    while (reader.position < end) {
      const at = reader.position;
      const instruction = reader.instruction();
      const ends = instruction === 0x0b || instruction === 0x18;
      if (ends || [0x05, 0x07, 0x19].includes(instruction)) {
        // The end of a block or an arm: what follows can run again.
        if (dead === depth) {
          from = at;
          dead = -1;
        }
        if (ends) depth--;
        if (depth < 0) break;
        arrive();
      } else if ([0x02, 0x03, 0x04, 0x06, 0x1f].includes(instruction)) {
        depth++;
        if (instruction === 0x03 || instruction === 0x04) arrive();
      } else if (instruction === 0x0d) arrive();
    }
    flush();
    if (reader.position !== end) throw new Error(`Function ${index} does not end where it should`);
    const body = Buffer.concat(kept);
    functions.push(leb(body.length), body);
  }
  return { code: Buffer.concat(functions), places: place };
}

export function owners(wasm) {
  const result = [];
  mapSections(wasm, (id, body) => {
    if (id === CODE) mapPlaces(body, (_, index) => void result.push(index));
  });
  return result;
}

/** Marks go to a second memory, named ``cov``, so the program does not notice. */
export function instrument(wasm) {
  const pages = Math.ceil(owners(wasm).length / PAGE) || 1;
  const count = (body) => {
    const reader = new Reader(body);
    return [reader.unsigned(), body.subarray(reader.position)];
  };
  return mapSections(wasm, (id, body) => {
    if (id === MEMORY) {
      const [memories, rest] = count(body);
      if (memories !== 1) throw new Error("Expected one memory");
      return Buffer.concat([leb(2), rest, Buffer.of(0), leb(pages)]);
    }
    if (id === EXPORT) {
      const [exports, rest] = count(body);
      return Buffer.concat([leb(exports + 1), rest, Buffer.of(3), Buffer.from("cov"), Buffer.of(2, 1)]);
    }
    if (id !== CODE) return body;
    // i32.const 0, i32.const 1, i32.store8 in memory 1 at the place
    const mark = (place) => Buffer.concat([Buffer.of(0x41, 0, 0x41, 1, 0x3a, 0x40, 1), leb(place)]);
    return mapPlaces(body, mark).code;
  });
}

export function strip(wasm, marks) {
  return mapSections(wasm, (id, body) =>
    id === CODE ? mapPlaces(body, (place) => (marks[place] ? null : DEAD)).code : body,
  );
}

export function constants(wasm) {
  const numbers = new Set();
  mapSections(wasm, (id, body) => {
    if (id === CODE) mapPlaces(body, () => null, numbers);
  });
  return [...numbers].sort((a, b) => a - b);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [mode, input, ...rest] = process.argv.slice(2);
  const wasm = readFileSync(input);
  if (mode === "instrument") writeFileSync(rest[0], instrument(wasm));
  else if (mode === "strip") writeFileSync(rest[1], strip(wasm, readFileSync(rest[0])));
  else if (mode === "owners") writeFileSync(rest[0], JSON.stringify(owners(wasm)));
  else if (mode === "constants") writeFileSync(rest[0], JSON.stringify(constants(wasm)));
  else throw new Error(`Unknown mode ${mode}`);
}
