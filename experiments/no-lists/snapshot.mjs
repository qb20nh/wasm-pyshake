// THROWAWAY SPIKE. Starts Python, then bakes the memory into the wasm file.
// Usage: node snapshot.mjs <base-dir> <whole.wasm> <out.wasm>
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const WEB = "/home/user/gh-space-shooter/web";
const { startPython } = await import(`${WEB}/src/python.js`);
const [base, whole, out] = process.argv.slice(2);
const bytes = readFileSync(whole);
const { default: create } = await import(join(base, "runtime.mjs"));
const app = readFileSync(join(base, "app.bin"));

let initialMemory;
const { module, instance } = await startPython(create, app, {
  instantiate: async (imports) => {
    const i = new WebAssembly.Instance(new WebAssembly.Module(bytes), imports);
    const m = Object.values(i.exports).find((e) => e instanceof WebAssembly.Memory);
    initialMemory = Buffer.from(m.buffer.slice(0));
    return i;
  },
});
const memory = Object.values(instance.exports).find((e) => e instanceof WebAssembly.Memory);
const malloc = (n) => module.ccall("malloc", "number", ["number"], [n]) >>> 0;
const free = module._free ?? null;
const mem = () => Buffer.from(memory.buffer);
const nonzero = (b) => b.reduce((n, x) => n + (x !== 0), 0);
console.log("memory after start", memory.buffer.byteLength, "nonzero", nonzero(mem()));

// The bundle's bytes are only read when a module is imported.
const at = mem().indexOf(app);
console.log("app.bin at", at, "of", app.length);
if (process.env.DROP_APP && at >= 0) {
  const keep = (process.env.KEEP ?? "").split(",");
  for (let p = 4; p < app.length; ) {
    const e = app.indexOf(0, p), name = app.toString("utf8", p, e), n = Math.abs(app.readInt32LE(e + 1));
    if (!keep.includes(name)) mem().fill(0, at + e + 5, at + e + 5 + n);
    p = e + 5 + n;
  }
}

// Freed memory still has old contents. Claim every free chunk and clear it. The
// chunks stay claimed, as this build does not export free: that only wastes room.
if (process.env.CLEAR_FREE) {
  const pagesBefore = memory.buffer.byteLength;
  const top = malloc(1 << 20); // Too large for any hole, so this is the end of the heap.
  let claimed = 0;
  const sizes = [];
  for (let s = 512 * 1024; s > 1024; s = Math.floor(s * 0.9) & ~7) sizes.push(s);
  for (let s = 1024; s >= 8; s -= 8) sizes.push(s);
  let end = top + (1 << 20);
  for (const s of sizes) {
    for (;;) {
      const p = malloc(s);
      mem().fill(0, p, p + s);
      if (p >= top) { end = Math.max(end, p + s); break; }
      claimed += s;
    }
  }
  mem().fill(0, top, top + (1 << 20));
  console.log("cleared free bytes", claimed, "top", top, "grew", memory.buffer.byteLength - pagesBefore);
}

// --- rewrite the wasm file ---
const leb = (n) => { const r = []; n >>>= 0; do { let b = n & 127; n >>>= 7; if (n) b |= 128; r.push(b); } while (n); return Buffer.from(r); };
const sleb = (n) => { const r = []; for (;;) { const b = n & 127; n >>= 7; if ((n === 0 && !(b & 64)) || (n === -1 && b & 64)) { r.push(b); return Buffer.from(r); } r.push(b | 128); } };
const readLeb = (b, p) => { let r = 0, s = 0, x; do { x = b[p++]; r += (x & 127) * 2 ** s; s += 7; } while (x & 128); return [r, p]; };

const snapshot = Buffer.from(mem());
const segments = [];
for (let i = 0; i < snapshot.length; ) {
  if (!snapshot[i]) { i++; continue; }
  let end = i + 1, zeros = 0;
  for (let j = end; j < snapshot.length && zeros < 16; j++) { if (snapshot[j]) { zeros = 0; end = j + 1; } else zeros++; }
  segments.push([i, end]);
  i = end;
}
console.log("segments", segments.length, "bytes", segments.reduce((n, [a, b]) => n + b - a, 0));
// Browsers allow at most 100,000 segments: merge over the smallest gaps.
const gaps = segments.slice(1).map(([a], i) => a - segments[i][1]).sort((x, y) => y - x);
const limit = gaps[Math.min(gaps.length, 50000) - 1] ?? 0;
const merged = [segments[0]];
for (const s of segments.slice(1)) { const l = merged.at(-1); if (s[0] - l[1] < limit) l[1] = s[1]; else merged.push(s); }

const parts = [bytes.subarray(0, 8)];
let found = [];
for (let p = 8; p < bytes.length; ) {
  const start = p, id = bytes[p++];
  let size; [size, p] = readLeb(bytes, p);
  let body = bytes.subarray(p, p + size);
  p += size;
  if (id === 5) { // memory: one, with flags, minimum and maximum
    let [, q] = readLeb(body, 0); const flags = body[q++]; let min, max; [min, q] = readLeb(body, q); if (flags & 1) [max, q] = readLeb(body, q);
    console.log("memory pages", min, max, "->", snapshot.length / 65536);
    body = Buffer.concat([leb(1), Buffer.from([flags]), leb(snapshot.length / 65536), flags & 1 ? leb(max) : Buffer.alloc(0)]);
  } else if (id === 12) body = leb(merged.length);
  else if (id === 11) body = Buffer.concat([leb(merged.length), ...merged.flatMap(([a, b]) => [Buffer.from([0, 0x41]), sleb(a), Buffer.from([0x0b]), leb(b - a), snapshot.subarray(a, b)])]);
  else { found.push(id); parts.push(bytes.subarray(start, p)); continue; }
  parts.push(Buffer.from([id]), leb(body.length), body);
}
writeFileSync(out, Buffer.concat(parts));
console.log("written", out, "initial nonzero", nonzero(initialMemory), "snapshot nonzero", nonzero(snapshot));
console.log("free exported:", !!free);
