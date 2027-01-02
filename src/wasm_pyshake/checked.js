// Finds the reads of memory that do not need a check, see guard.js.
//
// Once a byte is known to be there, it stays there until the end of the call. And the stack
// is before the data, so nothing on it can be missing.
import { LOADS, mapSections, Reader } from "./blocks.js";

/** The global that points to the stack: it starts at the end of it, where the data begins. */
function stackPointer(wasm, stack) {
  let found = -1;
  mapSections(wasm, (id, body) => {
    if (id !== 6) return;
    const reader = new Reader(body);
    for (let count = reader.unsigned(), index = 0; index < count; index++) {
      const [type, changes, code] = [body[reader.position++], body[reader.position++], body[reader.position++]];
      if (code !== 0x41) return;
      const value = Number(reader.signed());
      reader.position++;
      if (type === 0x7f && changes === 1 && value === stack) found = index;
    }
  });
  return found;
}

/** Visits each instruction of a function: its code, its first operand, and where it starts. */
function* instructions(reader, end) {
  while (reader.position < end) {
    const start = reader.position;
    const code = reader.instruction();
    const operand = new Reader(reader.bytes, start + 1);
    yield { code, start, operand };
  }
}

/**
 * @param stack where the stack ends
 * @param present whether so many bytes at an address are in the file
 * @returns the places in the code section of all reads that are safe without a check
 */
export function safeReads(wasm, stack, present = () => false) {
  const pointer = stackPointer(wasm, stack);
  const safe = new Set();
  mapSections(wasm, (id, body) => {
    if (id !== 10) return;
    const reader = new Reader(body);
    for (let count = reader.unsigned(); count--; ) {
      const size = reader.unsigned();
      const end = reader.position + size;
      for (let locals = reader.unsigned(); locals--; ) reader.skip(2);
      const all = [...instructions(reader, end)].map(({ code, start, operand }) => {
        const item = { code, start };
        if (code >= 0x20 && code <= 0x24) item.index = operand.unsigned();
        else if (code === 0x41) item.index = Number(operand.signed());
        else if (code in LOADS) {
          operand.unsigned();
          item.offset = operand.unsigned();
        }
        return item;
      });
      visit(all, pointer, present, safe);
      reader.position = end;
    }
  });
  return safe;
}

const writes = ({ code }) => code === 0x21 || code === 0x22; // local.set, local.tee

function visit(all, pointer, present, safe) {
  // Locals that only ever have an address in this function's own part of the stack.
  const times = new Map();
  for (const item of all) if (writes(item)) times.set(item.index, (times.get(item.index) ?? 0) + 1);
  const frames = new Map();
  all.forEach((item, i) => {
    if (!writes(item) || times.get(item.index) !== 1) return;
    const [get, number, minus] = i < 3 ? [] : all.slice(i - 3, i);
    if (get?.code === 0x23 && get.index === pointer && number.code === 0x41 && number.index > 0 && minus.code === 0x6b) frames.set(item.index, number.index);
  });
  // What is known in each block that is open: how many bytes at a local and an offset.
  let known = new Map();
  const open = [];
  const forget = (index) => {
    for (const key of known.keys()) if (Math.floor(key / 2 ** 32) === index) known.delete(key);
    for (const block of open) block.changed.add(index);
  };
  const changedIn = (from) => {
    const changed = new Set();
    for (let depth = 0, i = from; i < all.length; i++) {
      const { code } = all[i];
      if (code === 0x02 || code === 0x03 || code === 0x04 || code === 0x06 || code === 0x1f) depth++;
      else if ((code === 0x0b || code === 0x18) && --depth === 0) break;
      if (writes(all[i])) changed.add(all[i].index);
    }
    return changed;
  };
  all.forEach((item, i) => {
    const { code, index } = item;
    switch (code) {
      case 0x03: // A loop comes back here after it has changed some.
        for (const local of changedIn(i)) forget(local);
      // fallthrough
      case 0x02: case 0x04: case 0x06: case 0x1f: // block, if, try, try_table
        open.push({ before: new Map(known), changed: new Set() });
        break;
      case 0x05: // else: the other branch did not run
        known = new Map(open.at(-1).before);
        break;
      case 0x07: case 0x19: case 0x0b: case 0x18: { // catch, catch_all, end, delegate
        const block = open.at(-1);
        if (!block) break; // the end of the function
        // All ways to get here went through the start of the block.
        known = new Map([...block.before].filter(([key]) => !block.changed.has(Math.floor(key / 2 ** 32))));
        if (code === 0x0b || code === 0x18) open.pop();
        break;
      }
      case 0x21: case 0x22:
        forget(index);
        break;
      default: {
        if (!(code in LOADS)) break;
        const from = all[i - 1];
        if (from?.code === 0x41 && present(from.index + item.offset, LOADS[code])) safe.add(item.start);
        if (!from || (from.code !== 0x20 && from.code !== 0x22)) break;
        const size = LOADS[code];
        if (item.offset + size <= (frames.get(from.index) ?? 0)) {
          safe.add(item.start);
          break;
        }
        const key = from.index * 2 ** 32 + item.offset;
        if ((known.get(key) ?? 0) >= size) safe.add(item.start);
        else known.set(key, size);
      }
    }
  });
}
