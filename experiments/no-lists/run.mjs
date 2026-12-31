// THROWAWAY SPIKE. Renders from a snapshot (or the baseline) and hashes results.
// Usage: node run.mjs <base|snap> <dir> <wasm> <rare|-> <profile-out|-> <graphs> <formats>
import { readFileSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join } from "node:path";
const WEB = "/home/user/gh-space-shooter/web";
const { sampleGraphs } = await import(`${WEB}/test/sample.js`);
const { startPython } = await import(`${WEB}/src/python.js`);
const [mode, dir, wasm, rare, profile, count, formats] = process.argv.slice(2);
const { default: create } = await import(join(dir, "runtime.mjs"));
const js = readFileSync(join(dir, "runtime.mjs"), "utf8");
// The constructors already ran before the snapshot.
const ctors = js.match(/wasmExports\["(\w+)"\]\(\)/)?.[1] ?? process.env.CTORS;
let rareLoads = 0;
const t0 = performance.now();
let ready;
const files = {
  instantiate: async (imports) => {
    const i = new WebAssembly.Instance(new WebAssembly.Module(readFileSync(wasm)), imports);
    if (mode === "base") return i;
    if (!i.exports[ctors]) throw new Error(`no constructor export ${ctors}`);
    const calls = { ...i.exports, [ctors]: () => {} };
    // python.js starts Python itself; in a snapshot it is already running.
    const start = process.env.START;
    if (start) calls[start] = () => 0;
    return { exports: calls };
  },
  compileRare: () => { rareLoads++; return new WebAssembly.Module(readFileSync(rare)); },
};
const app = mode === "base" ? readFileSync(join(dir, "app.bin")) : new Uint8Array(0);
const { render, module, instance } = await startPython(create, app, files);
console.log("start ms", (performance.now() - t0).toFixed(1));
let seed = 0;
for (const format of formats.split(",")) {
  for (const data of sampleGraphs(Number(count), Number(process.env.FIRST ?? 1))) {
    const bytes = render({ data, strategy: ["column", "row", "random"][seed % 3], format, seed });
    console.log(format, seed, bytes.length, createHash("sha256").update(bytes).digest("hex").slice(0, 16));
    seed++;
  }
}
console.log("rare loads", rareLoads);
if (profile !== "-" && instance.exports.cov) {
  writeFileSync(profile, new Uint8Array(instance.exports.cov.buffer));
} else if (profile !== "-") {
  const size = instance.exports.__write_profile(0, 0);
  const p = module.ccall("malloc", "number", ["number"], [size]);
  instance.exports.__write_profile(p, size);
  writeFileSync(profile, module.HEAPU8.slice(p, p + size));
}
