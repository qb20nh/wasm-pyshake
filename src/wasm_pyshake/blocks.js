// Works on the blocks of code in a WebAssembly file.
//
//   node blocks.js instrument <in> <out>          makes a file that marks blocks that run
//   node blocks.js strip <in> <marks> <out>       leaves out the blocks without a mark
//   node blocks.js owners <in> <out>              writes the function of each block, as JSON
//   node blocks.js constants <in> <out>           writes the numbers in the code, as JSON
//
// A place gets a number wherever running code can come from elsewhere: at the
// start of a function, a loop, and each arm of an ``if`` or ``try``, after the end
// of a block, after a branch that may not be taken, and after a call, which may not
// return. If a place never ran,
// nothing from there to the end of the enclosing block did.
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const CODE = 10;
const MEMORY = 5;
const EXPORT = 7;
const FUNCTIONS = 3;
const START = 8;
const ELEMENTS = 9;
const PAGE = 65536;

export const leb = (value) => {
  const bytes = [];
  do {
    const low = value % 128;
    value = Math.floor(value / 128);
    bytes.push(value ? low | 128 : low);
  } while (value);
  return Buffer.from(bytes);
};

/** A signed 32-bit number, as in the operand of ``i32.const``. */
export const signed = (value) => {
  const bytes = [];
  for (value |= 0; ; ) {
    const low = value & 127;
    value >>= 7;
    if ((value === 0 && !(low & 64)) || (value === -1 && low & 64)) return [...bytes, low];
    bytes.push(low | 128);
  }
};

/** How many bytes each instruction reads. */
export const LOADS = {
  0x28: 4, 0x29: 8, 0x2a: 4, 0x2b: 8, 0x2c: 1, 0x2d: 1, 0x2e: 2, 0x2f: 2,
  0x30: 1, 0x31: 1, 0x32: 2, 0x33: 2, 0x34: 4, 0x35: 4,
};

export class Reader {
  constructor(bytes, position = 0) {
    this.bytes = bytes;
    this.position = position;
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
      case 0x19: case 0xd1: // catch_all, ref.is_null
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
        } else if (code > 0xc4 || (code > 0x11 && code < 0x1a) || (code > 0x1c && code < 0x28)) {
          throw new Error(`Instruction 0x${code.toString(16)} at ${start} is not supported`);
        }
    }
    return code;
  }
}

/** Calls ``edit(id, body)`` for each section, and puts the results together. */
export function mapSections(wasm, edit) {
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
 * Visits every place in every function. ``visit(place, function, empty)`` returns
 * bytes to put there, null, or DEAD if nothing after it in the block can run. A place
 * is empty if its block ends there, or only stops the program.
 */
const DEAD = Symbol();
const CLOSING = new Set([0x05, 0x07, 0x0b, 0x18, 0x19]); // else, catch, end, delegate, catch_all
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
      const next = code[reader.position];
      const empty = CLOSING.has(next) || (next === 0 && CLOSING.has(code[reader.position + 1]));
      const action = visit(place++, index, empty);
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
      } else if ([0x0d, 0x10, 0x11].includes(instruction)) arrive();
    }
    flush();
    if (reader.position !== end) throw new Error(`Function ${index} does not end where it should`);
    const body = Buffer.concat(kept);
    functions.push(leb(body.length), body);
  }
  return { code: Buffer.concat(functions), places: place };
}

/** The number that a new function gets. */
export function countFunctions(wasm) {
  let functions = 0;
  mapSections(wasm, (id, body) => {
    const reader = new Reader(body);
    if (id === 3) functions += reader.unsigned();
    if (id !== 2) return;
    for (let count = reader.unsigned(); count--; ) {
      for (let names = 2; names--; ) {
        const size = reader.unsigned();
        reader.position += size;
      }
      const kind = body[reader.position++];
      if (kind === 0) functions++, reader.skip();
      else if (kind === 3) reader.position += 2;
      else if (kind === 4) reader.position++, reader.skip();
      else throw new Error("Expected no imported memory or table");
    }
  });
  return functions;
}

/** For each function of the code section, how many parameters and locals it has, and its size. */
export function measureFunctions(wasm) {
  const types = [], result = [];
  mapSections(wasm, (id, body) => {
    const reader = new Reader(body);
    if (id === 1) {
      for (let count = reader.unsigned(); count--; ) {
        reader.position++;
        const parameters = reader.unsigned();
        reader.position += parameters;
        const results = reader.unsigned();
        reader.position += results;
        types.push(parameters);
      }
    } else if (id === FUNCTIONS) {
      for (let count = reader.unsigned(); count--; ) result.push({ locals: types[reader.unsigned()] });
    } else if (id === CODE) {
      reader.unsigned();
      for (const item of result) {
        item.size = reader.unsigned();
        const end = reader.position + item.size;
        for (let groups = reader.unsigned(); groups--; reader.position++) item.locals += reader.unsigned();
        reader.position = end;
      }
    }
  });
  return result;
}

export function countBodies(wasm) {
  let count = 0;
  mapSections(wasm, (id, body) => void (id === CODE && (count = new Reader(body).unsigned())));
  return count;
}

/** The number of the function with this name. */
export function findFunction(wasm, wanted) {
  let found;
  mapSections(wasm, (id, body) => {
    if (id !== 0 || body.subarray(1, 1 + body[0]).toString() !== "name") return;
    const reader = new Reader(body, 1 + body[0]);
    while (reader.position < body.length) {
      const kind = body[reader.position++];
      const end = reader.unsigned() + reader.position;
      if (kind === 1) {
        for (let count = reader.unsigned(); count--; ) {
          const [number, size] = [reader.unsigned(), reader.unsigned()];
          if (body.subarray(reader.position, (reader.position += size)).toString() === wanted) found = number;
        }
      }
      reader.position = end;
    }
  });
  if (found === undefined) throw new Error(`There is no function named ${wanted}`);
  return found;
}

/** Gives one function of the code section another body. */
export function replaceBody(code, wanted, body) {
  const reader = new Reader(code);
  for (let count = reader.unsigned(), index = 0; index < count; index++) {
    const start = reader.position;
    const size = reader.unsigned();
    reader.position += size;
    if (index === wanted) return Buffer.concat([code.subarray(0, start), leb(body.length), body, code.subarray(reader.position)]);
  }
  throw new Error(`There is no function ${wanted}`);
}

/** Adds entries to a section that starts with their count. */
export function append(body, entries) {
  const reader = new Reader(body);
  const count = reader.unsigned();
  return Buffer.concat([leb(count + entries.length), body.subarray(reader.position), ...entries.map((e) => Buffer.from(e))]);
}

/** Adds functions after all others: ``{parameters, results, locals, body}``. */
export function addFunctions(wasm, added) {
  let types;
  return mapSections(wasm, (id, body) => {
    if (id === 1) {
      types = new Reader(body).unsigned();
      return append(body, added.map((f) => [0x60, f.parameters.length, ...f.parameters, f.results.length, ...f.results]));
    }
    if (id === 3) return append(body, added.map((_, i) => leb(types + i)));
    if (id !== CODE) return body;
    return append(body, added.map((f) => {
      const locals = [f.locals.length, ...f.locals.flat()];
      return [...leb(locals.length + f.body.length + 1), ...locals, ...f.body, 0x0b];
    }));
  });
}

/**
 * Changes instructions one by one. ``change(code, reader, start)`` returns null, or
 * bytes to put ``before`` an instruction or to use ``instead`` of it. ``more`` tells how
 * many i32 locals to add to a function, given its place in the section.
 */
export function mapInstructions(code, change, more = () => 0) {
  const reader = new Reader(code);
  const count = reader.unsigned();
  const functions = [leb(count)];
  for (let index = 0; index < count; index++) {
    const size = reader.unsigned();
    const end = reader.position + size;
    const kept = [];
    let from = reader.position;
    const groups = reader.unsigned();
    const own = more(index);
    if (own) {
      const first = reader.position;
      for (let locals = groups; locals--; ) reader.skip(2);
      kept.push(leb(groups + 1), code.subarray(first, reader.position), leb(own), Buffer.of(0x7f));
      from = reader.position;
    } else for (let locals = groups; locals--; ) reader.skip(2);
    while (reader.position < end) {
      const start = reader.position;
      const action = change(reader.instruction(), reader, start, index);
      if (!action) continue;
      kept.push(code.subarray(from, start), action.before ?? action.instead);
      from = action.before ? start : reader.position;
    }
    kept.push(code.subarray(from, end));
    const body = Buffer.concat(kept);
    functions.push(leb(body.length), body);
  }
  return Buffer.concat(functions);
}

export function owners(wasm) {
  const result = [];
  mapSections(wasm, (id, body) => {
    if (id === CODE) mapPlaces(body, (_, index) => void result.push(index));
  });
  return result;
}

/** For each place, whether there is code. */
export function filled(wasm) {
  const result = [];
  mapSections(wasm, (id, body) => {
    if (id === CODE) mapPlaces(body, (_place, _index, empty) => void result.push(empty ? 0 : 1));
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
    id === CODE ? mapPlaces(body, (place, _, empty) => (marks[place] || empty ? null : DEAD)).code : body,
  );
}

export function constants(wasm) {
  const numbers = new Set();
  mapSections(wasm, (id, body) => {
    if (id === CODE) mapPlaces(body, () => null, numbers);
  });
  return [...numbers].sort((a, b) => a - b);
}

/**
 * The numbers of all functions that do nothing but stop the program, and those of them
 * that can go. JavaScript asks for the exported ones by name, so they have to be there.
 */
function onlyStop(wasm) {
  const found = new Set();
  let index = countFunctions(wasm);
  mapSections(wasm, (id, body) => {
    if (id === CODE) {
      const reader = new Reader(body);
      const count = reader.unsigned();
      index -= count;
      for (let i = 0; i < count; i++) {
        const size = reader.unsigned();
        const end = reader.position + size;
        for (let locals = reader.unsigned(); locals--; ) reader.skip(2);
        if (body[reader.position] === 0x00) found.add(index + i);
        reader.position = end;
      }
    }
  });
  const gone = new Set(found);
  eachExport(wasm, (kind, number) => void (kind === 0 && gone.delete(number)));
  return { stopping: found, gone };
}

function eachExport(wasm, visit) {
  mapSections(wasm, (id, body) => {
    if (id !== EXPORT) return;
    const reader = new Reader(body);
    for (let count = reader.unsigned(); count--; ) {
      const size = reader.unsigned();
      reader.position += size;
      const kind = body[reader.position++];
      visit(kind, reader.unsigned());
    }
  });
}

/** The function in each slot of the table that has one. */
function readTable(body) {
  const reader = new Reader(body);
  const slots = [];
  for (let count = reader.unsigned(); count--; ) {
    if (reader.unsigned() !== 0 || body[reader.position++] !== 0x41) throw new Error("Expected functions at a fixed place in the table");
    let slot = Number(reader.signed());
    reader.position++;
    for (let size = reader.unsigned(); size--; ) slots.push([slot++, reader.unsigned()]);
  }
  return slots;
}

/** How many functions only stop the program, and how many slots ``of`` the table have one. */
export function stops(wasm) {
  const { stopping, gone } = onlyStop(wasm);
  let slots = 0, table = 0;
  mapSections(wasm, (id, body) => {
    if (id !== ELEMENTS) return;
    const all = readTable(body);
    table = all.length;
    slots = all.filter(([, index]) => stopping.has(index)).length;
  });
  return { functions: gone.size, slots, of: table };
}

/** Leaves out functions that only stop the program. An empty slot of the table stops it too. */
export function prune(wasm) {
  const { stopping, gone } = onlyStop(wasm);
  const total = countFunctions(wasm);
  const numbers = [];
  for (let i = 0, next = 0; i < total; i++) numbers.push(gone.has(i) ? null : next++);
  const without = (body, first, item) => {
    const reader = new Reader(body);
    const kept = [];
    const count = reader.unsigned();
    for (let i = 0; i < count; i++) {
      const start = reader.position;
      item(reader);
      if (!gone.has(first + i)) kept.push(body.subarray(start, reader.position));
    }
    return Buffer.concat([leb(kept.length), ...kept]);
  };
  const call = (code, reader, start) => {
    if (![0x10, 0x12, 0xd2].includes(code)) return null; // call, return_call, ref.func
    const operand = new Reader(reader.bytes);
    operand.position = start + 1;
    const number = numbers[operand.unsigned()];
    return { instead: number === null ? Buffer.of(0x00) : Buffer.from([code, ...leb(number)]) };
  };
  return mapSections(wasm, (id, body) => {
    if (id === 0) return body.subarray(1, 1 + body[0]).toString() === "name" ? null : body;
    if (id === FUNCTIONS) return without(body, total - new Reader(body).unsigned(), (reader) => reader.unsigned());
    if (id === CODE) {
      const rest = without(body, total - new Reader(body).unsigned(), (reader) => {
        const size = reader.unsigned();
        reader.position += size;
      });
      return mapInstructions(rest, call);
    }
    if (id === START) return leb(numbers[new Reader(body).unsigned()]);
    if (id === EXPORT) {
      const reader = new Reader(body);
      const parts = [leb(reader.unsigned())];
      while (reader.position < body.length) {
        const start = reader.position;
        const size = reader.unsigned();
        reader.position += size;
        const kind = body[reader.position++];
        parts.push(body.subarray(start, reader.position));
        const number = reader.unsigned();
        parts.push(leb(kind === 0 ? numbers[number] : number));
      }
      return Buffer.concat(parts);
    }
    if (id === ELEMENTS) {
      const runs = [];
      for (const [slot, index] of readTable(body)) {
        if (stopping.has(index)) continue;
        const last = runs.at(-1);
        if (last && last.start + last.functions.length === slot) last.functions.push(numbers[index]);
        else runs.push({ start: slot, functions: [numbers[index]] });
      }
      return Buffer.concat([
        leb(runs.length),
        ...runs.map(({ start, functions }) =>
          Buffer.from([0, 0x41, ...signed(start), 0x0b, ...leb(functions.length), ...functions.flatMap((number) => [...leb(number)])]),
        ),
      ]);
    }
    return body;
  });
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [mode, input, ...rest] = process.argv.slice(2);
  const wasm = readFileSync(input);
  if (mode === "instrument") writeFileSync(rest[0], instrument(wasm));
  else if (mode === "strip") writeFileSync(rest[1], strip(wasm, readFileSync(rest[0])));
  else if (mode === "prune") writeFileSync(rest[0], prune(wasm));
  else if (mode === "stops") writeFileSync(rest[0], JSON.stringify(stops(wasm)));
  else if (mode === "owners") writeFileSync(rest[0], JSON.stringify(owners(wasm)));
  else if (mode === "filled") writeFileSync(rest[0], JSON.stringify(filled(wasm)));
  else if (mode === "constants") writeFileSync(rest[0], JSON.stringify(constants(wasm)));
  else throw new Error(`Unknown mode ${mode}`);
}
