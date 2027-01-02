// Prepares the memory of a build that has only the data that it needs. guard.js, which
// makes such builds, tells how that works.

/** What a build says about its data, or undefined if it has all of it. */
export function dataNotes(module) {
  const [[section], [data]] = ["pyshake", "pyshake.data"].map((name) => WebAssembly.Module.customSections(module, name));
  return section && { ...JSON.parse(new TextDecoder().decode(section)), data: new Uint8Array(data) };
}

/** Put packed data into memory. Returns the address after the last byte. */
export function unpack(data, memory) {
  let position = 0;
  const number = () => {
    let result = 0;
    for (let shift = 0; ; shift += 7) {
      const byte = data[position++];
      result |= (byte & 127) << shift;
      if (byte < 128) return result;
    }
  };
  const gaps = Array.from({ length: number() }, number);
  const lengths = gaps.map(number);
  let address = 0;
  gaps.forEach((gap, i) => {
    address += gap;
    memory.set(data.subarray(position, (position += lengths[i])), address);
    address += lengths[i];
  });
  return address;
}

/** Call this after the file is loaded, and before any of its code runs. */
export function prepareData(memory, { start, end, shift, key, alsoKey, zero, data }) {
  const bytes = new Uint8Array(memory.buffer);
  unpack(data, bytes);
  const visit = (ranges, change) => {
    let position = 0;
    for (let i = 0; i < ranges.length; i += 2) {
      const from = position + ranges[i];
      position = from + ranges[i + 1];
      change(from, position);
    }
  };
  for (let i = start; i < end; i++) {
    if (bytes[i]) bytes[i] ^= key;
    else bytes[i + shift] = 1;
  }
  visit(alsoKey, (from, to) => {
    bytes.fill(key, from, to);
    bytes.fill(0, from + shift, to + shift);
  });
  // These are written before they are read.
  visit(zero, (from, to) => bytes.fill(0, from + shift, to + shift));
}

// Parts of this size are restored if the program can use anything in them.
const BLOCK = 128;

/**
 * A function that makes memory as it was when ``saved`` was copied from it, up to ``last``.
 * What is missing cannot be read, so it does not matter what a call has written there.
 */
export function restorer(getMemory, saved, { start, end, shift, limit, parts, change }) {
  // A part can change with the one before it, by one instruction.
  const size = (part) => Math.min(change + 8, end + 8 - start - part * change);
  const shadow = getMemory().slice(start + shift, end + shift + 8);
  const places = [];
  for (let from = start; from < end; from += BLOCK) {
    const to = Math.min(from + BLOCK, end);
    if (shadow.subarray(from - start, to - start).includes(0)) {
      if (places.at(-1)?.[1] === from) places.at(-1)[1] = to;
      else places.push([from, to]);
    }
  }
  places.push([end, saved.length]);
  const copies = places.map(([from, to]) => [saved.subarray(from, to), from]);
  return (last) => {
    const memory = getMemory();
    for (const [bytes, from] of copies) memory.set(bytes, from);
    for (let i = 0; i < parts; i++) {
      if (!memory[limit + i]) continue;
      memory[limit + i] = 0;
      const from = i * change;
      memory.set(shadow.subarray(from, from + size(i)), start + shift + from);
    }
    memory.fill(0, saved.length, last);
  };
}
