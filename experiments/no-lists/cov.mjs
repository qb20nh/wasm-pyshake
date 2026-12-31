// Block coverage for a wasm file, and removal of the blocks that never ran.
// node cov.mjs instrument in.wasm out.wasm | node cov.mjs strip in.wasm out.wasm hits...
import { readFileSync, writeFileSync } from "node:fs";
const [mode, input, output, ...hitFiles] = process.argv.slice(2);
const b = readFileSync(input);
let p = 8;
const u = () => { let r = 0, s = 1, x; do { x = b[p++]; r += (x & 127) * s; s *= 128; } while (x & 128); return r; };
const skip = () => { while (b[p++] & 128); };
const leb = (n) => { const r = []; do { let x = n % 128; n = Math.floor(n / 128); if (n) x |= 128; r.push(x); } while (n); return Buffer.from(r); };
const hits = mode === "strip" ? hitFiles.map((f) => readFileSync(f)) : null;
const hit = (i) => hits.some((h) => h[i]);
const owner = []; let current = 0; let points = 0, dead = 0, deadFunctions = 0;
const mark = (i) => Buffer.concat([Buffer.from([0x41, 0, 0x41, 1, 0x3a, 0x40, 1]), leb(i)]);
const heap = () => { skip(); };
const memarg = () => { const f = u(); if (f & 64) skip(); skip(); };
const blockType = () => { skip(); };

// Reads one instruction at p and moves past it. Returns its opcode.
function step() {
  const op = b[p++];
  switch (op) {
    case 0x02: case 0x03: case 0x04: case 0x06: blockType(); break;
    case 0x07: case 0x08: case 0x09: case 0x18: case 0x0c: case 0x0d: case 0x10: case 0x12: case 0xd2:
    case 0x20: case 0x21: case 0x22: case 0x23: case 0x24: case 0x25: case 0x26: case 0x3f: case 0x40: case 0x41: case 0x42: skip(); break;
    case 0x11: case 0x13: skip(); skip(); break;
    case 0x0e: { for (let n = u() + 1; n--; ) skip(); break; }
    case 0x1c: { for (let n = u(); n--; ) skip(); break; }
    case 0x1f: { blockType(); for (let n = u(); n--; ) { const k = b[p++]; if (k < 2) skip(); skip(); } break; }
    case 0x43: p += 4; break;
    case 0x44: p += 8; break;
    case 0xd0: heap(); break;
    case 0xfc: { const s = u(); if (s === 8 || s === 10 || s === 12 || s === 14) { skip(); skip(); } else if (s > 7) skip(); break; }
    case 0xfd: case 0xfe: case 0xfb: throw new Error("prefix " + op.toString(16));
    default: if (op >= 0x28 && op <= 0x3e) memarg();
  }
  return op;
}
function body(end) {
  const out = []; let from = p;
  for (let n = u(); n--; ) { skip(); skip(); }
  // The locals stay as they are.
  let depth = 0, skipping = -1; // skipping: the depth whose rest is dead
  const flush = (to) => { if (skipping < 0 && to > from) out.push(b.subarray(from, to)); from = to; };
  const point = () => {
    const i = points++; owner.push(current);
    if (mode === "owners") return;
    if (mode === "instrument") { flush(p); out.push(mark(i)); return; }
    if (skipping >= 0) { dead++; return; }
    if (!hit(i)) { flush(p); out.push(Buffer.from([0])); skipping = depth; dead++; }
  };
  point();
  if (skipping === 0) deadFunctions++;
  while (p < end) {
    const at = p, op = step();
    if (op === 0x0b || op === 0x05 || op === 0x07 || op === 0x19 || op === 0x18) {
      if (op === 0x0b || op === 0x18) {
        if (skipping === depth) { from = at; skipping = -1; }
        depth--;
        if (depth < 0) break; // the end of the function
        point();
      } else { // else, catch, catch_all: another arm at the same depth
        if (skipping === depth) { from = at; skipping = -1; }
        point();
      }
    } else if (op === 0x02 || op === 0x03 || op === 0x04 || op === 0x06 || op === 0x1f) {
      depth++;
      if (op === 0x04 || op === 0x03) point();
    } else if (op === 0x0d) point();
  }
  flush(p);
  const all = Buffer.concat(out);
  return Buffer.concat([leb(all.length), all]);
}
const parts = [b.subarray(0, 8)];
while (p < b.length) {
  const id = b[p++], size = u(), start = p, end = p + size;
  let data = b.subarray(start, end);
  if (id === 10) {
    const n = u(), out = [leb(n)];
    for (let i = 0; i < n; i++) { current = i; const s = u(), e = p + s; out.push(body(e)); if (p !== e) throw new Error(`function ${i}: ${p} ${e}`); }
    data = Buffer.concat(out);
  } else if (mode === "instrument" && id === 5) {
    data = Buffer.concat([Buffer.from([2]), b.subarray(start + 1, end), Buffer.from([0, 32])]); // 2 MB
  } else if (mode === "instrument" && id === 7) {
    const n = u(); data = Buffer.concat([leb(n + 1), b.subarray(p, end), Buffer.from([3]), Buffer.from("cov"), Buffer.from([2, 1])]);
  }
  parts.push(Buffer.from([id]), leb(data.length), data);
  p = end;
}
if (mode === "owners") { writeFileSync(output, owner.join("\n")); process.exit(); }
writeFileSync(output, Buffer.concat(parts));
console.log({ mode, points, dead, deadFunctions });
