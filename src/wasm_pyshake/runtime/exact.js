// Prepares the memory of a build that has only the data that it needs. guard.js, which
// makes such builds, tells how that works.

/** What a build says about its data, or undefined if it has all of it. */
export function dataNotes(module) {
  const [section] = WebAssembly.Module.customSections(module, "pyshake");
  return section && JSON.parse(new TextDecoder().decode(section));
}

/** Call this after the file is loaded, and before any of its code runs. */
export function prepareData(memory, { end, shadow, key, alsoKey, zero }) {
  const missing = shadow + end - memory.buffer.byteLength;
  if (missing > 0) memory.grow(Math.ceil(missing / 65536));
  const bytes = new Uint8Array(memory.buffer);
  const visit = (ranges, change) => {
    let position = 0;
    for (let i = 0; i < ranges.length; i += 2) {
      const start = position + ranges[i];
      position = start + ranges[i + 1];
      change(start, position);
    }
  };
  for (let i = 0; i < end; i++) {
    if (bytes[i]) bytes[i] ^= key;
    else bytes[shadow + i] = 1;
  }
  visit(alsoKey, (start, stop) => {
    bytes.fill(key, start, stop);
    bytes.fill(0, shadow + start, shadow + stop);
  });
  // These are written before they are read, and are zero until then.
  visit(zero, (start, stop) => bytes.fill(0, shadow + start, shadow + stop));
}
