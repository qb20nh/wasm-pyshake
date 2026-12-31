// cover.mjs <format> <graphs> <first> <out-prefix>: coverage of each new graph, in a fresh start each; prints new blocks over time
import { readFileSync, writeFileSync } from "node:fs";
import { resetter } from "./reset.mjs";
const S="/tmp/claude-0/s/364357765254/scratchpad", W=S+"/exp/web", D=S+"/exp/br";
const { sampleGraphs } = await import(W+"/test/sample.js"); const { startPython } = await import(W+"/src/python.js");
const { default: create } = await import(D+"/runtime.mjs"); const app = readFileSync(D+"/app.bin"); const m = new WebAssembly.Module(readFileSync(D+"/inst.wasm"));
const [fmt, n, first, out, ...base] = process.argv.slice(2);
const all = new Uint8Array(2 << 20); for (const f of base) readFileSync(f).forEach((x, i) => { all[i] |= x; });
let k = 0, seed = Number(first) * 1000; const curve = []; let need = 0;
const { render, instance } = await startPython(create, app, { instantiate: async (i) => new WebAssembly.Instance(m, i) });
const r = resetter(instance);
for (const data of sampleGraphs(Number(n) + 3, seed)) { if (k++ < 3) continue; seed++; r.reset();
  render({ data, strategy: ["column","row","random"][seed % 3], format: fmt, seed });
  const c = new Uint8Array(instance.exports.cov.buffer); let d = 0; for (let i = 0; i < c.length; i++) if (c[i] && !all[i]) { if (!process.env.NOACC) all[i] = 1; d++; }
  instance.exports.cov.buffer && process.env.NOACC && c.fill(0);
  if (d) { need++; curve.push(`${k - 3}:${d}`); } }
writeFileSync(out, all); console.log(fmt, first, "needed new blocks:", need, "of", k - 3, curve.join(" "), r.stats());
