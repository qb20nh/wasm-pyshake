// Prepares the memory of a build that has only the data that it needs. guard.js, which
// makes such builds, tells how that works.

/** What a build says about its data, or undefined if it has all of it. */
export function dataNotes(module) {
  const [section] = WebAssembly.Module.customSections(module, "pyshake");
  return section && JSON.parse(new TextDecoder().decode(section));
}

/** Call this after the file is loaded, and before any of its code runs. */
export function prepareData(memory, { start, end, size, shift, key, alsoKey, zero }) {
  const missing = start + shift + size - memory.buffer.byteLength;
  if (missing > 0) memory.grow(Math.ceil(missing / 65536));
  const bytes = new Uint8Array(memory.buffer);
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
