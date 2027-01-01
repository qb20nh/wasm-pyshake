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
  const words = (data.length - position) / 4;
  let address = 0;
  gaps.forEach((gap, i) => {
    address += gap * 4;
    for (const end = address + lengths[i] * 4; address < end; position++) {
      for (let place = 0; place < 4; place++) memory[address++] = data[position + place * words];
    }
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
